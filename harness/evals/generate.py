"""Deterministic expansion of ``evals/routing/templates.json`` into cases and metamorphic pairs.

Labels come from the template, never from the system under test. The last pattern of every
template with two or more patterns is the holdout split.
"""

import hashlib
import json
import random
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
TEMPLATES = ROOT / "evals" / "routing" / "templates.json"
CASES = ROOT / "evals" / "routing" / "cases.json"
PAIRS = ROOT / "evals" / "routing" / "pairs.json"
SEED = 20261214
_SLOT = re.compile(r"\{(\w+)\}")
_FULLWIDTH = str.maketrans({",": "，", ";": "；", ":": "：", "0": "０", "1": "１", "2": "２", "3": "３", "5": "５"})
_CN = {1: "一", 2: "二", 3: "三", 4: "四", 5: "五", 6: "六"}
_NEGATIONS = [
    ("剪个vlog，加背景音乐", "剪个vlog，不要加背景音乐"),
    ("口播精剪，配上字幕", "口播精剪，不用加字幕"),
    ("做个集锦，加转场", "做个集锦，别加转场"),
    ("旅行短片，配乐用轻快的", "旅行短片，不要配乐"),
    ("剪个带货视频，加花字", "剪个带货视频，不需要花字"),
]
_FREEZE_SYN = {
    "音乐": "背景音乐",
    "BGM": "配乐",
    "字幕": "花字",
    "人声": "原声",
    "调色": "色调",
    "别动": "不要动",
    "保持不变": "都别改",
    "不要碰": "别碰",
}


def _value(expr, slots):
    if not isinstance(expr, str):
        return expr
    if "*" in expr:
        out = 1
        for part in expr.split("*"):
            out *= _value(part, slots)
        return out
    m = re.fullmatch(r"(-?)\{(\w+)\}", expr)
    if not m:
        return expr
    v = slots[m.group(2)][1]
    return -v if m.group(1) else v


def _expect(spec, slots, pattern_index):
    out = {}
    for key, val in spec.items():
        if key.endswith("_by_pattern"):
            out[key[: -len("_by_pattern")]] = val[pattern_index]
            continue
        if key == "ops":
            out[key] = [
                {"atomic": op["atomic"], "params": {k: _value(v, slots) for k, v in op["params"].items()}} for op in val
            ]
        elif isinstance(val, list):
            out[key] = [_value(v, slots) for v in val]
        else:
            out[key] = _value(val, slots)
    if "route" in out:
        out["route_any"] = [out.pop("route")]
    return out


def _fill(text, slots):
    return _SLOT.sub(lambda m: slots[m.group(1)][0], text)


def _valid(slots):
    if "seg" in slots and "seg2" in slots and slots["seg"][1] == slots["seg2"][1]:
        return False
    if "t" in slots and "t2" in slots and slots["t"][1] >= slots["t2"][1]:
        return False
    return True


def expand(doc, seed=SEED):
    pools = doc["pools"]
    cases = []
    for tpl in doc["templates"]:
        rng = random.Random(f"{seed}:{tpl['id']}")
        patterns = tpl["patterns"]
        seen = set()
        for k in range(tpl["count"]):
            index = k % len(patterns)
            for _ in range(40):
                names = set(_SLOT.findall(patterns[index]))
                names |= set(_SLOT.findall(tpl["context"].get("material_text", "")))
                slots = {n: tuple(rng.choice(pools[n])) for n in sorted(names)}
                text = _fill(patterns[index], slots)
                if tpl.get("wrap"):
                    text = rng.choice(pools["pre"])[0] + text + rng.choice(pools["post"])[0]
                if _valid(slots) and text not in seen:
                    break
            else:
                continue
            seen.add(text)
            ctx = {
                "work_exists": bool(tpl["context"].get("work_exists", False)),
                "material": tpl["context"].get("material"),
            }
            if "material_text" in tpl["context"]:
                ctx["material_text"] = _fill(tpl["context"]["material_text"], slots)
            if "unavailable" in tpl["context"]:
                ctx["unavailable"] = list(tpl["context"]["unavailable"])
            cases.append(
                {
                    "schema": "route-case/1",
                    "id": f"{tpl['id']}-{k:03d}",
                    "class": tpl["class"],
                    "lang": tpl["lang"],
                    "split": "holdout" if len(patterns) > 1 and index == len(patterns) - 1 else "dev",
                    "utterance": text,
                    "context": ctx,
                    "expect": _expect(tpl["expect"], slots, index),
                    "construction": {
                        "template": tpl["id"],
                        "pattern": index,
                        "slots": {n: v[0] for n, v in slots.items()},
                    },
                }
            )
    return cases


def _transform(kind, case, rng):
    text = case["utterance"]
    if kind == "polite":
        return rng.choice(["麻烦帮我", "请", "辛苦一下，"]) + text + rng.choice(["，谢谢", "，辛苦了", ""])
    if kind == "numeral":
        out = re.sub(r"(?<![\d.])([1-6])(?=(dB|分贝|个分贝|db|段|倍))", lambda m: _CN[int(m.group(1))], text)
        if out == text:
            out = re.sub("[一二三四五六]", lambda m: str("一二三四五六".index(m.group(0)) + 1), text, count=1)
        return out
    if kind == "unit":
        for a, b in (("个分贝", "dB"), ("分贝", "dB"), ("dB", "分贝"), ("db", "分贝")):
            if a in text:
                return text.replace(a, b, 1)
        return text
    if kind == "fullwidth":
        return text.translate(_FULLWIDTH)
    if kind == "swap":
        parts = re.split(r"[，；]|，再把|，再", text)
        return parts[1] + "，" + parts[0] if len(parts) == 2 else text
    if kind == "freeze_syn":
        for a, b in _FREEZE_SYN.items():
            if a in text:
                text = text.replace(a, b, 1)
                break
        return text
    raise ValueError(kind)


def pairs(doc, cases, seed=SEED):
    out = []
    for spec in doc["metamorphic"]:
        rng = random.Random(f"{seed}:mr:{spec['relation']}")
        if spec["transform"] == "negate":
            for i, (a, b) in enumerate(_NEGATIONS[: spec["count"]]):
                ctx = {"work_exists": False, "material": "generic-video"}
                out.append(
                    {
                        "schema": "metamorphic-pair/1",
                        "id": f"mr.{spec['relation']}-{i:03d}",
                        "relation": spec["relation"],
                        "expect": spec["expect"],
                        "compare": spec["compare"],
                        "a": {"utterance": a, "context": ctx},
                        "b": {"utterance": b, "context": dict(ctx)},
                        "source": "builtin",
                    }
                )
            continue
        pool = [
            c
            for c in cases
            if c["split"] == "dev"
            and c["lang"] == "zh"
            and (
                c["class"] in spec.get("from_classes", [])
                or c["construction"]["template"] in spec.get("from_templates", [])
            )
        ]
        rng.shuffle(pool)
        made = 0
        for case in pool:
            if made >= spec["count"]:
                break
            b = _transform(spec["transform"], case, rng)
            if b == case["utterance"]:
                continue
            ctx = {k: v for k, v in case["context"].items()}
            out.append(
                {
                    "schema": "metamorphic-pair/1",
                    "id": f"mr.{spec['relation']}-{made:03d}",
                    "relation": spec["relation"],
                    "expect": spec["expect"],
                    "compare": spec["compare"],
                    "a": {"utterance": case["utterance"], "context": ctx},
                    "b": {"utterance": b, "context": dict(ctx)},
                    "source": case["id"],
                }
            )
            made += 1
    return out


def render_set(schema, key, rows, templates_bytes, seed=SEED):
    head = {
        "schema": schema,
        "generated": True,
        "generator": "scripts/generate_route_cases.py",
        "seed": seed,
        "templates_sha256": hashlib.sha256(templates_bytes).hexdigest(),
        "count": len(rows),
    }
    lines = [json.dumps(head, ensure_ascii=False)[:-1] + f', "{key}": [']
    lines += [
        " " + json.dumps(r, ensure_ascii=False, sort_keys=True) + ("," if i < len(rows) - 1 else "")
        for i, r in enumerate(rows)
    ]
    lines.append("]}")
    return "\n".join(lines) + "\n"


def build(templates_path=TEMPLATES, seed=SEED):
    raw = Path(templates_path).read_bytes()
    doc = json.loads(raw)
    if doc.get("schema") != "route-templates/1":
        raise ValueError("ROUTE_TEMPLATES_SCHEMA_INVALID")
    cases = expand(doc, seed)
    return (
        render_set("route-case-set/1", "cases", cases, raw, seed),
        render_set("metamorphic-pair-set/1", "pairs", pairs(doc, cases, seed), raw, seed),
    )
