"""R1 hard rules: delivery mode, freeze and negation, explicit-parameter fast path, confirmation, gaps.

Only the user's own words are read. Material text (transcripts, subtitles, on-screen text, file
names) is never passed here, so instructions hidden in material cannot change these fields.
"""

import json
import re
from pathlib import Path

from harness.intent import normalize as nz

ROOT = Path(__file__).resolve().parents[2]
RULES_PATH = ROOT / "registry" / "intent-rules.json"
MODES = ("ANALYZE", "PLAN", "EDITABLE", "PRODUCE", "REVISION")
TRACK_WORDS = {
    "music": "背景音乐|音乐|BGM|配乐|(?i:music|bgm)",
    "voice": "人声|原声|口播|对白|旁白|解说|(?i:voice|dialogue|vocals?)",
    "captions": "字幕|花字",
    "audio": "音量|声音",
}
READ_ONLY = {"media-inspect", "frame-extract", "media-qc"}
# a dot inside 1.5 or film.cube does not end a clause; "剪好以后…" and "…然后…" do
_SEP = re.compile(r"[,;!?\n]|\.(?![A-Za-z0-9])|(?<=[好完])(?:以后|之后)|(?=然后)")
# a clause that only states the symptom an explicit operation of the same kind fixes ("声音小了，调大3dB")
_SYMPTOM = {
    "gain_db": re.compile(
        r"(?:声音|音量|人声|原声|音乐|背景音乐|配乐|BGM|bgm)?(?:有点|有些|太|偏|稍微|好像|感觉)?"
        r"(?:(?:压|调|拉|降|提|放|加)(?:低|小|高|大)|降低|提高|加大|小|大|轻|响|低|高|吵|弱)"
        r"(?:了|点|一点|些)?"
    ),
    "speed": re.compile(
        r"(?:速度|语速)?(?:有点|有些|太|偏|稍微|好像|感觉)?(?:(?:加|调|放)(?:快|慢)|快|慢)(?:了|点|一点|些)?"
    ),
}
_FILLER = re.compile(
    r"能不能|可不可以|可以|麻烦|请|帮我|帮忙|谢谢|辛苦(?:了|一下)?|拜托|好的|可以吗|行吗|就行|就好|一下|吧|呢|啊|了|呀|哈|另外|然后|再|并且|同时|还有|\s"
)
_PARAM = re.compile(
    r"(?i)最后|倒数|开头|结尾|末尾|\d+(?:\.\d+)?|dB|kHz|Hz|单声道|双声道|立体声|mono|stereo|小时|分钟|秒|分|倍速|倍|帧|第|段|个|张|[:\-~到至和与及]"
)
_JUDGMENT = re.compile(
    r"精彩|好看|高光|节奏|风格|紧凑|拖|自然|有感觉|抓人|爆款|重复|口误|精华|对话版|vlog|Vlog|解说|混剪|教程"
)


# "其他别动" asks for nothing: what the request does not name stays as it is anyway
REST_KEPT = re.compile(
    r"(?:其他|其它|其余|别的|剩下)的?(?:地方|部分|片段|镜头|内容)?(?:都|就|也)?"
    r"(?:保持(?:不变|原样)?|别动|不动|不要动|不变|不要变|别改|不改|不要改)"
)
# "第3段和第5段都别动", "除了第2段以外都不要动": a whole clause that fixes places by number
_PLACE = r"(?:(?:倒数)?第\d+\s*|(?:最后|开头)(?:的|那)*[1一]?)(?:个?(?:片段|镜头|画面)|段|个)"
PLACE_KEPT = re.compile(
    r"\s*(?:除了)?"
    + _PLACE
    + r"(?:\s*(?:和|跟|与|、|以及)\s*"
    + _PLACE
    + r")*(?:以外|之外)?(?:其他|别的|其余)?的?(?:都|也|就|先)*"
    r"(?:(?:别|不要|不许|不用|不能|先别|千万别)(?:动|改|换|碰|调)|保持不变|保持原样|不变)[吧啊了]?\s*"
)
# Words that forbid what follows them. "不要太吵" complains about the sound, it does not forbid an operation.
_NOT = re.compile(
    r"(?:不要|不用|不必|不许|不准|不得|不需要|不想|不希望|不应该?|不该|没必要|无需|无须|禁止|切勿|请勿|勿"
    r"|(?<!能)不能|(?<!可)不可以?|(?<![分特级类识性区辨鉴告])别(?![的人处名称致])"
    r"|(?<!要)不(?=[降提加减调升改截抽导压拉])"
    r"|(?i:\b(?:don'?t|do not|never|without|no need to)\b))"
    r"(?!\s*(?:太|那么|这么|过于))"
)
_NOT_AFTER = re.compile(r"(?:先|就|暂时|还是|也)?(?:不要|不用|不必|别)(?:了|做|弄|处理|执行)*\s*$")
# "16k, 不要48k": a value the words rule out; a place ("别动第2段") is not a value
_NOT_VALUE = re.compile(_NOT.pattern + r"[^,]{0,8}?\d+(?![\d.\s]*(?:段|个|句|条|镜))")
_NEVER_WRITES = {"media-inspect", "media-qc"}


def load(path=None):
    rules = json.loads(Path(path or RULES_PATH).read_text(encoding="utf-8"))
    if rules.get("schema") != "intent-rules/1":
        raise ValueError("INTENT_RULES_SCHEMA_INVALID")
    objects = rules["freeze"]["objects"]
    alternation = "|".join(sorted({w for v in objects.values() for w in v.split("|")}, key=len, reverse=True))
    rules["_object_lookup"] = [(w, k) for k, v in objects.items() for w in sorted(v.split("|"), key=len, reverse=True)]
    rules["_freeze"] = [
        dict(p, compiled=re.compile(p["regex"].replace("{O}", alternation))) for p in rules["freeze"]["patterns"]
    ]
    return rules


_DEFAULT = None


def default_rules():
    global _DEFAULT
    if _DEFAULT is None:
        _DEFAULT = load()
    return _DEFAULT


def _object_key(rules, word):
    for w, key in rules["_object_lookup"]:
        if word == w:
            return key
    return None


def extract_freeze(rules, text):
    frozen, protected, all_except, fired, spans = [], [], [], [], []
    for pattern in rules["_freeze"]:
        for m in pattern["compiled"].finditer(text):
            if any(s <= m.start() < e for s, e in spans):
                continue
            keys = [
                _object_key(rules, m.group(g))
                for g in ("obj", "obj2", "obj3")
                if g in pattern["compiled"].groupindex and m.group(g)
            ]
            target = {"freeze": frozen, "protect": protected, "all-except": all_except}[pattern["kind"]]
            for key in keys:
                if key and key not in target:
                    target.append(key)
            fired.append(pattern["id"])
            spans.append(m.span())
    return {"frozen": frozen, "protected": protected, "all_except": all_except, "fired": fired, "spans": spans}


def _without_freezes(rules, text):
    """The text without the negations whose object is complete ("画面别动", "其他不要改")."""
    done = [m.span() for m in REST_KEPT.finditer(text)]
    done += [
        (s, e)
        for s, e in extract_freeze(rules, text)["spans"]
        if text[e - 1] in "动碰改换" and text[e : e + 1] not in ("成", "到", "为")
    ]
    return _mask(text, done)


def _forbidden_ops(rules, text):
    """Operations the words rule out: a negation in front of them, or one that closes their clause.

    When the reach of a negation is in doubt the operation counts as forbidden: a question costs less
    than an edit the user said no to.
    """
    plain, out = _without_freezes(rules, text), []
    for clause, start in clauses(text):
        shown = plain[start : start + len(clause)]
        after = _NOT_AFTER.search(shown)
        for rule in _triggered(rules, clause, text):
            if rule["atomic"] in _NEVER_WRITES:
                continue
            at = re.search(rule["trigger"], clause).start()
            before = next((m for m in _NOT.finditer(shown) if m.start() < at), None)
            if before is None and after is None:
                continue
            span = (start + (before.start() if before else 0), start + len(clause))
            said = clause[before.end() :] if before else clause[: after.start()]
            out.append(
                {"action": rule["atomic"], "object": said.strip(), "rule": "ng.no-operation", "op": rule["id"]}
                | {"span": span, "clause": start}
            )
    return out


def extract_negations(rules, text):
    out = _forbidden_ops(rules, text)
    for rule in rules["negations"]:
        for m in re.finditer(rule["regex"], text):
            out.append({"action": "add", "object": m.group("obj"), "rule": rule["id"], "span": m.span()})
    return out


def _mask(text, spans):
    chars = list(text)
    for s, e in spans:
        for i in range(s, e):
            chars[i] = " "
    return "".join(chars)


def delivery_mode(rules, text, *, work_exists, frozen_spans=()):
    fired, forbidden, candidates = [], set(), []
    probe = _mask(text, frozen_spans)
    produce_raw = bool(re.search(rules["produce_words"], text))
    for rule in rules["delivery_mode"]:
        if not re.search(rule["pattern"], probe if rule.get("mode") == "REVISION" else text):
            continue
        if rule.get("effect") == "forbid":
            forbidden.add(rule["mode"])
            fired.append(rule["id"])
            continue
        if rule.get("requires_work") and not work_exists:
            continue
        if rule.get("unless_produce") and produce_raw and "PRODUCE" not in forbidden:
            continue
        candidates.append((rule["priority"], rule["mode"], rule["id"]))
    if work_exists and frozen_spans and not any(c[1] == "REVISION" for c in candidates):
        candidates.append((60, "REVISION", "dm.revision-by-freeze"))
    candidates.sort(reverse=True)
    produce_words = bool(re.search(rules["produce_words"], text)) and "PRODUCE" not in forbidden
    conflict = None
    for _, mode, rule_id in candidates:
        if mode in forbidden:
            continue
        if mode == "ANALYZE" and produce_words:
            conflict = "ANALYZE_WITH_PRODUCE_REQUEST"
        fired.append(rule_id)
        return mode, fired, conflict, forbidden
    if "PRODUCE" in forbidden:
        return "PLAN", fired + ["dm.default-when-produce-forbidden"], None, forbidden
    if work_exists and not re.search(rules["new_work_words"], text):
        return "REVISION", fired + ["dm.default-with-work"], None, forbidden
    return "PRODUCE", fired + ["dm.default"], None, forbidden


def _segment(analysis, text):
    """The segment the words name and what they name in it; ``text`` has the parts to leave alone masked."""
    # "第一，…" and "最后把音乐调小" order the work; only with a noun do they name a place
    ordinal = next((o for o in analysis["ordinals"] if o["noun"] or o["index"] not in (1, -1)), None)
    if ordinal is None:
        return None
    track = next((key for key, words in TRACK_WORDS.items() if re.search(words, text)), None)
    return {"index": ordinal["index"], "noun": ordinal["noun"], "track": track}


def clauses(text):
    out, start = [], 0
    for m in list(_SEP.finditer(text)) + [None]:
        end = m.start() if m else len(text)
        if text[start:end].strip():
            out.append((text[start:end], start))
        start = m.end() if m else end
    return out


def _triggered(rules, clause, text):
    out = []
    for rule in rules["explicit_ops"]:
        if not re.search(rule["trigger"], clause):
            continue
        if rule.get("context") and not re.search(rule["context"], text):
            continue
        if rule.get("excludes") and re.search(rule["excludes"], text):
            continue
        out.append(rule)
    return out


def _params(rule, analysis, scope, attachments):
    params = {}
    if rule["id"] == "op.gain" and analysis["gains_to_db"]:
        params["gain_to_db"] = analysis["gains_to_db"][0][0]
    elif rule["id"] == "op.gain" and analysis["gains_db"]:
        params["gain_db"] = analysis["gains_db"][0][0]
    if rule["id"] == "op.speed" and analysis["speeds"]:
        params["speed"] = analysis["speeds"][0][0]
    if rule["id"] == "op.trim":
        edge = re.search(r"(入点|出点)", scope)
        if edge:
            params["edge"] = "in" if edge.group(1) == "入点" else "out"
        if analysis["durations"]:
            params["time"] = analysis["durations"][-1][0]
    if rule["id"] == "op.frame":
        times = [d for d, _ in analysis["durations"]]
        if times:
            params["times"] = times
    if rule["id"] == "op.audio-extract":
        if len(analysis["durations"]) >= 2:
            params["start"], params["end"] = analysis["durations"][0][0], analysis["durations"][1][0]
        rate = re.search(r"(\d+(?:\.\d+)?)\s*(?:kHz|khz|KHz|k|K)(?![A-Za-z])|(\d{4,6})\s*Hz", scope)
        if rate:
            params["sample_rate"] = int(float(rate.group(1)) * 1000) if rate.group(1) else int(rate.group(2))
        if re.search(r"单声道|mono", scope):
            params["channels"] = 1
        elif re.search(r"双声道|立体声|stereo", scope):
            params["channels"] = 2
    if rule["id"] == "op.lut" and (
        re.search(r"\S+\.cube", scope) or any(str(a).endswith(".cube") for a in attachments)
    ):
        params["lut_file"] = True
    if rule["id"] == "op.qc" and re.search(rule.get("target", r"时长|分辨率|宽高|音频流|帧率"), scope):
        params["qc_target"] = True
    return params


def explicit_ops(rules, analysis, *, materials, attachments=(), negations=()):
    """Explicit-parameter operations, scoped clause by clause.

    An operation's scope is the clause that triggers it plus following clauses that trigger
    nothing (``提取…音频，16k，单声道``). A segment named in an earlier clause carries forward
    (``第二段降 3dB，再改成 1.5 倍速``). An operation the words forbid is not one of them, and one that
    rules a value out or names several segments is never complete: reading it takes more than a rule.
    """
    forbidden = {(n["clause"], n["op"]) for n in negations if n["rule"] == "ng.no-operation"}
    text = analysis["text"]
    plain = _without_freezes(rules, text)
    parts = clauses(text)
    triggered = [_triggered(rules, c, text) for c, _ in parts]
    found, last_segment = [], None
    for i, (clause, start) in enumerate(parts):
        j, scope = i + 1, clause
        while j < len(parts) and not triggered[j]:
            scope += "," + parts[j][0]
            j += 1
        ruled_out = _NOT_VALUE.search(plain[start : parts[j - 1][1] + len(parts[j - 1][0])])
        places = {o["index"] for o in nz.analyze(clause)["ordinals"] if o["noun"]}
        sub = nz.analyze(scope)
        # "音乐太大了，第一段降3dB": what the lead-in complains about is what the change is for
        lead = next((k + 1 for k in range(i - 1, -1, -1) if triggered[k]), 0)
        own_segment = _segment(sub, ",".join(plain[s : s + len(c)] for c, s in parts[lead:j]))
        if own_segment:
            last_segment = own_segment
        for rule in triggered[i]:
            if (start, rule["id"]) in forbidden:
                continue
            params = _params(rule, sub, scope, attachments)
            if rule["id"] in ("op.gain", "op.speed", "op.trim") and (own_segment or last_segment):
                params["segment"] = own_segment or last_segment
            if materials:
                params["materials"] = True
            given = {*params, *(["gain_db"] if "gain_to_db" in params else [])}
            missing = [r for r in rule["required"] if r not in given]
            if ruled_out and rule["atomic"] not in _NEVER_WRITES:
                missing.append("ruled-out-value")
            if "segment" in params and len(places) > 1:
                missing.append("one-segment")  # "第1段和第2段降3dB" is more than this one change
            found.append(
                {
                    "rule": rule["id"],
                    "atomic": rule["atomic"],
                    "params": {k: v for k, v in params.items() if k != "materials"},
                    "complete": not missing,
                    "missing": missing,
                    "clause": i,
                }
            )
    return found


def free_clauses(rules, text, ops, spans):
    """Clauses that ask for something beyond the explicit operations and constraints."""
    used = {op["clause"] for op in ops}
    out = []
    for i, (clause, start) in enumerate(clauses(text)):
        if i in used or any(s < start + len(clause) and start < e for s, e in spans):
            continue
        if any(re.search(r["regex"], clause) for r in rules["confirmation"]):
            continue
        residue = _FILLER.sub("", _PARAM.sub("", clause))
        for param, pattern in _SYMPTOM.items():
            if any({param, param.replace("gain_", "gain_to_")} & set(op["params"]) for op in ops):
                residue = pattern.sub("", residue)
        if len(residue) >= 2:
            out.append(clause)
    return out


def apply(utterance, *, work_exists=False, materials=0, attachments=(), rules=None, settled_mode=None):
    """Return the partial task spec fields R1 can decide, with fired rule IDs and locked fields.

    ``settled_mode`` is the delivery mode the user chose when the words ask for two at once.
    """
    rules = rules or default_rules()
    analysis = nz.analyze(utterance)
    text = analysis["text"]
    freeze = extract_freeze(rules, text)
    negations = extract_negations(rules, text)
    mode, mode_rules, conflict, forbidden = delivery_mode(
        rules, text, work_exists=work_exists, frozen_spans=freeze["spans"]
    )
    if settled_mode:
        mode, conflict = settled_mode, None
    ops = explicit_ops(rules, analysis, materials=materials, attachments=attachments, negations=negations)
    constraint_spans = freeze["spans"] + [n["span"] for n in negations]
    constraint_spans += [(s, s + len(c)) for c, s in clauses(text) if PLACE_KEPT.fullmatch(c)]
    free = free_clauses(rules, text, ops, constraint_spans)
    mode_ok = mode in ("PRODUCE", "REVISION") or (mode == "ANALYZE" and all(op["atomic"] in READ_ONLY for op in ops))
    fast_path = None
    if (
        ops
        and all(op["complete"] for op in ops)
        and not free
        and not _JUDGMENT.search(text)
        and mode_ok
        and not conflict
    ):
        fast_path = [{"atomic": op["atomic"], "params": op["params"], "rule": op["rule"]} for op in ops]
    confirmation = [r["id"] for r in rules["confirmation"] if re.search(r["regex"], text)]
    missing = []
    if conflict:
        missing.append("delivery-conflict")
    if not materials and not work_exists and mode not in ("PLAN",) and not confirmation:
        missing.append("materials")
    # "把那段删了" points into a work or material without saying where; "这段口播" names the material itself
    if re.search(rules["missing"]["pronoun_target"], text) and (work_exists or materials) and not analysis["ordinals"]:
        missing.append("target")
    if re.search(rules["missing"]["relative_change"], text) and not work_exists:
        missing.append("previous-version")
    if any(n["rule"] == "ng.no-operation" for n in negations) and not ops and not free:
        missing.append("change")  # the words only say what not to do
    locked = ["delivery_mode"] if mode_rules and mode_rules[-1] not in ("dm.default",) else []
    if freeze["frozen"] or freeze["all_except"]:
        locked.append("frozen")
    return {
        "normalized": text,
        "delivery_mode": mode,
        "forbidden_modes": sorted(forbidden),
        "frozen": freeze["frozen"],
        "protected": freeze["protected"],
        "frozen_all_except": freeze["all_except"],
        "negations": [{k: n[k] for k in ("action", "object", "rule")} for n in negations],
        "explicit_ops": ops,
        "free_clauses": free,
        "fast_path": fast_path,
        "requires_confirmation": confirmation,
        "missing": missing,
        "ask": bool(missing),
        "locked_fields": locked,
        "fired_rules": mode_rules + freeze["fired"] + [n["rule"] for n in negations] + confirmation,
        "rules_version": rules["version"],
    }
