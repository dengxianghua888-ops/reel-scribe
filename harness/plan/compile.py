"""Compile a task spec into a ``plan-graph/1`` from a fixed template (roadmap batch 3, M5.1).

Two templates exist in this batch:

- ``fast-path/<operation>``: one explicit operation with all parameters in the request
  (inspect, frames, audio extract, LUT, or a gain or speed change on one Work segment);
- ``local-revision``: change one located part of a Work and keep everything else, with two
  judgment nodes (``locate`` and ``choose``) that a scripted agent or a model answers.

Every Work template has the same spine: snapshot the sources, read the Work, render the base,
build a candidate, preview it, gate it (A3, and A5 content checks when the profile makes A5
blocking) before committing, commit, read back, render the new head, then gate the render (A2) and
the readback (A4). The compiler never decides content; it only
fills what the request, the Work and the probes already state, and records each assumption.
"""

from fractions import Fraction
from pathlib import Path

from harness import runtime_bridge
from harness.intent import material_brief

LOCAL_REVISION = "raven-local-revision"


class CompileError(Exception):
    """The request cannot become a plan yet; ``code`` says why and ``question`` what to ask."""

    def __init__(self, code, question=None):
        super().__init__(code)
        self.code, self.question = code, question


def _in(ref, kind, **extra):
    return {"ref": ref, "type": kind, **extra}


def _out(source, kind):
    return {"from": source, "type": kind}


class Builder:
    def __init__(self, bridge):
        self.bridge, self.nodes, self.downgrades = bridge, [], []

    def add(
        self,
        node_id,
        op,
        kind,
        *,
        params=None,
        inputs=None,
        outputs=None,
        writes=None,
        covers=None,
        gate=None,
        role=None,
        after=None,
        intent=None,
        on_fail="stop",
    ):
        node = {
            "id": node_id,
            "op": op,
            "kind": kind,
            "params": params or {},
            "inputs": inputs or {},
            "outputs": outputs or {},
            "effects": self.bridge.plan_check.effect_of(op, params or {}),
            "on_fail": on_fail,
        }
        for key, value in (
            ("writes", writes),
            ("covers", covers),
            ("gate", gate),
            ("role", role),
            ("after", after),
            ("intent", intent),
        ):
            if value is not None:
                node[key] = value
        self.nodes.append(node)
        return node

    def gate(self, node_id, gate, checks, *, inputs=None, values=None, covers=(), thresholds=None, after=None):
        return self.add(
            node_id,
            "acceptance-gate",
            "gate",
            gate=gate,
            covers=list(covers),
            after=after,
            params={"checks": checks, "values": values or {}, "thresholds": thresholds or {}},
            inputs=inputs,
            outputs={"result": _out("result", "gate-result")},
        )


# ---------------------------------------------------------------- inputs


def _media(materials):
    return [
        m
        for m in materials
        if not m.get("attachment")
        and m.get("probe")
        and any(s.get("codec_type") == "video" for s in m["probe"]["streams"])
    ]


def _one_video(materials):
    found = _media(materials)
    if not found:
        raise CompileError("PLAN_MATERIAL_REQUIRED", "请提供要处理的视频素材。")
    if len(found) > 1:
        raise CompileError("PLAN_MATERIAL_AMBIGUOUS", "要处理哪一个素材？" + "、".join(m["name"] for m in found))
    return found[0]


def _work_sources(document):
    refs = list(document["plan"]["sources"].values())
    refs += [t["source"] for t in document["audio_tracks"].values()]
    if document.get("caption_style"):
        refs.append(document["caption_style"]["font"])
    unique = {}
    for ref in refs:
        unique[ref["path"]] = ref
    return [unique[k] for k in sorted(unique)]


MUSIC_WORDS = ("music", "bgm", "音乐", "配乐")


def frozen_targets(spec, document):
    """Map the spec's frozen objects onto ids in this Work; report what cannot be mapped."""
    targets = {"clip_ids": [], "caption_ids": [], "audio_ids": [], "tracks": []}
    notes = []
    for obj in spec.get("frozen", []):
        if obj == "music" and document is not None:
            ids = sorted(
                a
                for a, t in document["audio_tracks"].items()
                if any(w in (a + " " + t["source"]["path"]).lower() for w in MUSIC_WORDS)
            )
            targets["audio_ids"] += ids
            notes.append({"object": obj, "resolved": bool(ids), "ids": ids})
        elif obj == "captions" and document is not None:
            ids = sorted(document["captions"])
            targets["caption_ids"] += ids
            notes.append({"object": obj, "resolved": True, "ids": ids})
        else:
            notes.append(
                {
                    "object": obj,
                    "resolved": False,
                    "reason": "no id-level mapping in this batch; A3 frozen-signature still compares every clip outside the target",
                }
            )
    return {k: sorted(set(v)) for k, v in targets.items()}, notes


# ---------------------------------------------------------------- media fast paths


def _fast_media(b, spec, intent, materials, thresholds):
    op, params = intent["target"], intent["params"]
    assumptions = []
    if op == "color-lut-apply":
        lut = [m for m in materials if material_brief.kind_of(m["name"]) == "lut"]
        if len(lut) != 1:
            raise CompileError("PLAN_LUT_FILE_REQUIRED", "请提供一个 .cube LUT 文件。")
        lut = lut[0]
    video = _one_video(materials)
    source = video["ref"]
    sources = [source] + ([lut["ref"]] if op == "color-lut-apply" else [])
    b.add(
        "snapshot",
        "source-snapshot",
        "mechanical",
        params={"sources": sources},
        outputs={"snapshot": _out("result", "json")},
    )
    a3 = [{"kind": "sources-unchanged"}]
    if op == "media-inspect":
        b.add(
            "inspect",
            "media-inspect",
            "mechanical",
            params={"source": source},
            intent=intent["id"],
            outputs={"media": _out("result.media", "json")},
        )
        b.gate(
            "gate_constraints",
            "A3",
            a3,
            inputs={"snapshot": _in("snapshot.snapshot", "json")},
            covers=["inspect"],
            after=["inspect"],
        )
        b.gate(
            "gate_readback",
            "A4",
            [{"kind": "probe-readback"}],
            inputs={"media": _in("inspect.media", "json")},
            values={"source": source},
            covers=["inspect"],
        )
        return assumptions
    if op == "frame-extract":
        times = params["times"]
        b.add(
            "frames",
            "frame-extract",
            "mechanical",
            params={"source": source, "times": times},
            intent=intent["id"],
            outputs={"frames": _out("artifact-glob:frame-*.png", "file-refs")},
        )
        b.gate(
            "gate_tech",
            "A2",
            [{"kind": "frames", "times": times}],
            inputs={"frames": _in("frames.frames", "file-refs")},
            values={"source": source},
            covers=["frames"],
        )
        b.gate(
            "gate_constraints",
            "A3",
            a3,
            inputs={"snapshot": _in("snapshot.snapshot", "json")},
            covers=["frames"],
            after=["frames"],
        )
        b.gate(
            "gate_readback",
            "A4",
            [{"kind": "artifacts-readback"}],
            inputs={"files": _in("frames.frames", "file-refs")},
            covers=["frames"],
        )
        return assumptions
    if op == "audio-extract":
        request = {k: params[k] for k in ("start", "end", "sample_rate", "channels")}
        b.add(
            "extract",
            "audio-extract",
            "mechanical",
            params={"source": source, **request},
            intent=intent["id"],
            outputs={"audio": _out("artifact:audio.wav", "media-ref")},
        )
        b.gate(
            "gate_tech",
            "A2",
            [{"kind": "wav", **request}],
            inputs={"audio": _in("extract.audio", "media-ref")},
            covers=["extract"],
        )
        b.gate(
            "gate_constraints",
            "A3",
            a3,
            inputs={"snapshot": _in("snapshot.snapshot", "json")},
            covers=["extract"],
            after=["extract"],
        )
        b.gate(
            "gate_readback",
            "A4",
            [{"kind": "artifacts-readback"}],
            inputs={"files": _in("extract.audio", "media-ref")},
            covers=["extract"],
        )
        return assumptions
    if op == "color-lut-apply":
        stream = next(s for s in video["probe"]["streams"] if s.get("codec_type") == "video")
        tagged = all(stream.get(k) == "bt709" for k in ("color_primaries", "color_transfer", "color_space"))
        known_range = stream.get("color_range") in ("tv", "pc")
        if tagged and known_range:
            color = {
                "space": "bt709-sdr",
                "range": "limited" if stream["color_range"] == "tv" else "full",
                "basis": "verified-metadata",
            }
        else:
            color = {"space": "bt709-sdr", "range": "limited", "basis": "caller-declared"}
            assumptions.append(
                {
                    "field": "input_color",
                    "value": color,
                    "why": "素材没有完整的 BT.709 标记，按 SDR BT.709 有限范围处理",
                }
            )
        assumptions.append({"field": "interpolation", "value": "tetrahedral", "why": "原话没有指定插值方式"})
        b.add(
            "grade",
            "color-lut-apply",
            "mechanical",
            role="deliverable",
            intent=intent["id"],
            params={"source": source, "lut": lut["ref"], "input_color": color, "interpolation": "tetrahedral"},
            outputs={"output": _out("artifact:graded.mp4", "media-ref")},
        )
        b.gate(
            "gate_tech",
            "A2",
            [{"kind": "same-shape-video"}],
            inputs={"output": _in("grade.output", "media-ref")},
            values={"source": source},
            covers=["grade"],
            thresholds=thresholds,
        )
        b.gate(
            "gate_constraints",
            "A3",
            a3,
            inputs={"snapshot": _in("snapshot.snapshot", "json")},
            covers=["grade"],
            after=["grade"],
        )
        b.gate(
            "gate_readback",
            "A4",
            [{"kind": "artifacts-readback"}],
            inputs={"files": _in("grade.output", "media-ref")},
            covers=["grade"],
        )
        return assumptions
    raise CompileError("PLAN_TEMPLATE_UNAVAILABLE: fast-path/" + str(op))


# ---------------------------------------------------------------- Work spine


def _work_head(b, store, document, materials):
    b.add(
        "snapshot",
        "source-snapshot",
        "mechanical",
        params={"sources": _work_sources(document) + [m["ref"] for m in materials]},
        outputs={"snapshot": _out("result", "json")},
    )
    b.add(
        "read_work",
        "work-version",
        "mechanical",
        params={"action": "read", "store": store},
        outputs={
            "state": _out("result", "work-state"),
            "version": _out("result.version", "work-version"),
            "document": _out("result.document", "work-document"),
            "document_sha256": _out("result.document_sha256", "text"),
            "plan": _out("result.document.plan", "execution-plan"),
        },
    )
    b.add(
        "render_base",
        "work-render",
        "mechanical",
        role="preview",
        params={"store": store},
        inputs={"expected_version": _in("read_work.version", "work-version")},
        outputs={"video": _out("result.video", "media-ref"), "render": _out("result", "json")},
    )


def time_stretch_backend(bridge):
    """``None`` when the pinned default helper is present; else the explicit FFmpeg atempo backend.

    The default time-stretch helper is not distributed with this source snapshot, and the runtime
    refuses to fall back silently. Choosing ``ffmpeg-atempo`` is the agent's explicit choice, and the
    plan records it as a downgrade: strict audio evidence is not inherited, listening is not verified.
    """
    rt = bridge.rt
    helper = Path(rt.__file__).parent / "rubberband-offline-f32-stream-v5"
    if helper.is_file() and rt.sha256(helper) == rt.RUBBERBAND_STREAM_SHA256:
        return None, []
    return {"kind": "ffmpeg-atempo"}, [
        {
            "what": "audio time-stretch for changed speed",
            "from": "rubberband-r3-stream-v5",
            "to": "ffmpeg-atempo",
            "why": "pinned helper not present in this source snapshot; strict audio evidence not inherited; listening not verified",
        }
    ]


def _work_tail(b, store, spec, writes, frozen, thresholds, changed_nodes, intent_id, audio_backend=None, content=False):
    """revise -> preview -> A3 (and A5 when the profile asks) -> commit -> read back -> render head -> A2 -> A4."""
    extra = {"audio_backend": audio_backend} if audio_backend else {}
    b.add(
        "revise",
        "timeline-revise",
        "mechanical",
        intent=intent_id,
        inputs={
            "base_version": _in("read_work.version", "work-version"),
            "document": _in("read_work.document", "work-document"),
            "expected_document_sha256": _in("read_work.document_sha256", "text"),
            "candidate": _in("propose.candidate", "work-document"),
            "scope": _in("propose.scope", "json"),
        },
        outputs={
            "candidate_file": _out("artifact:candidate.json", "work-candidate"),
            "diff": _out("artifact-json:revision-diff.json", "revision-diff"),
        },
    )
    b.add(
        "preview",
        "work-render",
        "mechanical",
        role="preview",
        params={"store": store, **extra},
        inputs={
            "expected_version": _in("read_work.version", "work-version"),
            "preview_candidate": _in("revise.candidate_file", "work-candidate"),
        },
        outputs={"video": _out("result.video", "media-ref"), "render": _out("result", "json")},
    )
    gate_inputs = {
        "snapshot": _in("snapshot.snapshot", "json"),
        "diff": _in("revise.diff", "revision-diff"),
        "base_document": _in("read_work.document", "work-document"),
        "candidate_document": _in("propose.candidate", "work-document"),
        "base_video": _in("render_base.video", "media-ref"),
        "candidate_video": _in("preview.video", "media-ref"),
    }
    values = {}
    if all(isinstance(v, list) for v in writes.values()):
        values["writes"] = writes
    else:
        gate_inputs["writes"] = _in("locate.writes", "json")
    b.gate(
        "gate_constraints",
        "A3",
        [{"kind": "sources-unchanged"}, {"kind": "diff-within-writes", "frozen": frozen}, {"kind": "frozen-signature"}],
        inputs=gate_inputs,
        values=values,
        covers=changed_nodes + ["propose", "revise", "preview"],
        thresholds=thresholds,
    )
    before_commit = ["gate_constraints"]
    if content:
        content_inputs = {
            k: gate_inputs[k] for k in ("base_document", "candidate_document", "base_video", "candidate_video")
        }
        content_inputs.update(document=gate_inputs["candidate_document"], video=gate_inputs["candidate_video"])
        if "writes" in gate_inputs:
            content_inputs["writes"] = gate_inputs["writes"]
        b.gate(
            "gate_content",
            "A5",
            [
                {"kind": "frozen-interval"},
                {"kind": "caption-layout", "scope": "written"},
                {"kind": "picture-defects", "scope": "written"},
            ],
            inputs=content_inputs,
            values=values,
            covers=changed_nodes + ["propose", "revise", "preview"],
            thresholds=thresholds,
        )
        # A3 and A5 read the same two renders and nothing of each other: the scheduler runs them side by
        # side (batch 6); the commit waits for both.
        before_commit.append("gate_content")
    b.add(
        "commit",
        "work-version",
        "commit",
        writes=writes,
        after=before_commit,
        intent=intent_id,
        params={"action": "commit", "store": store, "author": "agent", "message": "agent revision: " + spec["query"]},
        inputs={
            "expected_version": _in("read_work.version", "work-version"),
            "candidate": _in("revise.candidate_file", "work-candidate"),
        },
        outputs={"state": _out("result", "work-state"), "version": _out("result.version", "work-version")},
    )
    b.add(
        "readback",
        "work-version",
        "mechanical",
        params={"action": "read", "store": store},
        after=["commit"],
        outputs={"state": _out("result", "work-state"), "document": _out("result.document", "work-document")},
    )
    b.add(
        "render_head",
        "work-render",
        "mechanical",
        role="deliverable",
        params={"store": store, **extra},
        intent=intent_id,
        inputs={"expected_version": _in("commit.version", "work-version")},
        after=["readback"],
        outputs={"video": _out("result.video", "media-ref"), "render": _out("result", "json")},
    )
    b.gate(
        "gate_tech",
        "A2",
        [{"kind": "work-render"}],
        inputs={"video": _in("render_head.video", "media-ref"), "document": _in("readback.document", "work-document")},
        covers=["render_head"],
        thresholds=thresholds,
    )
    b.gate(
        "gate_readback",
        "A4",
        [{"kind": "commit-readback"}, {"kind": "render-readback"}],
        inputs={
            "state": _in("readback.state", "work-state"),
            "committed_version": _in("commit.version", "work-version"),
            "candidate_document": _in("propose.candidate", "work-document"),
            "render": _in("render_head.render", "json"),
            "video": _in("render_head.video", "media-ref"),
        },
        covers=["commit", "render_head"],
    )


def _segment_clip(document, segment):
    clips = document["plan"]["clips"]
    index = (segment or {}).get("index")
    if not isinstance(index, int) or not 1 <= index <= len(clips):
        raise CompileError("PLAN_SEGMENT_NOT_FOUND", f"作品只有 {len(clips)} 段，要改哪一段？")
    return clips[index - 1]


def _fast_patch(b, spec, intent, work, frozen, thresholds):
    document, store = work["state"]["document"], work["store"]
    params = intent["params"]
    clip = _segment_clip(document, params.get("segment"))
    change = {}
    if "gain_db" in params:
        change["gain_db"] = round(float(clip.get("gain_db", 0)) + float(params["gain_db"]), 6)
    if "speed" in params:
        change["speed"] = str(Fraction(str(params["speed"])).limit_denominator(1000))
    if not change:
        raise CompileError("PLAN_PARAMS_UNSUPPORTED: " + ",".join(sorted(params)))
    rt = b.bridge.rt
    writes = {"clip_ids": [clip["id"]], "caption_ids": [], "audio_ids": [], "tracks": []}
    _work_head(b, store, document, [])
    b.add(
        "patch",
        "timeline-patch",
        "mechanical",
        writes=writes,
        intent=intent["id"],
        params={
            "expected_revision": rt.fingerprint(document["plan"]),
            "allowed_clip_ids": [clip["id"]],
            "changes": [{"clip_id": clip["id"], "set": change}],
        },
        inputs={"plan": _in("read_work.plan", "execution-plan")},
        outputs={"plan": _out("artifact-json:execution-plan.json", "execution-plan")},
    )
    b.add(
        "propose",
        "edit-propose",
        "mechanical",
        writes=writes,
        params={"freeze": None},
        inputs={"document": _in("read_work.document", "work-document"), "plan": _in("patch.plan", "execution-plan")},
        outputs={"candidate": _out("result.candidate", "work-document"), "scope": _out("result.scope", "json")},
    )
    backend, downgrades = time_stretch_backend(b.bridge) if "speed" in change else (None, [])
    b.downgrades += downgrades
    _work_tail(b, store, spec, writes, frozen, thresholds, ["patch"], intent["id"], audio_backend=backend)
    return (
        [{"field": "gain_db", "value": change.get("gain_db"), "why": "“降/提高 N dB”按当前增益的相对变化计算"}]
        if "gain_db" in change
        else []
    )


def _local_revision(b, spec, intent, work, materials, frozen, thresholds, content=False):
    document, store = work["state"]["document"], work["store"]
    media = {m["name"]: m["ref"] for m in _media(materials)}
    _work_head(b, store, document, [m for m in materials if m["name"] in media])
    b.add(
        "locate",
        "locate",
        "judgment",
        intent=intent["id"],
        params={"question": "原话要改的是哪一段、哪句字幕或哪条音轨？只选被点名的目标。", "request": spec["query"]},
        inputs={"document": _in("read_work.document", "work-document")},
        outputs={
            "writes": _out("result", "json"),
            "clip_ids": _out("result.clip_ids", "json"),
            "caption_ids": _out("result.caption_ids", "json"),
            "audio_ids": _out("result.audio_ids", "json"),
        },
    )
    b.add(
        "choose",
        "choose",
        "judgment",
        intent=intent["id"],
        params={
            "question": "对选中的目标做什么具体改动？只用列出的素材，片段长度保持不变。",
            "request": spec["query"],
            "materials": media,
            "policy": "same-length",
        },
        inputs={"targets": _in("locate.writes", "json")},
        outputs={"edits": _out("result", "choice")},
    )
    writes = {
        "clip_ids": {"ref": "locate.clip_ids"},
        "caption_ids": {"ref": "locate.caption_ids"},
        "audio_ids": {"ref": "locate.audio_ids"},
        "tracks": [],
    }
    b.add(
        "propose",
        "edit-propose",
        "mechanical",
        writes=writes,
        params={"freeze": "others", "policy": "same-length", "materials": media},
        inputs={"document": _in("read_work.document", "work-document"), "edits": _in("choose.edits", "choice")},
        outputs={"candidate": _out("result.candidate", "work-document"), "scope": _out("result.scope", "json")},
    )
    _work_tail(b, store, spec, writes, frozen, thresholds, ["locate", "choose"], intent["id"], content=content)
    return [{"field": "freeze", "value": "others", "why": "局部修订默认只改点名的目标，其他片段的位置和时长保持不变"}]


# ---------------------------------------------------------------- entry point


def template_for(spec, work):
    atomic = [i for i in spec["intents"] if i["kind"] == "atomic"]
    if spec["routing"]["decision"] == "fast_path" and len(spec["intents"]) == 1 and atomic and atomic[0]["complete"]:
        return "fast-path/" + atomic[0]["target"]
    if spec.get("scenario") == LOCAL_REVISION and work is not None:
        return "local-revision"
    raise CompileError("PLAN_TEMPLATE_UNAVAILABLE", None)


def compile_plan(spec, *, trace_id, work=None, materials=(), profile=None):
    """``work`` is ``{"store": absolute path, "state": work-version read result}`` or None.

    Returns ``plan-graph/1``. Raises ``CompileError`` when the spec still asks a blocking question or
    no template covers it; the caller turns that into a question, never into a guessed plan.
    """
    bridge = runtime_bridge.load()
    if spec.get("ask") and spec["ask"].get("blocking"):
        raise CompileError("PLAN_BLOCKED_BY_QUESTION", spec["ask"].get("question"))
    profile = profile or bridge.acceptance.load_profile("fast-path")
    thresholds = profile["thresholds"]
    template = template_for(spec, work)
    document = work["state"]["document"] if work else None
    frozen, frozen_notes = frozen_targets(spec, document)
    b = Builder(bridge)
    materials = list(materials)
    if template == "local-revision":
        intent = next(i for i in spec["intents"] if i["kind"] == "scenario" and i["target"] == LOCAL_REVISION)
        assumptions = _local_revision(
            b,
            spec,
            intent,
            work,
            materials,
            frozen,
            thresholds,
            content=profile.get("gates", {}).get("A5") == "blocking",
        )
    elif template == "fast-path/timeline-patch":
        if work is None:
            raise CompileError("PLAN_WORK_REQUIRED", "要改哪个作品？请先打开或创建作品。")
        assumptions = _fast_patch(b, spec, spec["intents"][0], work, frozen, thresholds)
    else:
        assumptions = _fast_media(b, spec, spec["intents"][0], materials, thresholds)
    plan = {
        "schema": "plan-graph/1",
        "trace_id": trace_id,
        "task_spec_sha256": bridge.rt.fingerprint(spec),
        "template": template,
        "delivery_mode": spec["delivery_mode"],
        "acceptance_profile": profile["id"],
        "frozen_targets": frozen,
        "frozen_notes": frozen_notes,
        "budget": spec.get("budget"),
        "confirmations": [],
        "assumptions": assumptions,
        "downgrades": b.downgrades,
        "base": (
            {"version": work["state"]["version"], "document_sha256": work["state"]["document_sha256"]} if work else None
        ),
        "nodes": b.nodes,
    }
    return plan
