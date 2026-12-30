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

from bisect import bisect_right
from fractions import Fraction
import functools
from itertools import groupby
import math
import re
from pathlib import Path

from harness import runtime_bridge
from harness.intent import alone, answers, cards, material_brief, places, rules, same_again, task_spec, voices
from harness.intent import normalize as nz
from harness.plan import beyond, candidates, named_files

LOCAL_REVISION = "raven-local-revision"


class CompileError(Exception):
    """The request cannot become a plan yet; ``code`` says why and ``question`` what to ask.

    ``answers`` are the short answers the question may get and what each means (``harness/intent/answers.py``),
    ``segment`` the place of the change it is about. ``Session.asked`` takes them on. ``held``: all the change was for
    are sounds that the words leave alone.
    """

    def __init__(self, code, question=None, answers=None):
        super().__init__(code)
        self.code, self.question, self.answers, self.segment = code, question, answers or {}, None
        self.held = False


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
        expect=None,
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
            ("expect", expect),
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


def _media(materials, streams=("video",)):
    return [
        m
        for m in materials
        if not m.get("attachment")
        and m.get("probe")
        and any(s.get("codec_type") in streams for s in m["probe"]["streams"])
    ]


# The streams an operation can work from, when that is not the picture.
READS = {"audio-extract": ("audio",), "media-inspect": ("video", "audio")}


_SOUND_FILE = re.compile(
    r"(?:录音|音频)(?:文件|素材|里|中)|从[这那]?[个段条]?(?:录音|音频)|(?i:\b(?:audio|sound)\s+file|\brecording)"
)
_FILM = re.compile(r"视频|影片|片子|(?i:\b(?:video|film|movie)\b)")
_PLAYED = ("video", "audio")
_STREAMS = {("video",): ("视频", "画面"), ("audio",): ("有声音的视频或音频", "声音")}


def _named(spec, materials):
    """``(the materials the words name, the video and sound files they name that nobody supplied)``."""
    names, missing = named_files.read(spec["query"], [m["name"] for m in materials])
    return [m for m in materials if m["name"] in names], [n for n in missing if material_brief.kind_of(n) in _PLAYED]


def _one_material(spec, materials, streams=("video",)):
    """The one material to work on: what the words name, or the only one with a stream the operation reads.

    A video comes before a sound file supplied with it when the words name neither.
    """
    readable, (named, missing) = _media(materials, streams), _named(spec, materials)
    if not readable:
        wanted = _STREAMS.get(streams, ("视频或音频",))[0]
        raise CompileError("PLAN_MATERIAL_REQUIRED", f"请提供要处理的{wanted}素材。")
    found = [m for m in readable if m in named]
    missing = [name for name in missing if material_brief.kind_of(name) in streams]
    if missing and not found:
        _not_supplied(missing, readable)
    if not found and "audio" in streams and _SOUND_FILE.search(spec["query"]) and not _FILM.search(spec["query"]):
        found = [m for m in readable if not _media([m])]
    return _the_only(found or _media(readable) or readable, "处理哪一个素材")


def _not_supplied(missing, materials):
    choices = "、".join(dict.fromkeys(m["name"] for m in materials))
    raise CompileError(
        "PLAN_MATERIAL_NOT_SUPPLIED",
        f"没有收到 {'、'.join(missing)}"
        + (f"，只有 {choices}。" if choices else "。")
        + "请把这个文件给我，或者说明用哪一个，再把整句说一遍。",
    )


def _check_named_source(spec, materials, streams):
    """A step on one file takes no other than the one it was told to: ask when that one is missing or cannot serve."""
    readable, (named, missing) = _media(materials, streams), _named(spec, materials)
    named = [m for m in named if m.get("probe") and not m.get("attachment")]
    if any(m in named for m in readable) or not readable:
        return
    if named:
        names, choices = ("、".join(dict.fromkeys(m["name"] for m in rows)) for rows in (named, readable))
        part = _STREAMS.get(streams, ("", "画面和声音"))[1]
        raise CompileError("PLAN_MATERIAL_UNREADABLE", f"{names} 里没有{part}。改用 {choices} 的话，请把整句再说一遍。")
    if missing:
        _not_supplied(missing, readable)


def _the_only(found, what):
    """The one file of ``found``; the same file given twice is one."""
    found = list({(m["name"], m["ref"]["sha256"]): m for m in found}.values())
    names = list(dict.fromkeys(m["name"] for m in found))
    if len(names) > 1:
        question = f"要{what}？{'、'.join(names)}。请带上文件名，把整句再说一遍。"
        raise CompileError("PLAN_MATERIAL_AMBIGUOUS", question)
    if len(found) > 1:
        raise CompileError("PLAN_MATERIAL_AMBIGUOUS", f"有 {len(found)} 个不同的素材都叫“{names[0]}”，请改名后再给我。")
    return found[0]


def _source_notes(spec, materials, streams, chosen):
    """What to say about the file used: others that could have been meant, and one named but not supplied."""
    others = list(dict.fromkeys(m["name"] for m in _media(materials, streams) if m["name"] != chosen["name"]))
    named, missing = _named(spec, materials)
    why = []
    if others and chosen not in named:
        why.append(f"原话没有点名素材，用的是这一个；另外还有 {'、'.join(others)}")
    elif others and not named_files.whole_names(spec["query"], [chosen["name"]])[0]:
        why.append(f"原话没有写全文件名，按“{Path(chosen['name']).stem}”认作这一个；另外还有 {'、'.join(others)}")
    if missing:
        why.append(f"没有收到 {'、'.join(missing)}，这次没有处理")
    return [{"field": "source", "value": chosen["name"], "why": "；".join(why)}] if why else []


def _work_sources(document):
    refs = list(document["plan"]["sources"].values())
    refs += [t["source"] for t in document["audio_tracks"].values()]
    if document.get("caption_style"):
        refs.append(document["caption_style"]["font"])
    unique = {}
    for ref in refs:
        unique[ref["path"]] = ref
    return [unique[k] for k in sorted(unique)]


def _role(track_id, track):
    """What one track is taken for when the words want it changed: "music", "voice" or ``None``."""
    return runtime_bridge.load().judgments.track_role(track_id, track)


def _is_music(track_id, track):
    """Whether "音乐别动" covers a track: also when its name says both."""
    named = runtime_bridge.load().judgments.MUSIC_NAME.search(track_id + " " + Path(track["source"]["path"]).name)
    return bool(named) or _role(track_id, track) == "music"


def _is_spoken(track_id, track):
    """Whether "人声别动" covers a track: also when its name says both."""
    named = runtime_bridge.load().judgments.VOICE_NAME.search(track_id + " " + Path(track["source"]["path"]).name)
    return bool(named) or _role(track_id, track) == "voice"


def _voices(spec, document, field):
    """Which voices one list of the spec covers in this Work: ``own``, the sound of its clips, ``over``, a track.

    "人声" is the track when the Work has one, but said in an earlier turn it holds the clips' own as well: a
    question too many costs less than a sound the user wanted left alone.
    """
    kinds = set(voices.named(spec, field))
    out = kinds - {"any"}
    if "any" in kinds:
        said = rules.extract_freeze(rules.default_rules(), spec["normalized"])["voices"][field]
        out |= {"over"} if "any" in said or field == "frozen_all_except" else {"own", "over"}
    return _as_there_are(document, out)


def _as_there_are(document, kinds):
    """Of two voices, a Work with one has that, whichever was named."""
    heard, out = any(_is_heard(c) for c in document["plan"]["clips"]), {*kinds}
    if "over" in kinds and not any(_is_spoken(t, row) for t, row in document["audio_tracks"].items()):
        out.add("own")
    if "own" in kinds and not heard and not _called(document, {"own"}):
        out.add("over")
    return out


def _spared_voices(document, without):
    """The voices that "除了原声", "除了旁白" or "除了人声" leaves out, none for "除了音乐"."""
    if without.get("track") != "voice":
        return set()
    return _as_there_are(document, {True: {"own"}, False: {"over"}}.get(without.get("own"), {"own", "over"}))


def _voice_tracks(spec, document, field):
    """The tracks that the voices of one list cover: "旁白" what is spoken over the clips, "原声" one called that."""
    return _called(document, _voices(spec, document, field))


def _called(document, kinds):
    tracks = document["audio_tracks"].items()
    return {t for t, row in tracks if ("over" in kinds and _is_spoken(t, row)) or ("own" in kinds and "原声" in t)}


def _tracks_left_alone(spec, document):
    """The tracks of the Work that were left alone by their ids: "音轨 bed 别动"."""
    named, tracks = spec.get("frozen_tracks", []), document["audio_tracks"]
    if missing := [t for t in named if t not in tracks and not rules.kind_of(t)]:
        has = f"只有：{'、'.join(tracks)}" if tracks else "也没有别的音轨"
        gone = "和".join(rules.track_named(t).strip() for t in missing)
        question = (
            f"原话说{gone}别动，可作品里没有，{has}。不用管的话，回我“{gone}{answers.FREES}”；"
            "不能动的是另一条的话，请照它的编号再说一遍。"
        )
        raise CompileError("PLAN_TRACK_NOT_FOUND", question, {"yes": f"{gone}{answers.FREES}"})
    return [t for t in tracks if t in named]


def _track_changed(spec, document, aims):
    """The question when a change reaches a track that was left alone by its id, or ``None``."""
    kept = _tracks_left_alone(spec, document)
    if not (hit := [t for t in kept if any(t == track for _, _, track in aims)]):
        return None
    said = rules.extract_freeze(rules.default_rules(), spec["normalized"])["tracks"]
    names = [rules.track_named(t).strip() for t in hit]
    question = f"原话说{'、'.join(names)}不动，可要改的就是它。到底要改哪一条？"
    return _contradiction(question, names if not {*hit} & {*said} else [])


def _all_except(spec):
    """The objects "除了…以外都别动" lets change; places ("除了结尾") are for ``_clips_left_alone``."""
    return {o for o in spec["frozen_all_except"] if not o.startswith("range:")}


def _clip_spans(document):
    """``{clip id: (start, end)}`` in seconds of the finished picture, each clip on whole frames as it is cut."""
    return runtime_bridge.load().judgments.played(document)[0]


def _halves(spans):
    """``{(clip id, half)}`` for the clips given: one that crosses the middle of the picture has a piece in both.

    Words fix and free pieces, and a clip may change only when none of its pieces is fixed, because an edit
    changes the whole clip.
    """
    middle = max(end for _, end in spans.values()) / 2
    return {(i, 0) for i, (start, _) in spans.items() if start < middle} | {
        (i, 1) for i, (_, end) in spans.items() if end > middle
    }


_AHEAD = re.compile(rules.default_rules()["freeze"]["objects"]["range:before-target"])


def _fixed_by(row, spans, earlier):
    """The pieces of the clips one turn's words put out of reach.

    "前半" is the half by time, "开头" the first clip. "前面别动" means before whatever that turn changes: in the
    turn itself it rules out no clip, later on the clips before that place. When what alone may change is not
    there ("除了第9段以外都别动" with three clips), nothing may.
    """
    pieces, at = _halves(spans), {i: n for n, i in enumerate(spans, 1)}
    first_half = {p for p in pieces if p[1] == 0}
    begin = {p for p in pieces if at[p[0]] == 1}
    finish = {p for p in pieces if at[p[0]] == len(at)}
    said_fixed, said_only = candidates.places_left_alone(row["said"], len(at))
    fixed = {p for p in pieces if at[p[0]] in said_fixed}
    only, excepts = {p for p in pieces if at[p[0]] in said_only}, bool(said_only)
    # "第2段前面都别动" is among the places already; "前半段别动" beside it still counts
    words = candidates.freeze_words(candidates.BEFORE_A_CLIP.sub("", nz.spoken(row["said"])))
    opening, front, nearer = "开头" in words, bool(re.search(r"前半|前段", words)), _AHEAD.search(words)
    if "range:end" in row["frozen"]:
        fixed |= finish
    if "range:before-target" in row["frozen"] and nearer:
        ahead, near = opening, front
        if "前面" in words and earlier:
            places = [i for i in candidates.places_named(row["said"], len(at)) if 1 <= i <= len(at)]
            fixed |= {p for p in pieces if at[p[0]] < min(places)} if places else set()
            ahead = near = opening or not places
        fixed |= (begin if ahead else set()) | (first_half if near else set())
    if "range:end" in row["frozen_all_except"]:
        only, excepts = only | finish, True
    if "range:before-target" in row["frozen_all_except"] and nearer:
        only |= (begin if opening else set()) | (first_half if front or not opening else set())
        excepts = True
    return fixed | (pieces - only if excepts else set())


def _kinds_by_clip(spec, document):
    """``{clip id: what the changes of the request do to it}`` for ``candidates.frees_for``, ``None`` where one is no
    plain change of sound or speed. A clip that a change does not name counts for the tracks that go on over it."""
    rows, clips = spec["intents"], document["plan"]["clips"]
    if not rows or any(row["target"] != "timeline-patch" for row in rows):
        return None
    over, tracks, out = _sounds_over(document), document["audio_tracks"], {clip["id"]: set() for clip in clips}
    for row in rows:
        aim, kinds = row["params"].get("segment") or {}, candidates.sounds_changed([row["params"]])
        at = places.positions(aim, len(clips)) if "audio_id" not in aim else None
        named = {clips[n - 1]["id"] for n in at} if at else set(out)
        heard = set().union(*(over.get(i, ()) for i in named))
        for i in out:
            on = {"music" if _is_music(track, tracks[track]) else "over" for track in heard & set(over.get(i, ()))}
            out[i] |= kinds if i in named else kinds & on
    return out


def _freed_by(said, spans, kinds=False):
    """The pieces of the clips "第3段可以动了", "前半段可以动了" or "都可以动了" sets free; with ``kinds``, see
    ``_kinds_by_clip``, only the clips whose changes are let go ahead (``candidates.frees_for``)."""
    pieces, at, free = _halves(spans), {i: n for n, i in enumerate(spans, 1)}, set()
    first_half = {p for p in pieces if p[1] == 0}
    for row in candidates.lifts(said, len(at)):
        now = {p for p in pieces if row["everything"] or at[p[0]] in row["places"]}
        now |= {p for p in pieces if at[p[0]] == len(at)} if "range:end" in row["objects"] else set()
        if "range:before-target" in row["objects"]:
            if "开头" in said:
                now |= {p for p in pieces if at[p[0]] == 1}
            elif re.search(r"前半|前段", said):
                now |= first_half
            else:  # "前面" is no exact place: every clip that begins in the first half
                now |= {p for p in pieces if (p[0], 0) in first_half}
        free |= {p for p in now if kinds is False or candidates.frees_for(row, kinds and kinds[p[0]])}
    return free


def _pieces_left_alone(spec, document, earlier=False):
    """What the words put out of reach ("结尾别动", "第3段别动", "除了前半段以外都别动"), as ``_halves``.

    In a conversation what earlier turns fixed still counts until the user frees it; ``earlier=True`` leaves out
    what this turn's own words fix.
    """
    session, spans = spec.get("session") or {}, _clip_spans(document)
    rows = session.get("fixed_places")
    if rows is None:
        rows = [{"said": nz.spoken(spec["query"]), **{k: spec[k] for k in ("frozen", "frozen_all_except")}}]
    fixed, kinds = set(), _kinds_by_clip(spec, document)
    for row in rows:
        now = row["said"] == nz.spoken(spec["query"])
        in_part = "but_for" in row or "only" in row  # see ``_check_taken_back`` and ``_check_what_stays``
        fixed |= set() if (now and earlier) or in_part else _fixed_by(row, spans, not now)
        fixed -= _freed_by(row["said"], spans, kinds)
    return fixed


def _check_taken_back(spec, document, intent, aims):
    """Ask when a change reaches a clip whose change was taken back and of which only another one was asked for since.

    "第2段不改了,倒数第2段降1dB" and then "第2段1.5倍速": that the 1 dB are for clip 2 only the Work tells.
    """
    spans, held, kinds = _clip_spans(document), {}, _kinds_by_clip(spec, document)
    for row in (spec.get("session") or {}).get("fixed_places") or ():
        if "but_for" in row:
            held |= {clip: row["but_for"] for clip, _ in _fixed_by(row, spans, True)}
        for clip, _ in _freed_by(row["said"], spans, kinds):
            held.pop(clip, None)
    at, kind = {n: clip for n, clip in enumerate(spans, 1)}, answers.kind_of(intent["params"])
    names = [f"第{n}段" for n in sorted({n for n, _, _ in aims if n}) if kind not in held.get(at[n], [kind])]
    if names:
        said = "和".join(names)
        question = (
            f"前面说过{said}不改了，后来只另外说了一处改动；可方案里别的话也会改到{said}。"
            f"要一起改的话，回我“{said}可以动了”，我就照这次说的改。"
        )
        raise CompileError("PLAN_CONTRADICTS_FREEZE", question, {"yes": f"{said}{answers.FREES}"})


def _check_what_stays(spec, document, intent, aims):
    """Ask when a change reaches the one sound of a clip that is to stay: "第2段原声别动", said while a plan waited."""
    spans, stays = _clip_spans(document), {}
    for row in (spec.get("session") or {}).get("fixed_places") or ():
        for clip, _ in _fixed_by(row, spans, True) if "only" in row else ():
            stays.setdefault(clip, set()).update(row["only"])
        said = nz.spoken(row["said"])
        for free in candidates.lifts(said, len(spans)):
            told = said[slice(*free["span"])]
            clips = {clip for clip, _ in _freed_by(told, spans)}
            if not clips and not any(row["places"] for row in candidates.lifts(told, 1000)):
                clips = stays.keys()  # "旁白可以动了" is of every clip, "第9段旁白可以动了" of none here
            for clip in stays.keys() & clips:
                stays[clip] = candidates.sounds_left(stays[clip], free)
    if not any(stays.values()):
        return
    tracks, over, hit = document["audio_tracks"], _sounds_over(document), []
    for _, clip, track in aims:
        kinds = {"own" if track is None else "music" if _is_music(track, tracks[track]) else "over"}
        kinds = {"speed", "own", "over"} if "speed" in intent["params"] else kinds  # what is heard goes faster as well
        under = [clip["id"]] if track is None else [i for i, heard in over.items() if track in heard]
        hit += [(i, kind) for i in under for kind in kinds & stays.get(i, set())]
    if hit:
        at = {i: n for n, i in enumerate(spans, 1)}
        said = "和".join(f"第{at[i]}段" for i in sorted({i for i, _ in hit}, key=at.get))
        what = answers.in_part({kind for _, kind in hit})
        question = (
            f"前面说过{said}的{what}别动，这次的改动会动到它。要一起改的话，回我“{said}可以动了”，我就照这次说的改。"
        )
        raise CompileError("PLAN_CONTRADICTS_FREEZE", question, {"yes": f"{said}{answers.FREES}"})


def _clips_left_alone(spec, document, earlier=False):
    """The ids of the clips that have a piece out of reach."""
    return {i for i, _ in _pieces_left_alone(spec, document, earlier)}


def _kept_apart(spec, document):
    """``(caption ids, audio ids)`` that "除了…以外都别动" leaves alone: whatever it does not name."""
    but = _all_except(spec)
    if not but:
        return [], []
    tracks = document["audio_tracks"]
    spoken = {t for t, row in tracks.items() if _is_spoken(t, row)}
    free = set(tracks) if "sound" in but else set()
    if "music" in but:  # one that is not called music is the music when nothing else is
        free |= {t for t, row in tracks.items() if _is_music(t, row)} or set(tracks) - spoken
    free |= _voice_tracks(spec, document, "frozen_all_except")
    captions = [] if "captions" in but else sorted(document["captions"])
    return captions, sorted(set(tracks) - free)


def _kept_in_clips(spec, document):
    """What the words leave alone inside the clips; ``edit-propose`` refuses an edit that changes it.

    ``sound``: the recorded sound and its level; ``picture``: the footage and its speed; ``recording``: the
    footage only ("保留原声" may still be turned down). A clip has one source for picture and sound, so new
    footage changes both. "除了…以外都别动" leaves alone whatever it does not name.
    """
    frozen, protected, but = set(spec["frozen"]), set(spec["protected"]), _all_except(spec)
    own = {field: "own" in _voices(spec, document, field) for field in voices.FIELDS}
    if but:
        frozen |= ({"video"} - but) | (set() if "sound" in but or own["frozen_all_except"] else {"sound"})
    kept = {
        "sound": "sound" in frozen or own["frozen"],
        "picture": "video" in frozen,
        "recording": protected & {"video", "sound"} or own["protected"],
    }
    return [k for k, found in kept.items() if found]


def frozen_targets(spec, document):
    """Map the spec's frozen objects onto ids in this Work; report what cannot be mapped."""
    targets = {"clip_ids": [], "caption_ids": [], "audio_ids": [], "tracks": []}
    clips, notes = _clips_left_alone(spec, document) if document is not None else set(), []
    if document is not None and (tracks := _tracks_left_alone(spec, document)):
        targets["audio_ids"] += tracks
        notes.append({"object": "tracks", "resolved": True, "ids": tracks})
    for obj in spec.get("frozen", []):
        if obj == "music" and document is not None:
            ids = sorted(a for a, t in document["audio_tracks"].items() if _is_music(a, t))
            targets["audio_ids"] += ids
            notes.append({"object": obj, "resolved": bool(ids), "ids": ids})
        elif obj == "captions" and document is not None:
            ids = sorted(document["captions"])
            targets["caption_ids"] += ids
            notes.append({"object": obj, "resolved": True, "ids": ids})
        elif obj in ("voice", "sound") and document is not None:
            ids = sorted(document["audio_tracks"] if obj == "sound" else _voice_tracks(spec, document, "frozen"))
            targets["audio_ids"] += ids
            notes.append({"object": obj, "resolved": True, "ids": ids, "clips": _kept_in_clips(spec, document)})
        elif obj == "video" and document is not None:
            notes.append({"object": obj, "resolved": True, "ids": [], "clips": _kept_in_clips(spec, document)})
        elif obj.startswith("range:") and clips:
            continue  # among the clips below
        else:
            notes.append(
                {
                    "object": obj,
                    "resolved": False,
                    "reason": (
                        "no id-level mapping in this batch; A3 frozen-signature still compares every clip outside the target"
                        if document is not None
                        else "a new Work: A3 compares its source files; what the template itself changes is asked about first"
                    ),
                }
            )
    if document is not None and _all_except(spec):
        captions, audio = _kept_apart(spec, document)
        targets["caption_ids"] += captions
        targets["audio_ids"] += audio
        kept = {"but": sorted(_all_except(spec)), "ids": captions + audio, "clips": _kept_in_clips(spec, document)}
        notes.append({"object": "all-except", "resolved": True, **kept})
    if clips:
        # what is laid over a clip belongs to it: every caption seen and every audio track heard during it
        sounds, captions = _sounds_over(document), _captions_over(document)
        targets["clip_ids"] += clips
        targets["caption_ids"] += {i for c in clips for i in captions[c]}
        targets["audio_ids"] += {t for c in clips for t in sounds[c]}
        notes.append({"object": "clips", "resolved": True, "ids": sorted(clips)})
    return {k: sorted(set(v)) for k, v in targets.items()}, notes


_KINDS = {"music": "音乐", "captions": "字幕", "voice": "人声", "sound": "声音", "video": "画面", "color": "调色"}


def _fixed_earlier(spec, *keys):
    """The kinds of thing an earlier turn fixed and this one's words do not, by name.

    The last of ``keys`` is the name for what "除了画面以外都别动" fixed without naming it; "除了旁白以外都别动" fixed
    the clips' own voice.
    """
    if not spec.get("session"):
        return []
    own = rules.extract_freeze(rules.default_rules(), nz.spoken(spec["query"]))
    before = [k for k in voices.named(spec, "frozen") if k not in own["voices"]["frozen"]]
    found = [_KINDS[k] for k in keys if k != "voice" and k in spec["frozen"] and k not in own["frozen"]]
    found = [*(voices.CALLED[k] for k in before if "voice" in keys), *found]
    only_voices = "voice" in keys and "sound" not in spec["frozen_all_except"]
    let = set(voices.named(spec, "frozen_all_except")) if only_voices else set()
    if not found and len(let) == 1 and not let & {"any", *own["voices"]["frozen_all_except"]}:
        return [voices.CALLED[{"own": "over", "over": "own"}[let.pop()]]]
    but, said = (
        rules.reached(k for k in found if not k.startswith("range:"))
        for found in (spec["frozen_all_except"], own["all_except"])
    )
    unnamed = but and not but & set(keys) and (not said or said & set(keys)) and not set(keys) & set(spec["frozen"])
    return [_KINDS[keys[-1]]] if unnamed else found


def _may_change(spec, *keys):
    """The end of a question about what this turn's own words hold: the answer that frees it."""
    said = dict.fromkeys(k for field in ("frozen", "protected") for k in voices.named(spec, field) if "voice" in keys)
    held = [_KINDS[k] for k in keys if k != "voice" and k in (*spec["frozen"], *spec["protected"])]
    held = [*(voices.CALLED[k] for k in said), *held] or [_KINDS[keys[-1]]]
    return f"可以的话，回我“{'和'.join(held)}可以动了”。"


def _contradiction(question, names):
    """``names``: what earlier turns fixed. The question then says which words free it."""
    if names:
        said = "和".join(names)
        question = f"前面说过{said}别动，这次要改的地方在里面。可以动的话，回我“{said}可以动了”，我就照这次说的改。"
        return CompileError("PLAN_CONTRADICTS_FREEZE", question, {"yes": f"{said}{answers.FREES}"})
    return CompileError("PLAN_CONTRADICTS_FREEZE", question)


def _check_reach(spec, document, frozen, writes):
    """Ask when the place to change is one the words leave alone, instead of failing on it later."""
    hit = {k: set(writes.get(k) or []) & set(frozen[k]) for k in ("clip_ids", "caption_ids", "audio_ids")}
    if not any(hit.values()):
        return
    names, before = [], _clips_left_alone(spec, document, earlier=True)
    sounds, captions = _sounds_over(document), _captions_over(document)
    for n, i in enumerate(sounds, 1):
        over = captions[i] & hit["caption_ids"] or set(sounds[i]) & hit["audio_ids"]
        if i in before and (i in hit["clip_ids"] or over):
            names.append(f"第{n}段")
    names += _fixed_earlier(spec, "captions") if hit["caption_ids"] else []
    kinds = set()
    for track_id in hit["audio_ids"]:
        row = document["audio_tracks"][track_id]
        kinds.add("music" if _is_music(track_id, row) else "voice" if _is_spoken(track_id, row) else "sound")
    for kind in sorted(kinds):
        names += [n for n in _fixed_earlier(spec, "sound", *({kind} - {"sound"})) if n not in names]
    spans, kept = _clip_spans(document), _pieces_left_alone(spec, document)
    loose = {i for i, half in _halves(spans) if (i, half) not in kept}
    partly = [f"第{n}段" for n, i in enumerate(spans, 1) if i in hit["clip_ids"] and i in loose]
    question = "原话要改的地方，也在原话说不动的范围里。到底要改哪里？"
    if partly:
        question = f"{'、'.join(partly)}跨着前后两半，整段一起改会动到原话说不动的那一半。到底要改哪里？"
    raise _contradiction(question, names)


# ---------------------------------------------------------------- media fast paths


def _whole_source(spec, job):
    """Ask when a place is to stay as it is, since the job goes over the whole source."""
    if candidates.fixes_places(spec["query"]):
        question = f"{job}是对整条素材做的，还不能留着某一处不动。整条都可以动的话，请去掉这个限制再说一遍。"
        raise CompileError("PLAN_CONTRADICTS_FREEZE", question)


def _within_a_lut(spec, materials):
    """The settings the words give a LUT. Ask when they hold the colours it changes, or want it on a part."""
    _whole_source(spec, "套 LUT ")
    names = [m["name"] for m in materials]
    settings = beyond.lut_settings(spec, names)
    part = beyond.bounds_the_source(spec, names, settings["spans"])
    if part:
        question = f"套 LUT 是对整条素材做的，还不能只套“{part}”。套整条的话，请去掉这个范围再说一遍。"
        raise CompileError("PLAN_BEYOND_TEMPLATE", question)
    frozen, but = [k for k in ("video", "color") if k in spec["frozen"]], _all_except(spec)
    if frozen or (but and not but & {"video", "color"}):
        names = "和".join(_KINDS[k] for k in frozen or ["color"])
        question = f"套 LUT 会改整条画面的颜色，原话说{names}别动。要套的话，回我“{names}可以动了”。"
        raise CompileError("PLAN_CONTRADICTS_FREEZE", question)
    if not 0 < settings.get("strength", 1) <= 1:
        question = "LUT 的强度要大于 0%、不超过 100%。请换一个强度，把整句再说一遍。"
        raise CompileError("PLAN_VALUE_OUT_OF_RANGE", question)
    return settings


def _fast_media(b, spec, intent, materials, thresholds):
    op, params, settings = intent["target"], intent["params"], {}
    if op == "color-lut-apply":
        settings = _within_a_lut(spec, materials)
        lut = _one_file(
            spec,
            materials,
            lambda n: material_brief.kind_of(n) == "lut",
            "PLAN_LUT_FILE_REQUIRED",
            "请提供一个 .cube LUT 文件。",
        )
    if op in JOBS:
        _ask_what_is_missed(spec, op, materials, read=settings.get("spans", ()))
    streams = READS.get(op, ("video",))
    _check_named_source(spec, materials, streams)
    material = _one_material(spec, materials, streams)
    assumptions = _source_notes(spec, materials, streams, material)
    source = material["ref"]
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
        _inside(
            material, [t for t in times if t >= material["probe"]["duration"]], "第 {times} 秒处没有画面。要截哪几秒？"
        )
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
        rates = b.bridge.media_ops.EXTRACT_SAMPLE_RATES
        if request["sample_rate"] not in rates:
            raise CompileError(
                "PLAN_VALUE_OUT_OF_RANGE",
                f"提取的音频只能是 {'、'.join(map(str, rates))} Hz，这次要的是 {request['sample_rate']} Hz。"
                "要用哪一个？请把整句再说一遍。",
            )
        # Whether the sound itself reaches that far shows only when it is decoded: the step checks it.
        late = [t for t in (params["end"],) if t > material["probe"]["duration"] + 1e-6]
        _inside(material, late, "到不了第 {times} 秒。要提取哪一段声音？")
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
        stream = next(s for s in material["probe"]["streams"] if s.get("codec_type") == "video")
        color, missing = _lut_source(b.bridge, stream)
        if missing:
            assumed = f"{COLOR_SPACES[color['space']]} {COLOR_RANGES[color['range']]}"
            why = f"素材没有标明{'、'.join(missing)}，按 {assumed}处理"
            assumptions.append({"field": "input_color", "value": color, "why": why})
        how = settings.get("interpolation", "tetrahedral")
        if "interpolation" not in settings:
            assumptions.append({"field": "interpolation", "value": how, "why": "原话没有指定插值方式"})
        share = {"strength": settings["strength"]} if settings.get("strength", 1) < 1 else {}  # 1 is the LUT as it is
        b.add(
            "grade",
            "color-lut-apply",
            "mechanical",
            role="deliverable",
            intent=intent["id"],
            params={"source": source, "lut": lut["ref"], "input_color": color, "interpolation": how, **share},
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


COLOR_SPACES = {"bt709-sdr": "BT.709 SDR", "srgb-sdr": "sRGB SDR"}  # those a LUT can be put on
COLOR_RANGES = {"limited": "有限范围", "full": "全范围"}
_COLOR_TAGS = {
    "color_transfer": ("传递特性", {"bt709": "bt709-sdr", "iec61966-2-1": "srgb-sdr"}),
    "color_range": ("亮度范围", {"tv": "limited", "pc": "full"}),
    "color_primaries": ("色域", {"bt709": "bt709"}),
    "color_space": ("色彩矩阵", {"bt709": "bt709"}),
}


def _inside(material, beyond, question):
    """Ask ``question`` ("…{times}…") when the request names seconds the material does not have."""
    if beyond:
        length = f"{material['probe']['duration']:.2f}".rstrip("0").rstrip(".")
        said = question.format(times="、".join(f"{t:g}" for t in beyond))
        raise CompileError("PLAN_TIME_OUT_OF_RANGE", f"{material['name']} 只有 {length} 秒，{said}")


# Why runtime/color_ops.py refuses a picture, in words for the user.
_NO_LUT = {
    "COLOR_PIXEL_FORMAT_UNSUPPORTED": "像素格式是 {pix_fmt}",
    "EVEN_DIMENSION_REQUIRED": "画面尺寸 {width}×{height} 不是偶数",
    "ROTATED_COLOR_SOURCE_UNSUPPORTED": "带有旋转标记（手机竖拍常见）",
    "COLOR_FRAME_RATE_UNSUPPORTED": "帧率不在 120 以内",
    "COLOR_CFR_REQUIRED": "帧率不固定（手机录像常见）",
}


def _lut_source(bridge, stream):
    """``_input_color`` of a picture that the LUT step accepts by the same checks it makes when it runs."""
    try:
        bridge.color_ops.lut_picture(stream)
        color = _input_color(stream)
        bridge.color_ops.lut_rate(stream)
    except ValueError as exc:
        why = _NO_LUT.get(str(exc).split(":")[0], "画面参数读不出来").format(
            **{**stream, "pix_fmt": stream.get("pix_fmt") or "未知"}
        )
        raise CompileError(
            "PLAN_LUT_SOURCE_UNSUPPORTED", f"这段素材{why}，还不能直接套 LUT。要先转换素材再套，还是换一段素材？"
        ) from exc
    return color


def _input_color(stream):
    """What a LUT is told about the colors of its source, and the names of the tags the file does not carry.

    What the file says is kept: a declaration against it is refused when the LUT is applied. Only a missing tag is
    filled in, with BT.709 in limited range; a tag no LUT step can take is a question.
    """
    read, missing, refused = {}, [], []
    for tag, (name, known) in _COLOR_TAGS.items():
        value = stream.get(tag)
        if value in (None, "unknown", "unspecified"):
            missing.append(name)
        elif value in known:
            read[tag] = known[value]
        else:
            refused.append(f"{name} {value}")
    if str(stream.get("pix_fmt")).startswith("yuvj"):  # a pixel format that is full range by definition
        if read.setdefault("color_range", "full") != "full":
            refused.append("亮度范围 tv（像素格式却是全范围）")
        missing = [name for name in missing if name != _COLOR_TAGS["color_range"][0]]
    if refused:
        raise CompileError(
            "PLAN_COLOR_UNSUPPORTED",
            f"这段素材标的是{'、'.join(refused)}，LUT 只能直接套在 BT.709 或 sRGB 的 SDR 画面上。"
            "要先把它转成 BT.709 SDR 再套，还是换一段素材？",
        )
    color = {
        "space": read.get("color_transfer", "bt709-sdr"),
        "range": read.get("color_range", "limited"),
        "basis": "caller-declared" if missing else "verified-metadata",
    }
    return color, missing


# ---------------------------------------------------------------- Work spine


def _work_head(b, work, document, materials, audio_backend=None):
    store = work["store"]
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
        # Clip positions and frozen ids were resolved on this version: a Work that moved on needs a new plan.
        expect={"version": work["state"]["version"], "document_sha256": work["state"]["document_sha256"]},
    )
    b.add(
        "render_base",
        "work-render",
        "mechanical",
        role="preview",
        params={"store": store, **({"audio_backend": audio_backend} if audio_backend else {})},
        inputs={"expected_version": _in("read_work.version", "work-version")},
        outputs={"video": _out("result.video", "media-ref"), "render": _out("result", "json")},
    )


def _audio_backends(b, document, changed=None):
    """The time-stretch backend for renders of the Work as it is and of the changed Work.

    ``changed`` maps a clip id to the speed it gets. A Work that already holds a clip off 1x speed needs
    the explicit choice for every render, whatever this plan changes.
    """
    now = {clip["id"]: str(clip.get("speed", "1")) for clip in document["plan"]["clips"]}
    needed = [any(Fraction(s) != 1 for s in speeds.values()) for speeds in (now, {**now, **(changed or {})})]
    if not any(needed):
        return None, None
    backend, downgrades = time_stretch_backend(b.bridge)
    b.downgrades += downgrades
    return tuple(backend if need else None for need in needed)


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


def _candidate_tail(b, store, before, covers, thresholds):
    """The end of a plan that stops at an unadopted candidate: check the preview, then read the Work
    again to show that it is still the version the plan was made for."""
    b.gate(
        "gate_tech",
        "A2",
        [{"kind": "work-render"}],
        inputs={"video": _in("preview.video", "media-ref"), "document": _in("propose.candidate", "work-document")},
        covers=["preview"],
        thresholds=thresholds,
    )
    b.add(
        "reread",
        "work-version",
        "mechanical",
        params={"action": "read", "store": store},
        after=before + ["gate_tech"],
        outputs={"state": _out("result", "work-state")},
    )
    b.gate(
        "gate_readback",
        "A4",
        [{"kind": "work-unchanged"}],
        inputs={"state": _in("reread.state", "work-state"), "base_state": _in("read_work.state", "work-state")},
        covers=covers + ["propose", "revise", "preview"],
    )


def _work_tail(
    b,
    store,
    spec,
    writes,
    frozen,
    thresholds,
    changed_nodes,
    intent_id,
    audio_backend=None,
    content=False,
    candidate=False,
):
    """revise -> preview -> A3 (and A5 when the profile asks) -> commit -> read back -> render head -> A2 -> A4.

    With ``candidate`` the plan ends before the commit: the preview is the product and the Work stays as it is.
    """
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
    if candidate:
        _candidate_tail(b, store, before_commit, changed_nodes, thresholds)
        return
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


def _segment_clips(document, segment):
    """``[(position, clip)]`` of what the words name: one clip, several, or every clip but these."""
    clips, segment = document["plan"]["clips"], segment or {}
    if "unread" in segment:
        said = " ".join(nz.to_quote(segment["unread"]).split())
        if places.names_a_piece(said):
            question = f"“{said}”说的是一段里的一部分，或者其中一种声音，现在只能整段一起改。要整段一起改的话，请说“第2段降3dB”这样的话。"
            named = {row["index"] for row in nz.parse_ordinals(nz.normalize(said)) if row["noun"]}
            replies = (
                {"yes": answers.aim({"index": named.pop(), "noun": "段"}), "of": "声音"} if len(named) == 1 else {}
            )
            raise CompileError("PLAN_SEGMENT_UNCLEAR", question, replies)
        to = "1.5倍速" if "倍" in said else "降3dB"
        question = (
            f"“{said}”要改的是哪几段，我拿不准。请直接说第几段，比如“第2段和第3段{to}”或“除了第2段，其他段都{to}”。"
        )
        raise CompileError("PLAN_SEGMENT_UNCLEAR", question)
    found = places.positions(segment, len(clips))
    if found is None:
        wide = f"，和“{places.words(segment)}”对不上" if "places" in segment else ""
        raise CompileError("PLAN_SEGMENT_NOT_FOUND", f"作品只有 {len(clips)} 段{wide}，要改哪一段？")
    had = _done_with(document, segment, "had")
    if had.issuperset(found):  # "第3段也一样" after a change of the last of three
        question = (
            f"{'、'.join(f'第{n}段' for n in found)}刚才已经这样改过了。还要改别的地方的话，请说第几段；"
            "要再改一次，请连同数值再说一遍。"
        )
        raise CompileError("PLAN_ALREADY_CHANGED", question)
    return [(n, clips[n - 1]) for n in found if n not in had]


def _had_it(document, segment, key):
    """The positions of the clips that had the change that is to be made again, see ``same_again.beyond_words``: of a
    row those that are ``among`` the clips of others too."""
    count = len(document["plan"]["clips"])
    rows = [(row, *row.get("among", ())) for row in (segment or {}).get(key, ())]
    each = [[set(places.positions(place, count) or ()) for place in row] for row in rows]
    return set().union(*(set.intersection(*clips) for clips in each))


def _done_with(document, segment, key):
    """The clips of ``_had_it`` that need no more of it: with ``had_db`` they had less than is wanted by now."""
    return set() if "had_db" in (segment or {}) else _had_it(document, segment, key)


def _held_before(document, segment, clip):
    """How much of a change of level a clip, or its narration, had before the request, see ``same_again.with_value``."""
    clips = document["plan"]["clips"]
    had = _had_it(document, segment, "had") if "had_db" in (segment or {}) else ()
    return segment["had_db"] if any(clips[n - 1] is clip for n in had) else 0


def _without_own(document, segment, clips, laid_over):
    """``clips`` without those where "第2段旁白也一样" is about their own sound, which had the change: "第2段降3dB".

    ``laid_over`` are the ids of the clips with another voice over them, which did not.
    """
    if segment.get("own") is not False:
        return clips
    had = _done_with(document, segment, "had_own")
    left = [row for row in clips if row[0] not in had or row[1]["id"] in laid_over]
    if clips and not left:
        those = "这几段" if len(clips) > 1 else f"第{clips[0][0]}段"
        question = (
            f"{those}没有单独的旁白，只有画面自带的原声，刚才已经这样改过了。要再改一次的话，请连同数值再说一遍。"
        )
        raise CompileError("PLAN_ALREADY_CHANGED", question)
    return left


def _sounds_over(document, among=()):
    """``{clip id: {track id: whether it sounds within this clip only}}`` for the audio tracks heard during each.

    ``among`` are the ids of clips that change together: a track may then reach into those next to one another.
    """
    spans, _, heard = runtime_bridge.load().judgments.played(document)
    slack, found = 1 / Fraction(str(document["plan"]["fps"])), {}
    for together, row in groupby(spans, key=lambda i: i in among):
        row = list(row)
        for i in row:
            a, b = spans[i]
            since, until = (spans[row[0]][0], spans[row[-1]][1]) if together else (a, b)
            found[i] = {
                track: since - slack <= start and end <= until + slack
                for track, (start, end) in heard.items()
                if start < b and end > a
            }
    return found


def _captions_over(document):
    """``{clip id: the ids of the captions anchored to it or seen during it for more than one frame}``."""
    spans, seen, _ = runtime_bridge.load().judgments.played(document)
    order, frame, found = list(spans), 1 / Fraction(str(document["plan"]["fps"])), {i: set() for i in spans}
    ends = [spans[i][1] for i in order]
    for caption, (start, end) in seen.items():
        found[document["captions"][caption]["clip_id"]].add(caption)
        for i in order[bisect_right(ends, start) :]:
            a, b = spans[i]
            if a >= end:
                break
            if min(b, end) - max(a, start) > frame:
                found[i].add(caption)
    return found


_PICTURE_SWAPPED_ALONE = re.compile(
    rf"{alone.ONLY}[^,;.!?留删剪裁]{{0,20}}?(?:{alone.PICTURE}(?:给我|\s)*(?:替换|换|[往向][前后]|提前|推后|推迟|延后)|(?:替换|换)(?!成)[^,;.!?]{{0,14}}?{alone.PICTURE})"
    r"|(?i:\b(?:replace|swap)\s+(?:only|just)\s+(?:the\s+)?(?:picture|visuals?|image)\b)"
)
_SOUND_NOT_SWAPPED = re.compile(  # "声音还用原来的", "换画面不换声音"
    rf"{alone.SOUND}(?:还是|还|仍然?|依然|就|继续)?(?:保持|保留|维持|用|是)?(?:原来的|原样|原声)"
    rf"|{alone.SOUND}[不别][要用能]?换|[不别][要用能]?换{alone.SOUND}"
)


def _sound_alone_retimed(words, frozen, place):
    """Ask when the words want only the sound of a segment faster or slower: a clip has one speed for both."""
    if alone.sound(words) and "video" not in frozen:
        raise CompileError(
            "PLAN_SOUND_SPEED_NOT_SEPARATE",
            f"{place}的声音不能单独变速，画面会跟着一起变。要整段一起变速的话，请连位置和倍速一起说，"
            "比如“第2段整段改成1.5倍速”。",
        )


def _sound_held(spec):
    return bool({"voice", "sound"} & {*spec["frozen"], *spec["protected"]})


def _sound_freed(spec):
    """Whether these words held the sound and the user has since said that it may change ("声音可以动了")."""
    return not _sound_held(spec) and _sound_held(rules.extract_freeze(rules.default_rules(), spec["normalized"]))


def _picture_alone_retimed(spec, words, place):
    """Ask when the words want only the picture of a segment that is heard faster or slower."""
    if not alone.picture(words) or _sound_freed(spec):
        return
    why = f"{place}的画面不能单独变速，自带的声音会跟着一起变。"
    if {"voice", "sound"} & set(spec["frozen"]):
        raise _contradiction(why + _may_change(spec, "voice", "sound"), _fixed_earlier(spec, "voice", "sound"))
    raise CompileError(
        "PLAN_PICTURE_SPEED_NOT_SEPARATE",
        f"{why}要整段一起变速的话，请连位置和倍速一起说，比如“第2段整段改成1.5倍速”。",
    )


def _picture_alone_swapped(spec, words):
    """Ask when the words want other footage under the sound a segment has: a clip has one source and place for both."""
    beside = alone.PICTURE_ONLY.search(words) or _SOUND_NOT_SWAPPED.search(words)
    swapped = _PICTURE_SWAPPED_ALONE.search(words) or (beside and candidates.replaces_picture(words))
    if swapped and not alone.WITH_SOUND.search(words) and not _sound_held(spec) and not _sound_freed(spec):
        raise CompileError(
            "PLAN_PICTURE_SOURCE_NOT_SEPARATE",
            "画面和自带的声音在同一个片段里，换素材或挪位置时会一起变，现在还不能只动画面、留下原声。"
            "要整段一起改的话，请连位置和改法一起说，比如“第2段整段换成 b.mp4”。",
        )


def _only_picture_named(words):
    """Whether the words say "画面" and nothing of the sound that comes with it: the plan then says so."""
    return bool(re.search(alone.PICTURE, words)) and not alone.WITH_SOUND.search(words)


def _is_heard(clip):
    """Whether a clip's own sound may be heard: a render leaves out a muted one and one at -120 dB."""
    return not clip.get("mute") and float(clip.get("gain_db", 0)) > -120


@functools.lru_cache(maxsize=4)
def _read_again(text):
    """The changes that a request asks for, read once for all of them. Only to look at."""
    return tuple(rules.explicit_ops(rules.default_rules(), nz.analyze(text), materials=0, work_exists=True))


def _own_words(spec, intent):
    """The part of the request that one of its several changes was read from; all of it when that cannot be told.

    "第1段画面和声音都2倍速，第3段只把声音加快" is no leave to retime the picture of clip 3. Words between two
    changes go with the next one when they name a place, and with the one before otherwise.
    """
    text = rules.joined_exception(spec["normalized"])
    if len(spec["intents"]) < 2:
        return text

    def aim(params):
        segment = params.get("segment") or {}
        whose = [segment.get(k) for k in answers.OF_A_PLACE]
        return places.where(segment), whose, sorted({"gain_db", "gain_to_db", "speed"} & set(params))

    ops, wanted = _read_again(spec["normalized"]), aim(intent["params"])
    found = {op["clause"] for op in ops if op["atomic"] == intent["target"] and aim(op["params"]) == wanted}
    if len(found) != 1:
        return text
    mine, own, changes = found.pop(), [], {op["clause"] for op in ops}
    for k, (clause, _) in enumerate(rules.clauses(text)):
        whose = max((c for c in changes if c <= k), default=None)
        following = min((c for c in changes if c >= k), default=None)
        if whose is None or (following is not None and places.groups(clause)):
            whose = following
        if whose == mine:
            own.append(clause)
    return ",".join(own)


def _not_alone(several):
    return "没说要改的段里也有，单独改这几段做不到" if several else "单独改这一段做不到"


def _voice_over(document, position, params, heard, several):
    """The track laid over a clip that words for a voice mean, or ``None`` when only the clip's own sound is there.

    ``heard`` are the tracks over the clip that are not music. "旁白" is one of those, "人声" may be either.
    """
    tracks, laid_over = document["audio_tracks"], params["segment"].get("own") is False
    over = [t for t in heard if _role(t, tracks[t]) == "voice"]
    if not heard:
        if laid_over:
            question = f"第 {position} 段没有单独的旁白，只有画面自带的原声。要改这一段的原声吗？"
            raise CompileError("PLAN_VOICE_AMBIGUOUS", question, {"yes": answers.aim(params["segment"], "原声")})
        return None
    if len(over) != 1 or not laid_over or "speed" in params:
        question = f"第 {position} 段除了画面自带的原声，还有音轨：{'、'.join(heard)}。要改原声还是音轨？"
        raise CompileError("PLAN_VOICE_AMBIGUOUS", question, _which_sound(document, params["segment"], heard))
    if not heard[over[0]]:
        question = f"这条旁白不只在第 {position} 段响，{_not_alone(several)}。要整条旁白一起改吗？"
        raise CompileError("PLAN_VOICE_REACHES_FURTHER", question, {"yes": rules.track_named(over[0]), "of": "旁白"})
    return over[0]


def _which_sound(document, segment, tracks, own=True):
    """What the answers to "要改原声还是音轨？" mean: the clip's own sound, or a track by its id, its place in the
    question or, when it is the only one, "音轨" and the kind of sound it is or, as nothing else is, may be."""
    place = {k: v for k, v in segment.items() if k not in answers.OF_A_PLACE}
    where = "" if segment.get("whole") else answers.aim(place)
    named = {t: where + rules.track_named(t) for t in tracks}  # an id may be any word, "both" and "原声" too
    told = {f"第{n}{kind}": named[t] for n, t in enumerate(tracks, 1) for kind in ("条", "个")}
    if len(tracks) == 1:
        (only,), roles = tracks, {t: _role(t, row) for t, row in document["audio_tracks"].items()}
        kinds = {"voice": "旁白", "music": "音乐"}
        may_be = [roles[only]] if roles[only] else [kind for kind in kinds if kind not in roles.values()]
        told |= dict.fromkeys(["音轨", *map(kinds.get, may_be)], named[only])
    told |= {"原声": answers.aim(segment, "原声")} if own else {}
    every = [*named.values()] + ([told["原声"]] if own else [])
    return told | {"tracks": named} | ({"both": every} if len(every) > 1 else {})


def _music_over(document, position, params, music, others, heard, several):
    """The one piece of music that words for a clip's music mean: heard over it, and over nothing else."""
    if params["segment"]["noun"] in ("条", "首"):  # "第1条音乐" counts the music, not the segments
        music = [t for t, row in document["audio_tracks"].items() if _role(t, row) == "music"]
        if len(music) == 1 and params["segment"]["index"] in (1, -1):
            return music[0]
        named = f"作品里的音乐有：{'、'.join(music)}" if music else "作品里没有单独的音乐轨"
        replies = _which_sound(document, {"whole": True}, music, own=False)
        raise CompileError("PLAN_MUSIC_AMBIGUOUS", f"{named}。要改哪一条声音？", replies)
    if not music:
        why = f"只另有音轨：{'、'.join(others)}" if others else "音乐和原声混在一起"
        question = f"第 {position} 段没有单独的音乐轨（{why}）。要改哪一条声音，还是整段声音一起改？"
        replies = _which_sound(document, params["segment"], others) | {
            "together": answers.aim(params["segment"], "声音")
        }
        raise CompileError("PLAN_MUSIC_NOT_SEPARATE", question, replies)
    if len(music) > 1:
        question = f"第 {position} 段有几条音乐：{'、'.join(music)}。要改哪一条？"
        raise CompileError(
            "PLAN_MUSIC_AMBIGUOUS", question, _which_sound(document, params["segment"], music, own=False)
        )
    if not heard[music[0]]:
        question = f"这条音乐不只在第 {position} 段响，{_not_alone(several)}。要整条音乐一起改吗？"
        raise CompileError("PLAN_MUSIC_REACHES_FURTHER", question, {"yes": rules.track_named(music[0]), "of": "音乐"})
    return music[0]


def _patched_track(spec, document, position, clip, params, heard, words, several=False):
    """The audio track a one-step change is about, or ``None`` for the clip itself.

    ``heard`` is what ``_sounds_over`` tells of the clip, ``words`` what the request says of this change. A clip
    carries its own recorded sound; music and voice-over are separate tracks with one gain each. Words that name
    something this change cannot reach alone, or that they also say to leave alone, become a question.
    """
    named = params["segment"].get("track")
    if named == "captions" or (named == "music" and "speed" in params):
        what, instead = "字幕" if named == "captions" else "音乐", "画面" if "speed" in params else "声音"
        question = f"第 {position} 段的{what}不能单独这样改。要改的是这一段的{instead}吗？"
        whole = answers.aim(params["segment"], "" if "speed" in params else "声音")
        raise CompileError("PLAN_TARGET_NOT_A_CLIP", question, {"yes": whole, instead: whole})
    if named in ("voice", "audio") and "speed" in params:
        _sound_alone_retimed(words, spec["frozen"], f"第 {position} 段")
    music = [t for t in heard if _role(t, document["audio_tracks"][t]) == "music"]
    others = [t for t in heard if t not in music]
    if named == "music":
        stop = _level_left_alone(spec, document, "music")
        if stop:
            raise stop
        return _music_over(document, position, params, music, others, heard, several)
    if named == "voice" and params["segment"].get("own") is not True:
        over = _voice_over(document, position, params, {t: heard[t] for t in others}, several)
        if over:
            return over
    kept = _kept_in_clips(spec, document)
    if "sound" in kept and "speed" in params and _is_heard(clip):
        question = f"原话说声音不动，可变速会连第 {position} 段自带的声音一起变。" + _may_change(spec, "voice", "sound")
        raise _contradiction(question, _fixed_earlier(spec, "voice", "sound"))
    if "speed" in params and _is_heard(clip):
        _picture_alone_retimed(spec, words, f"第 {position} 段")
    if "sound" in kept and "speed" not in params:
        question = f"原话说声音不动，可这样会改动第 {position} 段自带的声音。要改的是哪一条声音？"
        raise _contradiction(question, _fixed_earlier(spec, "voice", "sound"))
    if "picture" in kept and "speed" in params:
        question = f"原话说画面不动，可变速会改动第 {position} 段画面。" + _may_change(spec, "video")
        raise _contradiction(question, _fixed_earlier(spec, "video"))
    return None


def _level_left_alone(spec, document, kind):
    """The question when the words change a sound they, or an earlier turn, leave alone; ``None`` when they do not."""
    but, fixed = _all_except(spec), {"music", "sound"} if kind == "music" else {"voice", "sound"}
    if kind == "music" and (fixed & set(spec["frozen"]) or (but and not but & fixed)):
        question = "原话既要改音乐，又说音乐不动。到底要改哪一条声音？"
        return _contradiction(question, _fixed_earlier(spec, "music"))
    if kind == "voice" and "sound" in _kept_in_clips(spec, document):
        question = "原话说声音不动，可这样会改动画面自带的声音。要改的是哪一条声音？"
        return _contradiction(question, _fixed_earlier(spec, "voice", "sound"))
    return None


def _all_through(spec, document, params):
    """``[(position, clip, track id)]`` for a change of one sound all through the piece ("背景音乐降3dB").

    Its own tracks, the sound the clips were recorded with, or both; ``track id`` is ``None`` for a clip.
    "整体降3dB" goes on around what the words leave alone.
    """
    named, own, tracks = params["segment"]["track"], params["segment"].get("own"), document["audio_tracks"]
    had = _done_with(document, params["segment"], "had")
    clips = [(n, c, None) for n, c in enumerate(document["plan"]["clips"], 1) if _is_heard(c) and n not in had]
    music = [t for t, row in tracks.items() if _role(t, row) == "music"]
    others = [t for t in tracks if t not in music]
    if named == "music":
        stop = _level_left_alone(spec, document, "music")
        if stop:
            raise stop
        if not music:
            why = f"只另有音轨：{'、'.join(others)}" if others else "音乐和原声混在一起"
            question = f"作品里没有单独的音乐轨（{why}）。要改哪一条声音，还是整体声音一起改？"
            replies = _which_sound(document, params["segment"], others) | {"together": "整体声音"}
            raise CompileError("PLAN_MUSIC_NOT_SEPARATE", question, replies)
        return [(None, None, t) for t in music]
    if named == "voice":
        over = [t for t in others if _role(t, tracks[t]) == "voice"]
        if own or not others:
            stop = _level_left_alone(spec, document, "voice")
            if stop:
                raise stop
            clips = _without_own(document, params["segment"], clips, ())
            if clips and own is False:  # "旁白" names a sound the Work does not have
                question = "作品里没有单独的旁白，人说话的声音只有画面自带的原声。要改原声吗？"
                raise CompileError("PLAN_VOICE_AMBIGUOUS", question, {"yes": answers.aim(params["segment"], "原声")})
            return clips
        if over and (own is False or (not clips and over == others)):
            return [(None, None, t) for t in over]
        first = "除了画面自带的原声，还有" if clips else "有"
        question = f"作品里{first}音轨：{'、'.join(others)}。要改{'原声还是音轨' if clips else '哪一条'}？"
        raise CompileError(
            "PLAN_VOICE_AMBIGUOUS", question, _which_sound(document, params["segment"], others, own=bool(clips))
        )
    stops = {kind: _level_left_alone(spec, document, kind) for kind in ("music", "voice")}
    fixed, but, out = set(spec["frozen"]), _all_except(spec), params["segment"].get("without") or {}
    over = {field: "over" in _voices(spec, document, field) for field in voices.FIELDS}
    spared = "sound" in fixed or over["frozen"] or (but and "sound" not in but and not over["frozen_all_except"])
    kept = {*others} if spared else _voice_tracks(spec, document, "frozen")
    kept |= {t for t in music if stops["music"]} | {*_tracks_left_alone(spec, document)}
    spared = _spared_voices(document, out)
    kept |= _called(document, spared) if spared else set()
    kept |= {t for t in tracks if (out.get("track") == "music" or out.get("music")) and _is_music(t, tracks[t])}
    found = [] if stops["voice"] or "own" in spared else clips
    found += [(None, None, t) for t in tracks if t not in kept]
    if not found and (stop := stops["voice"] or stops["music"]):
        if out:  # "整体降3dB,音乐别动" goes on around the music, and so does its part beside a clip of its own
            stop.held = True
        raise stop
    return found


def _nothing_to_hear(spec, document, params):
    """The question when no sound of the Work is what the words change."""
    tracks, muted = document["audio_tracks"], not any(_is_heard(c) for c in document["plan"]["clips"])
    has = [_track_called(document, t) for t in tracks] + ([] if muted else ["画面自带的原声"])
    why = f"作品里现在有声音的只有：{'、'.join(has)}" if has else "作品里各段都是静音，也没有别的音轨"
    return CompileError("PLAN_NOTHING_TO_HEAR", f"{why}，没有找到这句话要改的声音。要改哪一条？")


def _same_level(document, params, found):
    """Ask before one level is set for all of ``found``: it would undo how loud the parts are to one another."""
    if "gain_to_db" not in params or params["segment"]["track"] != "audio":
        return
    rows = [clip if track is None else document["audio_tracks"][track] for _, clip, track in found]
    if len({float(row.get("gain_db", 0)) for row in rows}) > 1:
        level = f"{float(params['gain_to_db']):g}"
        question = (
            f"各段和各条音轨现在的音量不一样，全部设成 {level} dB 会打乱它们之间的大小。"
            "要整体降低或提高多少？比如“整体降3dB”。"
        )
        raise CompileError("PLAN_LEVELS_DIFFER", question)


def _same_speed(params, found):
    """Ask before one speed is set for all of the piece where its clips run at several: "整体1.2倍速" may be meant on top."""
    if not params["segment"].get("all") or params["speed"] == 1:
        return
    now, to = {}, params["speed"]
    for n, clip, _ in found:
        now.setdefault(Fraction(str(clip.get("speed", 1))), []).append(n)
    if len(now) == 1:
        return
    called = {speed: places.words({"places": _runs(clips), "but": False}) for speed, clips in now.items()}
    told = "，".join(f"{clips}是 {float(speed):g} 倍速" for speed, clips in called.items())
    question = f"各段现在的倍速不一样：{told}。都改成 {to:g} 倍速的话，请说“每段{to:g}倍速”"
    each = {clips: round(float(speed) * to, 2) for speed, clips in called.items()}
    low, high = map(float, runtime_bridge.load().judgments.SPEED_RANGE)
    if all(low <= speed <= high for speed in each.values()):
        question += (
            f"；在现在的基础上再乘的话，请说“{'，'.join(f'{clips}{speed:g}倍速' for clips, speed in each.items())}”"
        )
    raise CompileError("PLAN_SPEEDS_DIFFER", question + "。")


def _runs(numbers):
    """``[[first, last]]`` of the numbers that follow one another."""
    out = []
    for n in numbers:
        if out and out[-1][1] == n - 1:
            out[-1][1] = n
        else:
            out.append([n, n])
    return out


def _the_way_said(document, params, found):
    """Ask before "第3段也降" after "第2段音量设为-6dB" makes louder what is at -10 dB now, or "第3段也加速" after
    "第2段改成1.5倍速" slows down what runs at 2x: ``way`` is what was said."""
    way = (params.get("segment") or {}).get("way")
    param = {"up": "gain_to_db", "down": "gain_to_db", "fast": "speed", "slow": "speed"}.get(way)
    if param not in params:
        return
    value, more, wrong = float(params[param]), way in ("up", "fast"), {}
    for n, clip, track in found:
        row, name = (clip, f"第{n}段") if track is None else (document["audio_tracks"][track], f"音轨 {track} ")
        now = float(Fraction(str(row.get("speed", 1)))) if param == "speed" else float(row.get("gain_db", 0))
        if not (value > now if more else value < now):
            wrong.setdefault(now, []).append(name)
    if not wrong:
        return
    place, unit = answers.aim(params["segment"]), "倍速" if param == "speed" else "dB"
    told = [f"{'、'.join(names[:5])}{'等' * (len(names) > 5)}现在是 {now:g} {unit}" for now, names in wrong.items()]
    if param == "speed":
        limits = [float(v) for v in runtime_bridge.load().judgments.SPEED_RANGE]
        verb, set_to, said = "改", "改成", "加快" if more else "放慢"
        example = "" if limits[more] in wrong else f"，比如“{place}改成{limits[more]:g}倍速”"  # as fast as can be
        other = f"请说要几倍速（{limits[0]:g} 到 {limits[1]:g}）{example}。"
    else:
        verb, set_to, said = "设", "把音量设成", "提高" if more else "降低"
        other = f"请说要{'升' if more else '降'}多少，比如“{place}{'升' if more else '降'}3dB”。"
    question = (
        f"{'，'.join(told)}。刚才是{set_to} {value:g} {unit}，照着{verb}就不是{said}了。"
        f"仍然要{verb}成 {value:g} {unit.replace('dB', 'dB ')}吗？不要的话，{other}"
    )
    raise CompileError("PLAN_OTHER_WAY", question, {"anyway": place})


def _placed(document):
    """``({clip id: start}, {(kind, id): (start, end)}, end of the piece)``: seconds, on whole frames like a render."""
    fps, starts, at = Fraction(str(document["plan"]["fps"])), {None: Fraction(0)}, 0
    for c in document["plan"]["clips"]:
        starts[c["id"]] = at / fps
        length = Fraction(str(c["end"])) - Fraction(str(c["start"]))
        at += round(length * fps / Fraction(str(c.get("speed", "1"))))
    laid = {}
    for t, row in document["captions"].items():
        a = starts[row["clip_id"]]
        laid["字幕", t] = (a + Fraction(str(row["start"])), a + Fraction(str(row["end"])))
    for t, row in document["audio_tracks"].items():
        a = starts[row["anchor_clip_id"]] + Fraction(str(row["offset"]))
        laid["音轨", t] = (a, a + Fraction(str(row["end"])) - Fraction(str(row["start"])))
    for t, row in document.get("visual_layers", {}).items():
        a = starts[row["anchor_clip_id"]] + row["offset_frames"] / fps
        laid["叠加画面", t] = (a, a + row["duration_frames"] / fps)
    return {k: v for k, v in starts.items() if k is not None}, laid, at / fps


def _retimed(document, speeds):
    """The note on what keeps its own time while the picture and speech under it change, or ``None``.

    ``speeds`` maps the ids of the clips that change to their new speed.
    A caption, a track or a badge keeps its seconds when a clip gets another speed, and the clips after it move.
    One that would then run past the end, or two captions that would meet, cannot be rendered; cutting them is
    not what the words ask for, so that is a question.
    """
    after = dict(document, plan=dict(document["plan"]))
    after["plan"]["clips"] = [
        dict(c, speed=speeds.get(c["id"], c.get("speed", "1"))) for c in document["plan"]["clips"]
    ]
    (was, laid, _), (now, placed, end) = _placed(document), _placed(after)
    cues = sorted((span, t) for (kind, t), span in placed.items() if kind == "字幕")
    met = [f"字幕 {t} 和 {u}" for ((_, stop), t), ((start, _), u) in zip(cues, cues[1:], strict=False) if stop > start]
    over = [f"{kind} {t}" for (kind, t), (_, stop) in placed.items() if stop > end + Fraction(1, 10**8)]
    if met or over:
        trouble = [f"{'、'.join(rows)} {what}" for rows, what in ((met, "会叠在一起"), (over, "会超出片尾")) if rows]
        which = "、".join(str(n) for n, c in enumerate(document["plan"]["clips"], 1) if c["id"] in speeds)
        question = (
            f"第 {which} 段变速后会变短，{'，'.join(trouble)}，现在还不能连它们一起调整。"
            "要先改好它们的时间，还是换一种改法？"
        )
        raise CompileError("PLAN_RUNS_PAST_THE_END", question)
    ends = dict(zip(now, [*list(now.values())[1:], end], strict=True))
    loose = [
        f"{kind} {t}"
        for (kind, t), (start, stop) in placed.items()
        if any(
            start < ends[c] and stop > now[c] and (c in speeds or start - now[c] != laid[kind, t][0] - was[c])
            for c in now
        )
    ]
    if not loose:
        return None
    why = "时间没有跟着变速调整，和画面、说话的对应位置可能会错开；要对齐的话需要单独改"
    return {"field": "timing", "value": "、".join(loose), "why": why}


def _already_held(spec, intent):
    """How much of the gain change the Work holds already: a conversation gives totals against its base version."""
    applied = (spec.get("session") or {}).get("applied", {})
    return applied.get("gain_db" if len(spec["intents"]) == 1 else f"{intent['id']}.gain_db", 0)


def _patched_values(b, spec, intent, document, clip, target):
    """What one intent sets on a clip, or on an audio track heard in it, within the range that can be rendered."""
    params, change = intent["params"], {}
    if "gain_to_db" in params:
        change["gain_db"] = float(params["gain_to_db"])
    elif "gain_db" in params:
        applied = _held_of_it(spec, intent, document, clip)
        change["gain_db"] = round(float(target.get("gain_db", 0)) + float(params["gain_db"]) - applied, 6)
    if "speed" in params:
        change["speed"] = str(Fraction(str(params["speed"])).limit_denominator(1000))
    if not change:
        raise CompileError("PLAN_PARAMS_UNSUPPORTED: " + ",".join(sorted(params)))
    for param, (low, high), asked in (
        ("speed", b.bridge.judgments.SPEED_RANGE, "速度只能在 {:g} 到 {:g} 倍之间，这次要的是 {:g} 倍速。"),
        ("gain_db", b.bridge.judgments.GAIN_RANGE, "音量增益只能在 {:g} 到 {:g} dB 之间，这次会到 {:g} dB。"),
    ):
        if param in change and not low <= Fraction(str(change[param])) <= high:
            values = (float(low), float(high), float(Fraction(str(change[param]))))
            raise CompileError(
                "PLAN_VALUE_OUT_OF_RANGE", asked.format(*values) + "要改成多少？", {"value": "速度或音量"}
            )
    if "speed" in change and document.get("evidence_protection"):
        question = "这个作品的画面和解说依据是逐条绑定的，变速后要重新核对依据，现在还不能自动做。要改成别的调整吗？"
        raise CompileError("PLAN_EVIDENCE_REVIEW_REQUIRED", question)
    return change


def _nothing_in_the_end(spec, document, out):
    """Takes what one change gives and a later one takes away out of ``out``: "最后1段降3dB" of a plan and "第3段再升
    3dB". What is left without a change comes back as ``{intent id: the answer}``."""
    if not any("over" in (intent["params"].get("segment") or {}) for intent in spec["intents"]):
        return {}
    gone = {}
    for key, row in [*out.items()]:
        if row["set"].get("gain_db") == _level_now(document, key):
            del row["set"]["gain_db"]
        if not row["set"]:
            gone |= dict.fromkeys(out.pop(key)["intents"], f"第 {row['at']} 段" if row["at"] else "声音")
    left = {ident for row in out.values() for ident in row["intents"]}
    question = "{}加在一起没有变化，没有要改的。还要改什么，直接说就行。"
    return {
        ident: CompileError("PLAN_ALREADY_CHANGED", question.format(where))
        for ident, where in gone.items()
        if ident not in left
    }


def _level_now(document, key):
    kind, ident = key
    clips = {clip["id"]: clip for clip in document["plan"]["clips"]}
    return float((clips if kind == "clip" else document["audio_tracks"])[ident].get("gain_db", 0))


def _so_far(out, clip, track, tracks, over):
    """What a change goes on from: the clip or track as it is, with what the request has set there for "再降1dB"."""
    now = clip if track is None else tracks[track]
    return {**now, **out.get(_key(clip, track), {}).get("set", {})} if over == "more" else now


def _track_called(document, track):
    kind = {"music": "音乐", "voice": "旁白"}.get(_role(track, document["audio_tracks"][track]), "音轨")
    return f"{kind} {track}"


def _one_track(document, params, words):
    """``[(position, clip, track id)]`` for a track the words name by its id, on its own or as heard over some clips."""
    segment, tracks, track = params["segment"], document["audio_tracks"], params["segment"]["audio_id"]
    if track not in tracks:
        has = f"有：{'、'.join(tracks)}" if tracks else "没有单独的音轨"
        question = f"作品里没有音轨 {track}，{has}。要改哪一条？"
        raise CompileError("PLAN_TRACK_NOT_FOUND", question, _which_sound(document, segment, tracks))
    if "speed" in params:
        raise CompileError("PLAN_TARGET_NOT_A_CLIP", f"音轨 {track} 不能单独变速。要改的是哪一段？")
    if segment.get("whole"):
        return [(None, None, track)]
    clips = _segment_clips(document, segment)
    heard = _sounds_over(document, {c["id"] for _, c in clips})
    over = [n for n, c in clips if track in heard[c["id"]]]
    if not over or not all(heard[c["id"]].get(track, True) for _, c in clips):
        why = f"不只在第 {over[0]} 段响，{_not_alone(len(clips) > 1)}" if over else f"在{places.words(segment)}没有声音"
        question = f"音轨 {track} {why}。要整条一起改吗？"
        raise CompileError("PLAN_TRACK_REACHES_FURTHER", question, {"yes": rules.track_named(track)})
    return [(over[0], None, track)]


def _aimed_at(spec, document, params, words):
    """``[(position, clip, track id)]`` one change of the request is about; ``track id`` is ``None`` for a clip."""
    segment = params.get("segment") or {}
    if segment.get("audio_id") not in document["audio_tracks"] and (kind := rules.of_a_kind(segment)):
        segment, params = kind, dict(params, segment=kind)
    if "audio_id" in segment:
        return _one_track(document, params, words)
    if segment.get("whole"):
        found = _all_through(spec, document, params)
        if not found:
            raise _nothing_to_hear(spec, document, params)
        _same_level(document, params, found)
        return found
    clips = _segment_clips(document, params.get("segment"))
    heard, several = _sounds_over(document, {c["id"] for _, c in clips}), len(clips) > 1
    other = {i for i, over in heard.items() if any(_role(t, document["audio_tracks"][t]) != "music" for t in over)}
    clips = _without_own(document, segment, clips, other)
    return [
        (n, c, _patched_track(spec, document, n, c, params, heard[c["id"]], words, several=several)) for n, c in clips
    ]


def _left_as_it_is(spec, document, intent, words):
    """``{key: (position, track)}`` of what a change leaves as it is: it had as much before, or nothing is to be added.

    Another change of the same is told beside it then, whichever comes first: "第3段降6dB,最后1段降3dB" when the 3rd
    clip is the last one and at -3 dB already.
    """
    params, segment = intent["params"], intent["params"].get("segment") or {}
    nothing = params.get("gain_db") == 0
    if not segment or not (nothing or ("had_db" not in segment and {"had", "had_own"} & set(segment))):
        return {}
    try:
        aims = _aimed_at(spec, document, same_again.only_the_way(params), words)
    except CompileError:  # asked about where the change itself is read
        return {}
    aims = [row for row in aims if not (nothing and _held_of_it(spec, intent, document, row[1]))]
    return {_key(clip, track): (n, track) for n, clip, track in aims}


def _key(clip, track):
    return ("clip", clip["id"]) if track is None else ("track", track)


def _told_twice(document, position, track, param):
    what = "音量" if param == "gain_db" else "速度"
    which = f"第 {position} 段的{what}" if track is None else f"{_track_called(document, track)} 的音量"
    return CompileError("PLAN_TWO_VALUES", f"这句话给{which}说了两次，不知道按哪一个改。请每一段只说一个值。")


def _none_left(exc, document):
    """A change of all but every clip there is, as one that needs nothing done."""
    if places.among(exc.segment, len(document["plan"]["clips"])):
        return exc
    question = f"{places.words(exc.segment)}一段也不剩，没有要改的。还要改什么，直接说就行。"
    out = CompileError("PLAN_ALREADY_CHANGED", question)
    out.segment = exc.segment
    return out


def _to_change(spec, document, intent, aims):
    """``aims`` without those that a step of nothing leaves as they are: "降3dB" of a plan, then "再升3dB"."""
    params = intent["params"]
    if params.get("gain_db") != 0:
        return aims
    left = [row for row in aims if _held_of_it(spec, intent, document, row[1])]
    if aims and not left:
        question = (
            f"{answers.aim(params.get('segment')) or '声音'}现在就是这个音量，没有要改的。还要改什么，直接说就行。"
        )
        raise CompileError("PLAN_ALREADY_CHANGED", question)
    return left


def _patched_targets(b, spec, document):
    """``{("clip" | "track", id): {"set", "at", "intents", "why"}}`` for everything the intents of a request change.

    ``at`` is the position of the clip the words name, ``why`` tells how each value came about. With them comes what
    there is to tell about the changes that are left out, as their clips had them before.
    """
    out, there, stay, kept = {}, {}, {}, set()
    for intent in spec["intents"]:
        params, words, done = intent["params"], _own_words(spec, intent), set()
        what, left = "speed" if "speed" in params else "gain_db", _left_as_it_is(spec, document, intent, words)
        over = (params.get("segment") or {}).get("over")
        if not over and (at := next((at for key, at in left.items() if key in out and what in out[key]["set"]), None)):
            raise _told_twice(document, *at, what)
        if over == "instead" and what == "gain_db":  # "最后1段改成降3dB" of a clip that had the 3 dB before
            for key in left.keys() & out.keys():
                out[key]["set"][what] = _level_now(document, key)
        # a step goes on from what the clip had; another value for that is told beside it
        anew, nothing = {"had", "had_own"} & set(params.get("segment") or {}), params.get("gain_db") == 0
        try:
            aims = _to_change(spec, document, intent, _aimed_at(spec, document, params, words))
            _same_speed(params, aims) if "speed" in params else None
            _check_taken_back(spec, document, intent, aims)
            _check_what_stays(spec, document, intent, aims)
            _the_way_said(document, params, aims)
            if stop := _track_changed(spec, document, aims):
                raise stop
            tracks = document["audio_tracks"]
            values = [
                _patched_values(b, spec, intent, document, clip, _so_far(out, clip, track, tracks, over))
                for _, clip, track in aims
            ]
        except CompileError as exc:
            exc.segment = params.get("segment")
            if exc.code == "PLAN_SEGMENT_NOT_FOUND" and (exc.segment or {}).get("but") and len(spec["intents"]) > 1:
                exc = _none_left(exc, document)  # "第3段降5dB" takes the last one out of "除了第1段都降3dB"
            none_heard = exc.code == "PLAN_NOTHING_TO_HEAR" and (exc.segment or {}).get("without")
            if exc.code == "PLAN_CONTRADICTS_FREEZE" and _has_it_all(spec, intent):  # "第2段再小一点,音乐别动"
                kept.add(intent["id"])
            quiet = none_heard or exc.held or intent["id"] in kept
            if exc.code == "PLAN_ALREADY_CHANGED" or (quiet and len(spec["intents"]) > 1):
                # only asked about where nothing else is left to do
                there[intent["id"]] = exc
                stay |= {(key, what): nothing for key in left}
                continue
            if exc.code in ("PLAN_SOUND_SPEED_NOT_SEPARATE", "PLAN_PICTURE_SPEED_NOT_SEPARATE"):
                exc.answers = {"yes": answers.aim(exc.segment, "") + "整段", "of": "声音和画面"}
            raise
        stay |= {(key, what): True for key in left if nothing}
        for (position, clip, track), change in zip(aims, values, strict=True):
            key = _key(clip, track)
            if key in done:
                continue  # one piece of music under two of the clips
            done.add(key)
            row = out.setdefault(key, {"set": {}, "at": position, "intents": [], "why": {}})
            for param in change:
                if over:  # "每段降3dB,最后1段再降1dB": one goes on from the other, or stands in its place
                    stay.pop((key, param), None)
                elif param in row["set"] or stay.get((key, param)) or (anew and (key, param) in stay):
                    raise _told_twice(document, position, track, param)
            row["set"].update(change)
            row["intents"].append(intent["id"])
            if "gain_db" in change:
                held, before = _held_of_it(spec, intent, document, clip), over == "more" and row["why"].get("gain_db")
                row["why"]["gain_db"] = _gain_told(spec, intent, words, held)
                if before:
                    row["why"]["gain_db"] = f"这一段先后说了两次，加在一起算，最后一次是 {params['gain_db']:+g} dB"
            if "speed" in change:
                row["why"]["speed"] = _only_picture_named(words)
    there |= _nothing_in_the_end(spec, document, out)
    if there and not out:
        raise next(iter(there.values()))
    for ident in there:  # the step for the others stands for it as well, as for one clip of several that had it
        next(iter(out.values()))["intents"].append(ident)
    told = [exc for ident, exc in there.items() if not exc.held and ident not in kept]  # ``_patch_notes`` tells those
    why = [exc.question.partition("。")[0] for exc in told]
    return out, [{"field": "already_changed", "value": "没有再改", "why": text} for text in why]


_LEVEL = re.compile(r"\d\s*(?:dB|分贝)", re.IGNORECASE)


def _has_it_all(spec, intent):
    """Whether the Work holds all of a change of level from the turns before: of "第2段和音乐都降3dB", then
    "第2段再小一点", nothing is left to do for the music."""
    held = _already_held(spec, intent)
    return bool(held) and set(intent["params"]) <= {"gain_db", "segment"} and intent["params"].get("gain_db") == held


def _held_of_it(spec, intent, document, clip):
    """What the Work holds of a change of level in one clip or its narration: from the turns before, which leaves out
    what the clip had before those, or else from a change before the request."""
    before = _held_before(document, intent["params"].get("segment"), clip)
    return float(_already_held(spec, intent) or before)


def _gain_told(spec, intent, words, applied):
    if "gain_to_db" in intent["params"]:
        return "原话给的是目标值，直接设成这个增益"
    if any(rules.level_step(c) is not None for c, _ in rules.clauses(spec["normalized"])) and not _LEVEL.search(words):
        return f"原话没说多少，“一点”先按 {rules.LEVEL_STEP:g} dB 算；要多少可以直接说数字"
    why = "“降/提高 N dB”按当前增益的相对变化计算"
    if applied:
        why += f"；共 {float(intent['params']['gain_db']):+g} dB，其中 {applied:+g} dB 前面已经写入"
    return why


def _patch_notes(spec, document, targets, timing):
    """What the user is told about the values, when the words alone do not say it."""
    notes, several = [], len(targets) > 1
    own = any(kind == "clip" and "gain_db" in row["set"] for (kind, _), row in targets.items())
    for (kind, target), row in targets.items():
        if "gain_db" in row["set"]:
            where = f"第 {row['at']} 段：" if kind == "clip" else f"{_track_called(document, target)}："
            where = where if several else ""
            notes.append({"field": "gain_db", "value": row["set"]["gain_db"], "why": where + row["why"]["gain_db"]})
        if kind == "track":
            what = _track_called(document, target).split()[0]
            why = f"单独的{what}{'轨' if what != '音轨' else ''}，整条一起改" + ("" if own else "；片段自带的声音不变")
            notes.append({"field": "audio_track", "value": target, "why": why})
    aims = [i["params"].get("segment") or {} for i in spec["intents"]]
    everything = any(aim.get("whole") and aim["track"] == "audio" for aim in aims)
    if everything:
        rest = [_track_called(document, t) for t in document["audio_tracks"] if ("track", t) not in targets]
        rest += [] if own or not any(_is_heard(c) for c in document["plan"]["clips"]) else ["画面自带的原声"]
        if rest:
            notes.append({"field": "gain_db", "value": 0, "why": f"按原话没有动：{'、'.join(rest)}"})
    notes += [timing] if timing else []
    clips = {c["id"]: c for c in document["plan"]["clips"]}
    retimed = {i: row["set"]["speed"] for (kind, i), row in targets.items() if kind == "clip" and "speed" in row["set"]}
    if any(_is_heard(clips[i]) and targets["clip", i]["why"]["speed"] for i in retimed):
        why = "一个片段只有一个速度：画面变速时，这一段自带的声音也一起变"
        notes.append({"field": "sound_speed", "value": "、".join(dict.fromkeys(retimed.values())), "why": why})
    louder = [i for (kind, i), row in targets.items() if kind == "clip" and "gain_db" in row["set"]]
    left = [t for t in document["audio_tracks"] if ("track", t) not in targets]
    if len(louder) > 1 and left and not everything:
        why = "改的是各段自带的声音；单独的音轨没有一起改，要改的话请单独说"
        notes.append({"field": "audio_tracks", "value": "、".join(left), "why": why})
    return notes


def _without_the_kept(document, targets, frozen):
    """``targets`` without what is to stay as it is and does: "第2段再小一点,音乐别动" after both were turned down.

    A step on from several changes asks for each of them anew, and there is nothing left to do for the others.
    """
    held = {("clip", i) for i in frozen["clip_ids"]} | {("track", i) for i in frozen["audio_ids"]}
    clips = {c["id"]: c for c in document["plan"]["clips"]}

    def stands(key, change):
        now = clips[key[1]] if key[0] == "clip" else document["audio_tracks"][key[1]]
        same = {"gain_db": lambda v: float(v) == float(now.get("gain_db", 0))}
        same["speed"] = lambda v: Fraction(str(v)) == Fraction(str(now.get("speed", 1)))
        return all(same[param](value) for param, value in change.items())

    kept = {key: row for key, row in targets.items() if key in held and stands(key, row["set"])}
    left = {key: row for key, row in targets.items() if key not in kept}
    if not left:
        return targets
    first = next(iter(left.values()))["intents"]  # the step for the others stands for it as well
    first += [i for row in kept.values() for i in row["intents"] if i not in first]
    return left


def _fast_patch(b, spec, work, frozen, thresholds):
    document, store, rt = work["state"]["document"], work["store"], b.bridge.rt
    targets, left_out = _patched_targets(b, spec, document)
    targets = _without_the_kept(document, targets, frozen)
    clips = {i: row for (kind, i), row in targets.items() if kind == "clip"}
    tracks = {i: row for (kind, i), row in targets.items() if kind == "track"}
    speeds = {i: row["set"]["speed"] for i, row in clips.items() if "speed" in row["set"]}
    timing = _retimed(document, speeds) if speeds else None
    ordered = [c["id"] for c in document["plan"]["clips"] if c["id"] in clips]
    writes = {"clip_ids": ordered, "caption_ids": [], "audio_ids": sorted(tracks), "tracks": []}
    _check_reach(spec, document, frozen, writes)

    def by(rows):  # one step may do what several parts of the request ask for
        ids = [i["id"] for i in spec["intents"] if any(i["id"] in row["intents"] for row in rows)]
        return ids[0] if len(ids) == 1 else ids

    before, after = _audio_backends(b, document, speeds or None)
    _work_head(b, work, document, [], before)
    propose = {"document": _in("read_work.document", "work-document")}
    if clips:
        b.add(
            "patch",
            "timeline-patch",
            "mechanical",
            writes=dict(writes, audio_ids=[]),
            intent=by(clips.values()),
            params={
                "expected_revision": rt.fingerprint(document["plan"]),
                "allowed_clip_ids": ordered,
                "changes": [{"clip_id": i, "set": clips[i]["set"]} for i in ordered],
            },
            inputs={"plan": _in("read_work.plan", "execution-plan")},
            outputs={"plan": _out("artifact-json:execution-plan.json", "execution-plan")},
        )
        propose["plan"] = _in("patch.plan", "execution-plan")
    edits = [{"audio_id": i, "set": row["set"]} for i, row in tracks.items()]
    b.add(
        "propose",
        "edit-propose",
        "mechanical",
        writes=writes,
        **({"intent": by(tracks.values())} if tracks else {}),
        params={"freeze": None} | ({"edits": edits} if edits else {}),
        inputs=propose,
        outputs={"candidate": _out("result.candidate", "work-document"), "scope": _out("result.scope", "json")},
    )
    changed = ["patch"] if clips else []
    _work_tail(b, store, spec, writes, frozen, thresholds, changed, by(targets.values()), audio_backend=after)
    return _patch_notes(spec, document, targets, timing) + left_out


_TEXT_UNQUOTED = re.compile(rf"(?:{candidates.TEXT_VERB.pattern})(?!\s*:?\s*[\"「『']).*")


def _within_a_revision(spec, materials, heard=True):
    """Ask when the words want what no edit of a segment gives, before anything is judged or written.

    ``heard``: whether any clip of the Work has a sound of its own to hear.
    """
    words = spec["normalized"]
    for m in materials:  # "换成淡入淡出.mp4" names a file
        stem = nz.normalize(Path(m["name"]).stem)
        words = re.sub(f"{re.escape(stem)}|{re.escape(nz.without_digits(stem))}", " ", words, flags=re.I)
    if candidates.CAPTION.search(words):
        words = _TEXT_UNQUOTED.sub("", words)  # what a caption is to say asks for nothing; quoted, it is blank here
    _sound_alone_retimed(words, spec["frozen"], "这一段")
    if heard:
        _picture_alone_retimed(spec, words, "这一段")
        _picture_alone_swapped(spec, words)
    found = rules.effect_asked(words)
    if found:
        raise CompileError(
            "PLAN_EFFECT_UNSUPPORTED",
            f"改一段画面现在只能换素材、改长短、调音量、变速和改字幕文字，还不能“{found}”。"
            "先不做这一项的话，请把其余的改动再说一遍。",
        )


def _local_revision(b, spec, intent, work, materials, frozen, thresholds, content=False, candidate=False):
    document, store = work["state"]["document"], work["store"]
    heard = any(_is_heard(c) for c in document["plan"]["clips"])
    _within_a_revision(spec, materials, heard)
    media = {}
    for m in _media(materials):
        if media.setdefault(m["name"], m["ref"])["sha256"] != m["ref"]["sha256"]:
            raise CompileError("PLAN_MATERIAL_AMBIGUOUS", f"有两个不同的素材都叫“{m['name']}”，请改名后再给我。")
    missing = candidates.replacement_not_among(spec["query"], [m["name"] for m in materials])
    if missing:
        _not_supplied(missing, _media(materials))
    kept = _kept_in_clips(spec, document)
    if kept and candidates.replaces_picture(spec["query"]):
        question = (
            "原话说画面不动，又要换画面。到底要改什么？"
            if "picture" in kept
            else "换素材会连这一段自带的声音一起换掉，现在还不能只换画面、留下原声。"
            + _may_change(spec, "voice", "sound")
        )
        names = _fixed_earlier(spec, "video") if "picture" in kept else []
        names += _fixed_earlier(spec, "voice", "sound") if {"sound", "recording"} & set(kept) else []
        raise _contradiction(question, names)
    named = candidates.read_targets(
        spec["query"], b.bridge.judgments.options({"op": "locate"}, {"document": document})
    )["ids"]
    _check_reach(spec, document, frozen, named or {})
    before, after = _audio_backends(b, document)
    _work_head(b, work, document, [m for m in materials if m["name"] in media], before)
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
            "material_seconds": {m["name"]: m["probe"].get("duration") for m in _media(materials)},
            "policy": "same-length",
        },
        inputs={
            "targets": _in("locate.writes", "json"),
            "document": _in("read_work.document", "work-document"),
        },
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
        params={"freeze": "others", "policy": "same-length", "materials": media, **({"keep": kept} if kept else {})},
        inputs={"document": _in("read_work.document", "work-document"), "edits": _in("choose.edits", "choice")},
        outputs={"candidate": _out("result.candidate", "work-document"), "scope": _out("result.scope", "json")},
    )
    _work_tail(
        b,
        store,
        spec,
        writes,
        frozen,
        thresholds,
        ["locate", "choose"],
        intent["id"],
        audio_backend=after,
        content=content,
        candidate=candidate,
    )
    notes = [{"field": "freeze", "value": "others", "why": "局部修订默认只改点名的目标，其他片段的位置和时长保持不变"}]
    if heard and candidates.replaces_picture(spec["query"]) and _only_picture_named(spec["normalized"]):
        why = "一个片段的画面和声音来自同一个素材：换素材时，这一段自带的声音也一起换"
        notes.append({"field": "sound_source", "value": "new material", "why": why})
    return notes


# ---------------------------------------------------------------- new Works from material (batch 6)

SPEECH_EDIT = "raven-speech-edit"
HIGHLIGHTS = "raven-event-highlights"
CAPTION_WORDS = re.compile(r"字幕|caption|subtitle", re.I)
CLEANUP_WORDS = re.compile(r"精剪|口误|语气词|停顿|说了几遍|重复")
TOP_TITLE = re.compile(r"(顶部|上方|顶上|上面|顶端).{0,4}标题|标题.{0,4}(顶部|上方|顶上|上面)")
# Stated policies; each lands in the plan's assumptions. They pick nothing: the judgment node does.
SPEECH_POLICY = {"phrase_gap": 0.18, "fillers": ["嗯", "啊", "呃", "那个", "就是"], "pad": 0.12, "margin": 0.08}
HIGHLIGHT_POLICY = {"flash_luma": 180, "loud_dbfs": -26, "merge_seconds": 1.0, "lead_seconds": 1.0}
HIGHLIGHT_SCAN = {
    "video": {"width": 32, "height": 18, "delta_threshold": 40},
    "audio": {"sample_rate": 16000, "window_samples": 1600, "rms_threshold_db": -26},
}
SCAN_ROWS = (200_000, 500_000)  # the row limit of an ordinary scan, and the most that one scan is planned for
CAPTION_POLICY = {"phrase_gap": 0.18, "max_chars": 16, "max_cps": 9, "hold_seconds": 0.25, "gap_seconds": 0.04}
TITLE_BAND = 0.22
FONT_SIZES, OUTLINES = (8, 300), (0, 20)  # what a work accepts


def _caption_look(spec, materials, width, height):
    """``(style, characters in a line, notes)`` of the captions: as the words say, or by policy."""
    asked = beyond.caption_style(spec, [m["name"] for m in materials])
    size, chars, line = asked.get("font_size"), CAPTION_POLICY["max_chars"], width * 9 / 10
    if size is None:
        size = _caption_size(width, height)
    else:
        largest = min(FONT_SIZES[1], height, math.floor(line / 4))
        if not FONT_SIZES[0] <= size <= largest:
            question = f"字号 {size} 在 {width}×{height} 的画面里用不了，可以用 {FONT_SIZES[0]} 到 {largest}。请换一个大小，把整句再说一遍。"
            raise CompileError("PLAN_VALUE_OUT_OF_RANGE", question)
        chars = min(chars, math.floor(line / size))
    style, notes = {"font_size": size, "color_rgb": asked.get("color_rgb", "FFFFFF")}, []
    if "color_rgb" in asked:
        notes.append({"field": "caption_color", "value": asked["color_rgb"], "why": "原话说的颜色，按这个色值"})
    if "outline_px" in asked:
        style["outline_px"] = asked["outline_px"]
        if style["outline_px"] is None:
            style["outline_px"] = min(max(round(size / 18), 1), OUTLINES[1])
            notes.append(
                {"field": "caption_outline", "value": style["outline_px"], "why": "原话没说描边多宽，按字号估计"}
            )
        if style["outline_px"] > OUTLINES[1]:
            question = f"描边 {style['outline_px']} 像素太宽，可以用 {OUTLINES[0]} 到 {OUTLINES[1]}。请换一个宽度，把整句再说一遍。"
            raise CompileError("PLAN_VALUE_OUT_OF_RANGE", question)
    return style, chars, notes


def _caption_size(width, height):
    """A tenth of the height, or less where the longest line would not fit across: an upright picture is narrow."""
    line = width * 9 / 10 / CAPTION_POLICY["max_chars"]
    return min(max(round(min(height / 10, line)), FONT_SIZES[0]), FONT_SIZES[1])


def _picture_of(material):
    """``(frame rate, width, height)`` of the picture as it is shown."""
    video = next(s for s in material["probe"]["streams"] if s.get("codec_type") == "video")
    for value in (video.get("avg_frame_rate"), video.get("r_frame_rate")):
        rate = Fraction(value) if value and not value.endswith("/0") else Fraction(0)
        if rate:
            break
    width, height = material_brief.display_size(video)
    if rate < 1 or min(width, height) < 2:
        raise CompileError(
            "PLAN_MATERIAL_UNREADABLE",
            f"{material['name']} 的画面是 {width}×{height}、每秒 {float(rate):g} 帧，剪不了。能换一个文件吗？",
        )
    return rate, width, height


def _output_of(material):
    """The canvas of a new Work: the material's own, or the nearest one that can be rendered."""
    rate, w, h = _picture_of(material)
    rate /= math.ceil(rate / 120)
    shrink = min(Fraction(1), Fraction(8192, max(w, h)))
    width, height = (max(2, math.floor(side * shrink / 2) * 2) for side in (w, h))
    fps = str(rate.numerator) if rate.denominator == 1 else f"{rate.numerator}/{rate.denominator}"
    # cropping the odd line shows nothing; a bar one line wide does
    return {"fps": fps, "width": width, "height": height, "fit": "contain" if width * h == height * w else "cover"}


def _output_notes(material, output):
    """What of the material's picture the output does not keep."""
    (rate, w, h), notes = _picture_of(material), []
    if (w, h) != (output["width"], output["height"]):
        why = f"素材是 {w}×{h}；成片的宽高要是偶数，最大 8192"
        notes.append({"field": "output_size", "value": f"{output['width']}x{output['height']}", "why": why})
    if rate != Fraction(output["fps"]):
        why = f"素材每秒 {float(rate):g} 帧；成片每秒最多 120 帧"
        notes.append({"field": "output_fps", "value": output["fps"], "why": why})
    return notes


def _source_id(material):
    return re.sub(r"[^A-Za-z0-9]+", "-", Path(material["name"]).stem).strip("-").lower() or "source"


def _one_file(spec, materials, test, code, question):
    found = [m for m in materials if test(m["name"].lower())]
    if not found:
        raise CompileError(code, question)
    names, missing = named_files.read(spec["query"], [m["name"] for m in found])
    missing = [name for name in missing if test(name.lower())]
    if missing and not names:
        _not_supplied(missing, found)
    return _the_only([m for m in found if m["name"] in names] or found, "用哪一个文件")


def _transcript_nodes(b, transcript, video):
    b.add(
        "read_transcript",
        "json-read",
        "mechanical",
        params={"file": transcript["ref"], "about": video["ref"]},
        outputs={"transcript": _out("result.data", "json")},
    )
    b.add(
        "transcript",
        "transcript-import",
        "mechanical",
        inputs={"transcript": _in("read_transcript.transcript", "json")},
        outputs={"revision": _out("result.revision", "text"), "duration": _out("result.duration", "number")},
    )


def _new_work_tail(b, store, template, intent_id, thresholds, content, content_inputs):
    """assemble -> init a new Work -> render -> read back -> A2, A3, A5, A4 (the Work exists only in this run)."""
    writes = {
        "clip_ids": {"ref": "assemble.clip_ids"},
        "caption_ids": {"ref": "assemble.caption_ids"},
        "audio_ids": {"ref": "assemble.audio_ids"},
        "tracks": [],
    }
    b.add(
        "init",
        "work-version",
        "commit",
        writes=writes,
        intent=intent_id,
        params={"action": "init", "store": store, "work_id": template, "message": "agent edit", "author": "agent"},
        inputs={"document": _in("assemble.document", "work-document")},
        outputs={"state": _out("result", "work-state"), "version": _out("result.version", "work-version")},
    )
    b.add(
        "readback",
        "work-version",
        "mechanical",
        params={"action": "read", "store": store},
        after=["init"],
        outputs={"state": _out("result", "work-state"), "document": _out("result.document", "work-document")},
    )
    b.add(
        "render_head",
        "work-render",
        "mechanical",
        role="deliverable",
        params={"store": store},
        intent=intent_id,
        inputs={"expected_version": _in("init.version", "work-version")},
        outputs={"video": _out("result.video", "media-ref"), "render": _out("result", "json")},
    )
    head = {"video": _in("render_head.video", "media-ref"), "document": _in("readback.document", "work-document")}
    b.gate("gate_tech", "A2", [{"kind": "work-render"}], inputs=head, covers=["render_head"], thresholds=thresholds)
    b.gate(
        "gate_constraints",
        "A3",
        [{"kind": "sources-unchanged"}],
        inputs={"snapshot": _in("snapshot.snapshot", "json")},
        covers=["init", "render_head"],
        after=["render_head"],
    )
    b.gate(
        "gate_content",
        "A5",
        content,
        thresholds=thresholds,
        covers=["init", "render_head"],
        inputs={**head, **content_inputs},
    )
    b.gate(
        "gate_readback",
        "A4",
        [{"kind": "commit-readback"}, {"kind": "render-readback"}],
        inputs={
            "state": _in("readback.state", "work-state"),
            "committed_version": _in("init.version", "work-version"),
            "candidate_document": _in("assemble.document", "work-document"),
            "render": _in("render_head.render", "json"),
            "video": _in("render_head.video", "media-ref"),
        },
        covers=["init", "render_head"],
    )


def _within_speech_rule(spec, intent):
    """Ask when the words want more than the cleanup rule does; name only what it would really cut for them.

    Pauses between two sentences are always closed, and either all fillers (or earlier takes) go or none.
    """
    wanted = candidates.sentences_chosen(spec["query"])
    seconds = intent["params"].get("target_duration_s") or task_spec.target_duration(spec["normalized"])
    wishes = candidates.cleanup_wishes(spec["query"])
    names = {"filler": "语气词", "retake": "重说的前几遍"}
    partly = [name for kind, name in names.items() if wishes.get(kind) == "some"]
    if wanted:
        beyond = f"按“{wanted}”挑句子"
    elif seconds:
        beyond = f"保证剪到 {seconds:g} 秒"
    elif wishes.get("pause", "drop") != "drop":
        beyond = "保留停顿"
    elif partly:
        beyond = "只留一部分" + "和".join(partly)
    else:
        return
    cuts = "、".join(["停顿", *(name for kind, name in names.items() if wishes.get(kind) != "keep")])
    raise CompileError("PLAN_SPEECH_RULE_ONLY", f"口播精剪现在能去掉的是{cuts}，还不能{beyond}。先只做前面说的这些吗？")


def _speech_cleanup(b, spec, intent, materials, store, thresholds):
    # A5 holds the result to the rule below: every sentence that is no filler and no earlier take stays.
    _within_speech_rule(spec, intent)
    video = _one_material(spec, materials)
    transcript = _one_file(
        spec,
        materials,
        lambda n: n.endswith(".json"),
        "PLAN_TRANSCRIPT_REQUIRED",
        "请提供逐字稿（带每个词时间的 JSON）。",
    )
    output = _output_of(video)
    b.add(
        "snapshot",
        "source-snapshot",
        "mechanical",
        params={"sources": [video["ref"], transcript["ref"]]},
        outputs={"snapshot": _out("result", "json")},
    )
    _transcript_nodes(b, transcript, video)
    b.add(
        "phrases",
        "speech-options",
        "mechanical",
        params={"phrase_gap": SPEECH_POLICY["phrase_gap"], "fillers": SPEECH_POLICY["fillers"], "source_id": "speech"},
        inputs={"transcript": _in("read_transcript.transcript", "json")},
        outputs={
            "options": _out("result.options", "json"),
            "must_keep": _out("result.must_keep", "json"),
            "expected_text": _out("result.expected_text", "text"),
            "transcripts": _out("result.transcripts", "json"),
        },
    )
    b.add(
        "takes",
        "select",
        "judgment",
        intent=intent["id"],
        params={
            "question": "按原话保留哪些句子？每句标了是否只有语气词、是否是下一句的前一次说法。",
            "request": spec["query"],
            "min": 1,
        },
        inputs={"options": _in("phrases.options", "json")},
        outputs={"chosen": _out("result.chosen", "json")},
    )
    b.add(
        "cut",
        "speech-cut",
        "mechanical",
        params={
            "fps": output["fps"],
            "pad": SPEECH_POLICY["pad"],
            "margin": SPEECH_POLICY["margin"],
            "evidence": transcript["ref"],
        },
        inputs={
            "transcript": _in("read_transcript.transcript", "json"),
            "duration": _in("transcript.duration", "number"),
            "chosen": _in("takes.chosen", "json"),
        },
        outputs={
            "segments": _out("result.segments", "json"),
            "protected_word_ids": _out("result.protected_word_ids", "json"),
        },
    )
    b.add(
        "compile",
        "speech-plan-compile",
        "mechanical",
        intent=intent["id"],
        params={"output": output, "allow_reorder": False},
        inputs={
            "transcript": _in("read_transcript.transcript", "json"),
            "expected_revision": _in("transcript.revision", "text"),
            "segments": _in("cut.segments", "json"),
            "protected_word_ids": _in("cut.protected_word_ids", "json"),
        },
        outputs={
            "plan": _out("artifact-json:execution-plan.json", "execution-plan"),
            "decisions": _out("artifact-json:speech-decisions.json", "json"),
        },
    )
    b.add(
        "assemble",
        "document-assemble",
        "mechanical",
        inputs={"plan": _in("compile.plan", "execution-plan")},
        outputs=_assembled(),
    )
    _new_work_tail(
        b,
        store,
        "speech-cleanup",
        intent["id"],
        thresholds,
        [{"kind": "speech-cuts"}, {"kind": "picture-defects"}, {"kind": "sound-defects"}],
        {
            "transcripts": _in("phrases.transcripts", "json"),
            "must_keep": _in("phrases.must_keep", "json"),
            "expected_text": _in("phrases.expected_text", "text"),
        },
    )
    return _output_notes(video, output) + [
        {"field": "phrases", "value": SPEECH_POLICY["phrase_gap"], "why": "停顿不短于这个秒数就当作两句之间"},
        {"field": "fillers", "value": SPEECH_POLICY["fillers"], "why": "按常见语气词表标出只有语气词的句子"},
        {
            "field": "takes",
            "value": "开头相同的相邻句视为同一句的多次说法，规则保留最后一次；A5 按这条规则核对必须保留的句子",
            "why": "原话：同一句说了几遍的只留最后一次完整的",
        },
    ]


def _assembled():
    return {
        "document": _out("result.document", "work-document"),
        "clip_ids": _out("result.clip_ids", "json"),
        "caption_ids": _out("result.caption_ids", "json"),
        "audio_ids": _out("result.audio_ids", "json"),
    }


def _scan_rows(material, rate):
    """The row limit for scanning a whole recording: its frames or sound windows, whichever are more, and a tenth."""
    duration, audio = float(material["probe"]["duration"]), HIGHLIGHT_SCAN["audio"]
    per_second = max(rate, Fraction(audio["sample_rate"], audio["window_samples"]))
    usual, most = SCAN_ROWS
    if duration * per_second > most:
        whole, piece = f"{duration / 3600:.1f}", math.floor(most / per_second / 360) / 10
        raise CompileError(
            "PLAN_MATERIAL_TOO_LONG",
            f"{material['name']} 有 {whole} 小时，一次最多能找 {piece:g} 小时里的高光时刻。"
            "请先截成几段，要先剪哪一段？",
        )
    return max(usual, math.ceil(duration * per_second * 1.1))


_A_HIGHLIGHT = re.compile(r"\s*(?:左右|以内|长)?的?\s*(?:高光|集锦|精彩|highlight)")  # "一条12秒的高光"


def _highlights(b, spec, intent, materials, store, thresholds):
    video = _one_material(spec, materials)
    # a scenario settled after compiling (an answer, a model) comes without the parameters of the words
    target = intent["params"].get("target_duration_s") or task_spec.target_duration(spec["normalized"])
    if not target:
        words = spec["normalized"]
        rows = [(seconds, end) for seconds, (_, end) in nz.parse_durations(words) if seconds > 0]
        named = {seconds for seconds, end in rows if _A_HIGHLIGHT.match(words, end)} or {row[0] for row in rows}
        if len(named) != 1:  # none, or the length of the material as well
            raise CompileError("PLAN_DURATION_REQUIRED", "高光要剪多长？")
        target = named.pop()
    target = float(target)
    duration = float(video["probe"]["duration"])
    if target > duration:
        raise CompileError("PLAN_DURATION_TOO_LONG", f"素材只有 {duration:.1f} 秒，高光要剪多长？")
    output, wish = _output_of(video), candidates.read_moments(spec["query"])
    if wish["unclear"]:
        asked = f"“{wish['unclear']}”没有看明白：欢呼和闪光的地方，哪些要放进高光，哪些不要？"
        raise CompileError("PLAN_MOMENTS_UNCLEAR", asked)
    rows = _scan_rows(video, _picture_of(video)[0])
    b.add(
        "snapshot",
        "source-snapshot",
        "mechanical",
        params={"sources": [video["ref"]]},
        outputs={"snapshot": _out("result", "json")},
    )
    b.add(
        "scan",
        "media-signal-scan",
        "mechanical",
        params={"source": video["ref"], "start": 0, "end": duration, "max_rows": rows, **HIGHLIGHT_SCAN},
        outputs={"scan": _out("result", "json")},
    )
    b.add(
        "moments",
        "highlight-options",
        "mechanical",
        params={
            **{k: HIGHLIGHT_POLICY[k] for k in ("flash_luma", "loud_dbfs", "merge_seconds")},
            **({k: wish[k] for k in ("wanted", "unwanted") if wish[k]} if wish["named"] else {}),
            **({"every": wish["every"]} if wish["every"] else {}),
        },
        inputs={"scan": _in("scan.scan", "json")},
        outputs={name: _out("result." + name, "json") for name in ("options", "peaks", "required")},
    )
    b.add(
        "pick",
        "select",
        "judgment",
        intent=intent["id"],
        params={
            "question": "哪些时刻进高光？每个时刻标了有没有闪白、有没有响度峰。",
            "request": spec["query"],
            "min": 1,
        },
        inputs={"options": _in("moments.options", "json")},
        outputs={"chosen": _out("result.chosen", "json")},
    )
    b.add(
        "cut",
        "highlight-cut",
        "mechanical",
        intent=intent["id"],
        params={
            "target_seconds": target,
            "lead_seconds": HIGHLIGHT_POLICY["lead_seconds"],
            "duration": duration,
            "output": output,
            "source": video["ref"],
            "source_id": _source_id(video),
        },
        inputs={
            "chosen": _in("pick.chosen", "json"),
            "peaks": _in("moments.peaks", "json"),
            "required": _in("moments.required", "json"),
        },
        outputs={
            "plan": _out("result.plan", "execution-plan"),
            "segments": _out("result.segments", "json"),
            "peaks": _out("result.peaks", "json"),
        },
    )
    b.add(
        "assemble",
        "document-assemble",
        "mechanical",
        inputs={"plan": _in("cut.plan", "execution-plan")},
        outputs=_assembled(),
    )
    _new_work_tail(
        b,
        store,
        "highlights",
        intent["id"],
        thresholds,
        [
            {"kind": "highlight-coverage", "target_seconds": target},
            {"kind": "picture-defects"},
            {"kind": "sound-defects"},
        ],
        {"segments": _in("cut.segments", "json"), "peaks": _in("cut.peaks", "json")},
    )
    return _output_notes(video, output) + [
        {
            "field": "moments",
            "value": {"white_luma": HIGHLIGHT_POLICY["flash_luma"], "loud_dbfs": HIGHLIGHT_POLICY["loud_dbfs"]},
            "why": "候选时刻按测得的闪白与响度峰值列出，不判断精彩程度",
        },
        {
            "field": "window",
            "value": "时刻前 1 秒起（每段不到 2 秒时，时刻放在正中），每段等长，总长按原话；挨得太近的时刻接成一段",
            "why": "原话只给了总时长",
        },
    ]


def _captions(b, spec, intent, materials, store, thresholds):
    video = _one_material(spec, materials)
    transcript = _one_file(
        spec,
        materials,
        lambda n: n.endswith(".json"),
        "PLAN_TRANSCRIPT_REQUIRED",
        "请提供逐字稿（带每个词时间的 JSON）。",
    )
    font = _one_file(
        spec,
        materials,
        lambda n: n.endswith(named_files.FONT_SUFFIXES),
        "PLAN_FONT_REQUIRED",
        "字幕用哪个字体？请附上字体文件。",
    )
    output = _output_of(video)
    w, h = output["width"], output["height"]
    look, chars, look_notes = _caption_look(spec, materials, w, h)
    policy = {**CAPTION_POLICY, "max_chars": chars}
    band = round(h * TITLE_BAND)
    placements = [
        {"id": "bottom", "position": "画面底部", "margin_v": round(h * 0.09)},
        {"id": "top", "position": "画面顶部", "margin_v": h - band},
    ]
    b.add(
        "snapshot",
        "source-snapshot",
        "mechanical",
        params={"sources": [video["ref"], transcript["ref"], font["ref"]]},
        outputs={"snapshot": _out("result", "json")},
    )
    _transcript_nodes(b, transcript, video)
    b.add(
        "cues",
        "caption-options",
        "mechanical",
        intent=intent["id"],
        params={
            **policy,
            "output": output,
            "font": font["ref"],
            **look,
            "source_id": _source_id(video),
            "placements": placements,
        },
        inputs={
            "transcript": _in("read_transcript.transcript", "json"),
            "duration": _in("transcript.duration", "number"),
        },
        outputs={
            "captions": _out("result.captions", "json"),
            "plan": _out("result.plan", "execution-plan"),
            "caption_style": _out("result.caption_style", "json"),
            "placements": _out("result.placements", "json"),
        },
    )
    b.add(
        "placement",
        "select",
        "judgment",
        intent=intent["id"],
        params={"question": "字幕放在哪里？", "request": spec["query"], "min": 1, "max": 1},
        inputs={"options": _in("cues.placements", "json")},
        outputs={"chosen": _out("result.chosen", "json")},
    )
    b.add(
        "assemble",
        "document-assemble",
        "mechanical",
        inputs={
            "plan": _in("cues.plan", "execution-plan"),
            "captions": _in("cues.captions", "json"),
            "caption_style": _in("cues.caption_style", "json"),
            "placement": _in("placement.chosen", "json"),
        },
        outputs=_assembled(),
    )
    protected = []
    assumptions = [
        {
            "field": "cues",
            "value": {k: policy[k] for k in ("phrase_gap", "max_chars", "max_cps")},
            "why": "一屏一句：按停顿分句，过长再按词拆",
        }
    ]
    assumptions += look_notes
    if TOP_TITLE.search(spec["query"]):
        protected = [{"id": "title", "rect": {"x": 0, "y": 0, "width": w, "height": band}}]
        assumptions.append(
            {
                "field": "title",
                "value": protected[0]["rect"],
                "why": f"原话说顶部有标题：按画面上方 {TITLE_BAND:.0%} 估计",
            }
        )
    _new_work_tail(
        b,
        store,
        "captions",
        intent["id"],
        thresholds,
        [{"kind": "caption-layout", "protected_regions": protected}, {"kind": "picture-defects"}],
        {},
    )
    return _output_notes(video, output) + assumptions


NEW_WORK = {"speech-cleanup": _speech_cleanup, "highlights": _highlights, "captions": _captions}
JOBS = {
    **{"speech-cleanup": "口播精剪", "highlights": "剪高光", "captions": "加字幕"},
    **{"color-lut-apply": "套 LUT ", "audio-extract": "提取音频", "frame-extract": "截图"},
}


# Said of a cleanup: "画面不要剪", "只剪声音"; "只去掉人声里的停顿" says where the pauses are
_SOUND_CUT_ALONE = re.compile(
    r"画面(?:都|也|就|先|可|千万)*(?:不要|别|不能|不许|不用|不)(?:剪|删|切|裁)"
    r"|(?:不要|别|不能|不许|不用)(?:剪|删|切|裁)(?:掉|到|短)?画面(?![里中上])"
    r"|(?<!不)[只仅](?:动|剪|改|处理|裁|删|去)(?:掉|短)?(?:声音|音频|音轨|人声)(?![里中])"
)


def _within_new_work(spec, template):
    """Ask when the words hold what a template changes, and note what it does with the rest they hold.

    Nothing later would notice: A3 compares only the source files of a new Work, and those never change.
    """
    job = JOBS[template]
    _whole_source(spec, job)
    frozen, but = set(spec["frozen"]), rules.reached(_all_except(spec))
    if template == "captions":
        if "captions" in frozen or (but and "captions" not in but):
            question = "原话说字幕别动，又要按逐字稿加字幕。要加的话，回我“字幕可以动了”。"
            raise CompileError("PLAN_CONTRADICTS_FREEZE", question)
        return []
    held = [k for k in ("video", "sound", "voice") if k in frozen]
    said = candidates.freeze_words(spec["query"])
    if "音量" in said and "声音" not in said:
        held = [k for k in held if k != "sound"]  # the level stays as it is in every cut
    apart = [] if not but or "video" in but else ["video"]
    apart += [] if not but or but & {"sound", "voice"} else ["sound"]
    asked = list(dict.fromkeys([*apart, *(held if template == "speech-cleanup" else [])]))
    if asked:
        names = "和".join(_KINDS[k] for k in asked)
        question = f"{job}会把画面和声音一起剪短，原话说{names}别动。可以一起剪的话，回我“{names}可以动了”。"
        raise CompileError("PLAN_CONTRADICTS_FREEZE", question)
    if _SOUND_CUT_ALONE.search(spec["normalized"]):
        question = f"{job}会把画面和声音一起剪短，还不能只剪声音。可以一起剪的话，请去掉这个限制再说一遍。"
        raise CompileError("PLAN_CONTRADICTS_FREEZE", question)
    notes = [("music", "素材里混着的音乐分不开，会跟着画面和人声一起剪")] if "music" in frozen else []
    notes += [(k, "只挑选片段，选中的部分不做别的改动") for k in held]
    return [{"field": "frozen", "value": _KINDS[k], "why": why} for k, why in notes]


def _ask_what_is_missed(spec, job, materials, **read):
    """Ask about what the words want and ``job`` does not do; return the clauses that told it nothing."""
    missed, silent = beyond.passed_over(spec, job, names=[m["name"] for m in materials], **read)
    if missed:
        said = "”“".join(missed)
        question = f"这句话里的“{said}”，{JOBS[job]}时还做不到，或者没有看懂。先不管的话，请去掉后再说一遍。"
        if job == "color-lut-apply":
            question += "要调强度的话，请说百分比，例如“以50%强度套上”。"
        raise CompileError("PLAN_BEYOND_TEMPLATE", question)
    return silent


def _all_of_it(b, spec, template, materials):
    """Ask about what the words want and the template does not do; note the clauses that told it nothing."""
    names = [m["name"] for m in materials]
    params = {n["id"]: n.get("params", {}) for n in b.nodes}
    read = beyond.caption_style(spec, names)["spans"] if template == "captions" else ()
    seconds = params["cut"]["target_seconds"] if template == "highlights" else None
    silent = _ask_what_is_missed(spec, template, materials, seconds=seconds, read=read)
    return [{"field": "unread", "value": c, "why": "没有对应的做法，按默认处理"} for c in silent]


# ---------------------------------------------------------------- entry point


# What a new-work template does by itself: a clause about this is not another job.
OWN_WORDS = {
    "speech-cleanup": CLEANUP_WORDS,
    "captions": CAPTION_WORDS,
    "highlights": re.compile(r"高光|集锦|精彩|欢呼|掌声|尖叫|闪光|闪白|highlight", re.I),
}


# ``Session._version_answer`` reads the answers to this one
RESTORE_OR_CHANGE = "先恢复到那一版（恢复好再说一遍要做的改动），还是直接在现在这一版上改？"
WHICH_VERSION = "请说清是第几版，连同要做的改动；就在现在这一版上改的话，说“直接在现在这一版上改”。"


def _other_jobs(spec, template):
    """The jobs the request holds beyond the one this template does, in the user's terms."""
    rows = []
    for intent in spec["intents"]:
        clause = str(intent.get("source", "")).partition("clause:")[2]
        if intent["kind"] == "scenario":
            if intent["target"] in (None, spec["scenario"]):
                continue
            if clause and template in OWN_WORDS and OWN_WORDS[template].search(clause):
                continue
        elif template == "local-revision" and intent["target"] == "timeline-patch":
            # Changing a segment of the Work is what the revision's own judgments write, from words that name it.
            # "再快一点" names none: it goes on from the turn before.
            if intent["source"] == "session:relative":
                rows.append("接着上一次的改动再调")
            continue
        entry = next((e for e in cards.load_index()["entries"] if e["id"] == intent["target"]), None)
        rows.append(clause or (entry or {}).get("title") or intent["target"])
    return list(dict.fromkeys(rows))


READ_ONLY_TEMPLATES = ("fast-path/media-inspect", "fast-path/frame-extract", "fast-path/audio-extract")


def template_for(spec, work):
    """The template that covers the request. One plan does one job: a request with another job in it is
    asked about, never compiled into a plan that leaves that job out. Every template that changes a Work or
    makes a video renders it, so a request for a plan, an analysis or an editable project alone has none."""
    template = _template_named(spec, work)
    if spec["delivery_mode"] not in ("PRODUCE", "REVISION") and template not in READ_ONLY_TEMPLATES:
        editable = spec["delivery_mode"] == "EDITABLE"  # asked for, but no template makes one
        raise CompileError("PLAN_TEMPLATE_UNAVAILABLE" if editable else "PLAN_NOTHING_TO_RENDER", None)
    others = [] if template.startswith("fast-path/") else _other_jobs(spec, template)
    if others:
        raise CompileError(
            "PLAN_SEVERAL_JOBS",
            f"这句话里不止一件事（还有：{'；'.join(others)}），一次只能做一件。先做哪一件？",
        )
    return template


def _template_named(spec, work):
    atomic = [i for i in spec["intents"] if i["kind"] == "atomic"]
    whole = len(atomic) == len(spec["intents"]) and all(i["complete"] for i in atomic)
    kinds = {i["target"] for i in atomic}
    if spec["routing"]["decision"] == "fast_path" and whole and (len(atomic) == 1 or kinds == {"timeline-patch"}):
        if atomic[0]["target"] == "work-version":  # the agent reads which version it was, and restores it
            raise CompileError("PLAN_TEMPLATE_UNAVAILABLE", None)
        return "fast-path/" + atomic[0]["target"]
    if spec.get("scenario") == LOCAL_REVISION and work is not None:
        return "local-revision"
    if work is None and spec.get("scenario") == HIGHLIGHTS:
        return "highlights"
    if work is None and spec.get("scenario") == SPEECH_EDIT:
        captions, cleanup = CAPTION_WORDS.search(spec["query"]), CLEANUP_WORDS.search(spec["query"])
        if captions and cleanup:
            raise CompileError("PLAN_TEMPLATE_AMBIGUOUS", "这次是先精剪口播，还是给原视频加字幕？")
        return "captions" if captions else "speech-cleanup"
    raise CompileError("PLAN_TEMPLATE_UNAVAILABLE", None)


def _from_this_version(session, state):
    """Raises the question when the words start from another version than the one the Work is at.

    A number this conversation did not deliver is looked up in the Work's own history; one restored since is
    the current version again, whatever its new number.
    """
    named, now = session.get("base_version"), state.get("sequence")
    if named and now is not None:
        n = named["number"]
        past = {row["sequence"]: row["digest"] for row in state.get("history", ())}
        if n == now or past.get(n) == state["document_sha256"]:
            if not (session["base_is_older"] and session["relative"]):
                return
        elif n not in past:
            raise CompileError("PLAN_BASE_UNKNOWN", f"这个作品现在一共 {now} 版，没有第 {n} 版。{WHICH_VERSION}")
        else:
            raise CompileError(
                "PLAN_BASE_NOT_CURRENT", f"作品现在是第 {now} 版，第 {n} 版是更早的一版。{RESTORE_OR_CHANGE}"
            )
    elif named and not named["known"]:
        raise CompileError("PLAN_BASE_UNKNOWN", f"对不上第 {named['number']} 版是哪一版。{WHICH_VERSION}")
    if session.get("base_is_older"):
        raise CompileError(
            "PLAN_BASE_NOT_CURRENT", f"这次要从更早的一版改起，可作品里已经有后来的改动。{RESTORE_OR_CHANGE}"
        )


def profile_for(template):
    """The acceptance profile a template's plan is judged by."""
    if template == "local-revision":
        return "local-revision"
    return "produce" if template in NEW_WORK else "fast-path"


def compile_plan(spec, *, trace_id, work=None, materials=(), profile=None, store=None, delivery="final"):
    """``work`` is ``{"store": absolute path, "state": work-version read result}`` or None; ``store``
    is where a template that makes a new Work puts it (a path that does not exist yet).
    ``delivery="candidate"`` compiles a plan whose result nobody has adopted yet: a revision stops
    before the commit; a template that makes a new Work puts it at ``store``, apart from any other.

    Returns ``plan-graph/1``. Raises ``CompileError`` when the spec still asks a blocking question or
    no template covers it; the caller turns that into a question, never into a guessed plan.
    """
    bridge = runtime_bridge.load()
    if delivery not in ("final", "candidate"):
        raise ValueError("PLAN_DELIVERY_UNKNOWN: " + str(delivery))
    if spec.get("ask") and spec["ask"].get("blocking"):
        raise CompileError("PLAN_BLOCKED_BY_QUESTION", spec["ask"].get("question"))
    profile = profile or bridge.acceptance.load_profile("fast-path")
    thresholds = profile["thresholds"]
    template = template_for(spec, work)
    document = work["state"]["document"] if work else None
    frozen, frozen_notes = frozen_targets(spec, document)
    if work is not None and template in ("local-revision", "fast-path/timeline-patch"):
        session = spec.get("session") or {}
        _from_this_version(session, work["state"])
        moved = [row["said"] for row in session.get("fixed_places", ()) if row["moved"]]
        unclear = [
            row["said"][a:b].strip()
            for row in session.get("fixed_places", ())
            for a, b in candidates.unplaced(row["said"])
        ]
        if unclear and not moved:
            question = (
                f"“{'”“'.join(dict.fromkeys(unclear))}”是哪几段，我看不出来。请用第几段说，比如“第2段和第3段别动”，"
                "连同要做的改动；都可以动的话，说“都可以动了”。"
            )
            raise CompileError("PLAN_FIXED_PLACE_UNCLEAR", question, {"places": "别动"})
        if moved:
            question = (
                f"前面说过“{'”“'.join(moved)}”，之后片段的数量或顺序可能变过。现在是第几段别动？"
                "请像“第2段别动”这样再说一遍，连同要做的改动；都可以动的话，说“都可以动了”。"
            )
            raise CompileError("PLAN_FIXED_PLACE_MOVED", question, {"places": "别动"})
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
            candidate=delivery == "candidate",
        )
    elif delivery == "candidate" and template not in NEW_WORK:
        raise CompileError("PLAN_CANDIDATE_UNAVAILABLE: " + template)
    elif template in NEW_WORK:
        if store is None:
            raise CompileError("PLAN_WORK_LOCATION_REQUIRED", "新作品保存在哪里？")
        intent = next(i for i in spec["intents"] if i["kind"] == "scenario" and i["target"] == spec["scenario"])
        kept = _within_new_work(spec, template)
        assumptions = [*NEW_WORK[template](b, spec, intent, materials, str(store), thresholds), *kept]
        assumptions += _all_of_it(b, spec, template, materials)
    elif template == "fast-path/timeline-patch":
        if work is None:
            raise CompileError("PLAN_WORK_REQUIRED", "要改哪个作品？请先打开或创建作品。")
        assumptions = _fast_patch(b, spec, work, frozen, thresholds)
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
        "assumptions": [*assumptions, *(a for a in spec["assumptions"] if a["field"] == task_spec.LEFT_OPEN)],
        "downgrades": b.downgrades,
        "base": (
            {"version": work["state"]["version"], "document_sha256": work["state"]["document_sha256"]} if work else None
        ),
        "nodes": b.nodes,
    }
    if delivery != "final":
        plan["delivery"] = delivery
    return plan
