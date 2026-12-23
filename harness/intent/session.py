"""Session intent stack (roadmap batch 1.3, M3.6, gap G4): follow-up turns in one conversation.

Keyless and deterministic. Each turn is compiled by ``task_spec.compile_spec`` and then settled
against the conversation so far:

- an answer to the previous question (``第一个``, or an option's label) takes that option;
- a correction (``不对，是第三段``, ``不是访谈，是单人口播``, ``我要的是…``) records the old understanding
  as rejected: a bare segment swaps the segment in the previous intents, anything else is routed
  again with the rejected scenario left out, and a remainder that names no scenario only changes
  the delivery mode;
- a relative change (``再短一点``, ``再快一点``, ``再大声一点``) takes the value from the active intent
  and moves it one default step; the value used is written down as an assumption;
- a follow-up that names no scenario (``再来一版``) keeps the active scenario;
- ``刚才那版``, ``上一版``, ``第2版`` point at the turn that delivered that version;
- frozen objects, protected items and negations stated earlier stay in force.

Relative changes and corrections produce absolute values against the same base as the turn they
change (``+3dB`` then ``再大声一点`` is ``+6dB`` on the original, not ``+3dB`` on top of ``+3dB``), so
redoing a turn never compounds. Nothing here calls a model; what the stack cannot settle stays a
question in the spec. Lifting an earlier constraint (``背景音乐现在可以动了``) is not handled yet.
"""

import copy
import json
import re

from harness.intent import normalize as nz
from harness.intent import route, task_spec

WRITE_MODES = ("PRODUCE", "REVISION", "EDITABLE")
NAMED_MIN_SCORE = 0.3  # below this the turn is treated as naming no scenario of its own
CORRECTION_QUESTION = "哪里不对？可以直接说要改成什么，比如“是第三段”或“我要的是竖版”。"
STEPS = {"target_duration_s": 0.2, "speed": 0.25, "gain_db": 3.0}  # the duration step is a ratio
LABELS = {"target_duration_s": "目标时长（秒）", "speed": "倍速", "gain_db": "增益（dB）"}
WORDS = {
    ("target_duration_s", -1): "shorter",
    ("target_duration_s", 1): "longer",
    ("speed", 1): "faster",
    ("speed", -1): "slower",
    ("gain_db", 1): "louder",
    ("gain_db", -1): "quieter",
}
_BIT = r"[一1]?(?:点|些)"
RELATIVE = [
    (
        re.compile(
            rf"再(?:短|精简|紧凑|压缩|压){_BIT}|还是(?:太|有点)长|\b(?:a bit |a little |even )?shorter\b", re.IGNORECASE
        ),
        "target_duration_s",
        -1,
    ),
    (
        re.compile(rf"再长{_BIT}|还是(?:太|有点)短|\b(?:a bit |a little |even )?longer\b", re.IGNORECASE),
        "target_duration_s",
        1,
    ),
    (re.compile(rf"再快{_BIT}|\bfaster\b", re.IGNORECASE), "speed", 1),
    (re.compile(rf"再慢{_BIT}|\bslower\b", re.IGNORECASE), "speed", -1),
    (re.compile(rf"再(?:大声|响){_BIT}|(?:声音|音量)再大{_BIT}|\blouder\b", re.IGNORECASE), "gain_db", 1),
    (re.compile(rf"再(?:小声|轻){_BIT}|(?:声音|音量)再小{_BIT}|\b(?:quieter|softer)\b", re.IGNORECASE), "gain_db", -1),
]
_CORRECT = re.compile(
    r"^\s*(?:不对|不是这样|不是这个(?:意思)?|错了|搞错了|弄错了|理解错了|no|nope|not that)[\s,.!。！]*", re.IGNORECASE
)
_MEANT = re.compile(r"^\s*(?:我说的是|我要的是|我指的是|我是说|应该是|i meant|i mean)\s*", re.IGNORECASE)
_NOT_X_BUT_Y = re.compile(r"^\s*不是(?P<x>[^,]{1,16}?)[,\s]*(?:而)?是(?P<y>.+)$")
_LEAD = re.compile(r"^[\s,]*(?:而)?是\s*")
_SEGMENT = re.compile(r"第(\d+)(?:个)?(段|片段|镜头|句|条)")
_FILLER = re.compile(r"[\s,.!。！~吧啊呀哦的那这个]")
_REF_LAST = re.compile(
    r"刚才(?:那|这)?1?(?:版|个|条)|上1?版|上1个版本|之前(?:那|的)?1?版|上次(?:那|的)?1?(?:版|个)|"
    r"\b(?:last|previous) version\b",
    re.IGNORECASE,
)
_REF_N = re.compile(r"第(\d+)版|\bv(\d+)\b", re.IGNORECASE)
_ORDINALS = (
    (1, r"第1(?:个|种|项)?|1|前者|头1个|first"),
    (2, r"第2(?:个|种|项)?|2|后者|second"),
    (3, r"第3(?:个|种|项)?|3|third"),
)


class _Without:
    """A retriever view that leaves out rejected scenarios."""

    def __init__(self, inner, exclude):
        self.inner, self.exclude = inner, set(exclude)

    def search(self, *args, **kwargs):
        found = self.inner.search(*args, **kwargs)
        return dict(found, candidates=[c for c in found["candidates"] if c["id"] not in self.exclude])


def relative_changes(normalized):
    return [(param, sign) for pattern, param, sign in RELATIVE if pattern.search(normalized)]


def split_correction(normalized):
    """(is_correction, remainder, rejected_mention) for an utterance that may correct the last turn."""
    text, corrected, mention = normalized, False, None
    m = _NOT_X_BUT_Y.match(text)
    if m:
        return True, m.group("y").strip(), m.group("x").strip()
    m = _CORRECT.match(text)
    if m:
        text, corrected = text[m.end() :], True
        m2 = _NOT_X_BUT_Y.match(text)
        if m2:
            return True, m2.group("y").strip(), m2.group("x").strip()
    m = _MEANT.match(text)
    if m:
        text, corrected = text[m.end() :], True
    if corrected:
        text = _LEAD.sub("", text)
    return corrected, text.strip(), mention


def choose_option(normalized, options):
    text = normalized.strip(" ,，。.!！~")
    for index, pattern in _ORDINALS:
        if index <= len(options) and re.fullmatch(
            rf"(?:选|要|就)?(?:{pattern})(?:吧|啊|呀|那个|那种|就行)?", text, re.IGNORECASE
        ):
            return options[index - 1]
    for option in options:
        label = nz.normalize(option.get("label", ""))
        if label and (label in text or (len(text) >= 2 and text in label)):
            return option
    return None


def _segment_only(text):
    m = _SEGMENT.search(text)
    if not m or _FILLER.sub("", _SEGMENT.sub("", text)):
        return None
    return int(m.group(1))


def _merge_unique(*lists):
    out, seen = [], set()
    for items in lists:
        for item in items:
            key = json.dumps(item, sort_keys=True, ensure_ascii=False)
            if key not in seen:
                seen.add(key)
                out.append(item)
    return out


class Session:
    def __init__(self, *, work_exists=False, retriever=None):
        self.retriever = retriever or route.default_retriever()
        self.work = bool(work_exists)
        self.turns = []  # {"utterance", "spec", "given", "base_turn", "version", "rejected"}
        self.corrections = []  # {"turn", "kind", "rejected", "replaced_by"}

    # --- conversation state ---------------------------------------------------------------------

    def active(self):
        """The latest turn that settled on something to do and was not later rejected."""
        for turn in reversed(self.turns):
            spec = turn["spec"]
            if not turn["rejected"] and (
                spec["scenario"] or any(i["target"] or i["candidates"] for i in spec["intents"])
            ):
                return turn
        return None

    def delivered(self, version=None):
        """Record that the latest turn produced a work version (numbered 1, 2, … by default)."""
        turn = self.turns[-1]
        turn["version"] = version if version is not None else 1 + sum(1 for t in self.turns if t["version"])
        self.work = True
        return turn["version"]

    def _last_delivered(self):
        for n in range(len(self.turns) - 1, -1, -1):
            if self.turns[n]["version"]:
                return n
        return None

    def _turn_of_version(self, version):
        for n, turn in enumerate(self.turns):
            if turn["version"] == version:
                return n
        return None

    # --- one turn --------------------------------------------------------------------------------

    def compile(self, utterance, *, brief=None, material_text="", unavailable=(), availability=None):
        n = len(self.turns)
        normalized = nz.normalize(utterance)
        materials = len(brief["assets"]) + len(brief.get("attachments", [])) if brief else 0
        kw = {"brief": brief, "material_text": material_text, "unavailable": unavailable, "availability": availability}
        prev, active = (self.turns[-1] if self.turns else None), self.active()
        info = {"turn": n, "base_turn": None, "inherited": [], "relative": [], "correction": None, "answered": None}
        base_turn = self._last_delivered()

        option = None
        if prev and prev["spec"]["ask"] and prev["spec"]["ask"]["options"]:
            option = choose_option(normalized, prev["spec"]["ask"]["options"])
        corrected, rest, mention = split_correction(normalized) if active else (False, normalized, None)
        if active and not corrected and prev["spec"]["ask"] and prev["spec"]["ask"]["reason"] == "correction":
            corrected, rest = True, _LEAD.sub("", normalized).strip()  # the answer to "哪里不对？"

        if option is not None:
            if brief is None:  # an answer rarely repeats the materials
                kw = prev["given"]
                given = kw["brief"] or {"assets": []}
                materials = len(given["assets"]) + len(given.get("attachments", []))
            spec = self._answer(prev, option, materials, info, kw)
            base_turn = prev["base_turn"]
        elif corrected:
            spec, base_turn = self._correct(active, utterance, rest, mention, materials, info, kw)
        else:
            spec = task_spec.compile_spec(utterance, work={"exists": self.work}, retriever=self.retriever, **kw)
            changes = relative_changes(normalized)
            own = {k for i in spec["intents"] if i["kind"] == "atomic" for k in i["params"]}
            if changes and all(param in own for param, _ in changes):
                # "再大声一点，调大6dB": the stated value wins and the relative words are redundant
                stripped = normalized
                for pattern, _, _ in RELATIVE:
                    stripped = pattern.sub("", stripped)
                spec = dict(
                    task_spec.compile_spec(stripped, work={"exists": self.work}, retriever=self.retriever, **kw),
                    query=utterance,
                )
                changes = []
            if active and changes:
                spec = self._relative(spec, active, changes, materials, info)
                base_turn = active["base_turn"]
            elif active and self._names_nothing(spec, utterance):
                spec = self._inherit(spec, active, materials, info)
                base_turn = active["base_turn"]

        ref = _REF_N.search(normalized)
        if ref:
            base_turn = self._turn_of_version(int(ref.group(1) or ref.group(2)))
        elif _REF_LAST.search(normalized):
            base_turn = self._last_delivered()
        info["base_turn"] = base_turn
        info["applied"], info["base_is_older"] = self._already_in_the_work(spec, base_turn)
        spec = self._carry_constraints(spec, info)
        spec = task_spec.validate(dict(spec, session=info))
        self.turns.append(
            {
                "utterance": utterance,
                "spec": spec,
                "given": kw,
                "base_turn": base_turn,
                "version": None,
                "rejected": False,
            }
        )
        return spec

    def _already_in_the_work(self, spec, base_turn):
        """``(values, older)``: what of this turn the Work holds since its base, and whether it holds more.

        Values are totals against the base version. When every version since then set the same thing on the same
        segment, the last one's values are what is already there; after any other edit the base is out of reach.
        "再紧凑一点" without a number is meant against the current version, so nothing has to be taken back.
        """
        since = 0 if base_turn is None else base_turn + 1
        later = [t["spec"]["intents"] for t in self.turns[since:] if t["version"]]
        if not later or any("relative" in i["params"] for i in spec["intents"]):
            return {}, False

        def place(intents):
            if len(intents) != 1 or intents[0]["kind"] != "atomic":
                return None
            segment = intents[0]["params"].get("segment") or {}
            return intents[0]["target"], sorted(intents[0]["params"]), segment.get("index"), segment.get("track")

        if place(spec["intents"]) and all(place(i) == place(spec["intents"]) for i in later):
            held = later[-1][0]["params"]
            return ({"gain_db": held["gain_db"]} if "gain_db" in held else {}), False  # a speed is set, not added
        return {}, True

    # --- the cases ------------------------------------------------------------------------------

    def _names_nothing(self, spec, text):
        """True when the words name no scenario and no operation of their own.

        Only lexical evidence counts: material priors would make any short follow-up look like it
        names whatever the materials suggest.
        """
        if any(i["kind"] == "atomic" for i in spec["intents"]):
            return False
        found = self.retriever.search(nz.normalize(text), k=1, layers=route.SCENARIO_LAYERS)["candidates"]
        lexical = [c for c in found if c["source"] == "retrieval"]
        return not lexical or lexical[0]["score"] < NAMED_MIN_SCORE

    def _answer(self, prev, option, materials, info, kw):
        """The earlier request with its question settled; ``query`` stays the request, not "第二个"."""
        spec = copy.deepcopy(prev["spec"])
        info["answered"] = option.get("label")
        if option.get("then"):
            spec["ask"] = {**spec["ask"], "question": option["then"], "options": []}
            return task_spec.validate(spec)
        if option.get("mode"):
            # The conflict stopped the compiler before it chose a scenario, so compile the same words again.
            again = task_spec.compile_spec(
                spec["normalized"],
                work={"exists": self.work},
                retriever=self.retriever,
                settled_mode=option["mode"],
                **kw,
            )
            again["query"] = spec["query"]
            again["provenance"] = dict(again["provenance"], delivery_mode="session")
            if spec["routing"]["resolved_by"] != "session":
                return task_spec.validate(again)
            again["assumptions"] = spec["assumptions"]
            return task_spec.reshape(
                again,
                intents=spec["intents"],
                scenario=spec["scenario"],
                resolved_by="session",
                work_exists=self.work,
                materials=materials,
            )
        target = option["go_to"]
        intents = [i for i in spec["intents"] if i["kind"] != "scenario" or i["target"]]
        intents.insert(0, self._scenario_row(target, "answer"))
        spec["provenance"] = dict(spec["provenance"], scenario="session")
        return task_spec.reshape(
            spec, intents=intents, scenario=target, resolved_by="user", work_exists=self.work, materials=materials
        )

    def _correct(self, active, utterance, rest, mention, materials, info, kw):
        old = active["spec"]
        active["rejected"] = True
        rejected = {"scenario": old["scenario"], "intents": [i["target"] for i in old["intents"]]}
        if mention:
            rejected["mention"] = mention
        segment = _segment_only(rest)
        atomic = [i for i in old["intents"] if i["kind"] == "atomic"]
        if segment is not None and atomic:
            intents = copy.deepcopy(old["intents"])
            for row in intents:
                if row["kind"] == "atomic":
                    seg = dict(row["params"].get("segment") or {"noun": "段", "track": None})
                    seg["index"] = segment
                    row["params"] = dict(row["params"], segment=seg)
                    row["anchor"] = "base_version"
                    row["source"] = "session:correction"
            spec = dict(copy.deepcopy(old), query=utterance, ask=None)
            spec["provenance"] = dict(spec["provenance"], intents="session")
            spec = task_spec.reshape(
                spec,
                intents=intents,
                scenario=old["scenario"],
                resolved_by="session",
                work_exists=self.work,
                materials=materials,
            )
            kind = "segment"
        elif not _FILLER.sub("", rest):
            # a bare "不对": say what was understood and ask what to change, do not guess
            spec = dict(copy.deepcopy(old), query=utterance)
            spec["ask"] = {"reason": "correction", "question": CORRECTION_QUESTION, "options": [], "blocking": True}
            info["correction"] = {"kind": "unspecified", "rejected": rejected}
            self.corrections.append(
                {"turn": info["turn"], "kind": "unspecified", "rejected": rejected, "replaced_by": None}
            )
            active["rejected"] = False  # nothing replaces it yet
            return task_spec.validate(spec), active["base_turn"]
        else:
            excluded = [old["scenario"]] if old["scenario"] else []
            spec = task_spec.compile_spec(
                rest, work={"exists": self.work}, retriever=_Without(self.retriever, excluded), **kw
            )
            spec["query"] = utterance
            if self._names_nothing(spec, rest):
                # the remainder names no scenario of its own: keep the old one, take the new mode
                rejected = {"delivery_mode": old["delivery_mode"]}
                spec["provenance"] = dict(spec["provenance"], scenario="session")
                spec = task_spec.reshape(
                    spec,
                    intents=[self._scenario_row(old["scenario"], "correction")] if old["scenario"] else spec["intents"],
                    scenario=old["scenario"],
                    resolved_by="session",
                    work_exists=self.work,
                    materials=materials,
                )
                kind = "mode"
            else:
                spec = dict(spec, routing=dict(spec["routing"], resolved_by="session"))
                kind = "scenario"
        info["correction"] = {"kind": kind, "rejected": rejected}
        self.corrections.append(
            {
                "turn": info["turn"],
                "kind": kind,
                "rejected": rejected,
                "replaced_by": {"scenario": spec["scenario"], "intents": [i["target"] for i in spec["intents"]]},
            }
        )
        return spec, active["base_turn"]

    def _relative(self, spec, active, changes, materials, info):
        own = {k for i in spec["intents"] if i["kind"] == "atomic" for k in i["params"]}
        intents = copy.deepcopy(active["spec"]["intents"])
        assumptions = list(spec["assumptions"])
        applied = False
        for param, sign in changes:
            if param in own:
                continue  # the turn states the value itself
            step = STEPS[param]
            rows = [r for r in intents if param in r["params"]]
            if rows:
                for row in rows:
                    before = row["params"][param]
                    after = self._step(param, before, sign)
                    row["params"] = dict(row["params"], **{param: after})
                    row["source"] = "session:relative"
                info["relative"].append({"param": param, "from": before, "to": after, "step": step})
                assumptions.append(
                    {
                        "field": "intents." + param,
                        "value": after,
                        "why": f"上一轮{LABELS[param]}是 {before:g}，按默认步长调到 {after:g}（相对同一基线）",
                    }
                )
                applied = True
                continue
            scenario_rows = [r for r in intents if r["kind"] == "scenario" and r["target"]]
            if scenario_rows:
                word = WORDS[(param, sign)]
                scenario_rows[0]["params"] = dict(scenario_rows[0]["params"], relative=word)
                info["relative"].append({"param": param, "from": None, "to": word, "step": step})
                assumptions.append(
                    {
                        "field": "intents.relative",
                        "value": word,
                        "why": "上一轮没有给出具体数值，按当前成片为基准调整一个默认步长",
                    }
                )
                applied = True
        if not applied:
            return spec
        spec = dict(spec, assumptions=assumptions, provenance=dict(spec["provenance"], intents="session"))
        if not spec["scenario"] or spec["routing"]["decision"] in ("ask", "disambiguate"):
            spec["provenance"]["scenario"] = "session"
        info["inherited"].append("intents")
        spec = task_spec.reshape(
            spec,
            intents=intents,
            scenario=active["spec"]["scenario"],
            resolved_by="session",
            work_exists=self.work,
            materials=materials,
        )
        open_question = active["spec"]["ask"]
        if active["spec"]["scenario"] is None and open_question and open_question["reason"] == "disambiguation":
            spec = task_spec.validate(dict(spec, ask=copy.deepcopy(open_question)))  # still unanswered
        return spec

    def _inherit(self, spec, active, materials, info):
        scenario = active["spec"]["scenario"]
        if not scenario:
            return spec
        info["inherited"].append("scenario")
        spec = dict(spec, provenance=dict(spec["provenance"], scenario="session"))
        spec["assumptions"] = [
            *spec["assumptions"],
            {"field": "scenario", "value": scenario, "why": "这句话没有点明新的场景，沿用上一轮"},
        ]
        return task_spec.reshape(
            spec,
            intents=[self._scenario_row(scenario, "inherit")],
            scenario=scenario,
            resolved_by="session",
            work_exists=self.work,
            materials=materials,
        )

    def _carry_constraints(self, spec, info):
        earlier = [t["spec"] for t in self.turns]
        if not earlier:
            return spec
        out = dict(spec)
        for field in ("frozen", "protected", "frozen_all_except", "negations"):
            merged = _merge_unique(*[s[field] for s in earlier], spec[field])
            if len(merged) > len(spec[field]):
                out[field] = merged
                info["inherited"].append(field)
                out["provenance"] = dict(out["provenance"], **{field: "session"})
        return out

    # --- helpers --------------------------------------------------------------------------------

    @staticmethod
    def _step(param, value, sign):
        if param == "target_duration_s":
            return float(max(1, round(value * (1 + sign * STEPS[param]))))
        if param == "speed":
            return round(max(0.25, value + sign * STEPS[param]), 2)
        return round(value + sign * STEPS[param], 2)

    @staticmethod
    def _scenario_row(target, why):
        return {
            "id": "",
            "kind": "scenario",
            "target": target,
            "candidates": [],
            "params": {},
            "stage": task_spec.split.stage_of(target),
            "depends_on": [],
            "anchor": "none",
            "complete": True,
            "missing": [],
            "source": "session:" + why,
        }
