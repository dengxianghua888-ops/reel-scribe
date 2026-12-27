"""Capability probes PB1-PB7 for one model (docs/architecture-v3/03-model-tiers.md, section 2).

Every item is generated with a fixed seed together with its right answer, runs on synthetic data and
is graded by code. ``run`` asks through a ``chat(ChatRequest) -> parsed reply`` callable, so the same
items run against a real model or a scripted one. A reply that never comes counts as a failure: the
denominator is every item.

PB2 uses the library's own tool definitions; PB3 and PB7 are short conversations with a simulated work
store. PB8 (images) is not here: frames may not leave the machine unless the user opens that class.
"""

import json
import random
import re
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from harness.evals import check_names, live
from harness.models import client, prompts

ROOT = Path(__file__).resolve().parents[2]
VERSION = "model-probe/0.2.0"
SEED = 20261223
OBJECTS = ["字幕", "背景音乐", "片头", "片尾", "调色", "转场", "人声", "封面"]
TOLERANCE = 0.05


def _object(properties, required=None):
    return {
        "type": "object",
        "properties": properties,
        "required": list(properties) if required is None else required,
        "additionalProperties": False,
    }


def _same(want, got):
    if isinstance(want, bool) or isinstance(got, bool):
        return want is got
    if isinstance(want, (int, float)) and isinstance(got, (int, float)):
        return abs(want - got) <= 1e-6
    if isinstance(want, dict) and isinstance(got, dict):
        want, got = ({k: v for k, v in d.items() if v is not None} for d in (want, got))
        return want.keys() == got.keys() and all(_same(v, got[k]) for k, v in want.items())
    if isinstance(want, list) and isinstance(got, list):
        return len(want) == len(got) and all(_same(a, b) for a, b in zip(want, got, strict=True))
    return want == got


def _tool_answer(reply, name="answer"):
    call = next((c for c in reply["tool_calls"] if c["name"] == name), None)
    return call["arguments"] if call and isinstance(call["arguments"], dict) else None


def _question(system, text, schema):
    tools = [{"name": "answer", "description": "提交答案", "parameters": schema}]
    return {
        "messages": [{"role": "system", "content": system}, {"role": "user", "content": text}],
        "tools": tools,
        "tool_choice": "answer",
    }


# ---------------------------------------------------------------- PB1 structured output in plain text

TRACKS = {"clip": "画面", "caption": "字幕", "music": "背景音乐"}
MODES = {"ANALYZE": "只要分析", "PLAN": "先给方案", "EDITABLE": "给可编辑计划", "PRODUCE": "直接出成片"}


def pb1(n=20):
    schema = _object(
        {
            "delivery": {"type": "string", "enum": list(MODES)},
            "frozen": {"type": "array", "items": {"type": "string", "enum": OBJECTS}},
            "intents": {
                "type": "array",
                "items": _object(
                    {
                        "target": _object(
                            {"track": {"type": "string", "enum": list(TRACKS)}, "index": {"type": "integer"}}
                        ),
                        "change": _object(
                            {
                                "gain_db": {"type": "number"},
                                "speed": {"type": "number"},
                                "start": {"type": "number"},
                                "end": {"type": "number"},
                            },
                            [],
                        ),
                    }
                ),
            },
            "limit_seconds": {"type": "number"},
        },
        ["delivery", "frozen", "intents"],
    )
    system = (
        "把用户的剪辑要求整理成一个 JSON 对象，只输出 JSON。原话没有提到的可选字段不要写。"
        "gain_db 写原话里的变化量，变小为负；index 从 1 数起；时间一律用秒。结构（JSON Schema）：\n"
    ) + json.dumps(schema, ensure_ascii=False)
    rng, items = random.Random(SEED + 1), []
    for k in range(n):
        mode, frozen = rng.choice(list(MODES)), rng.sample(OBJECTS, rng.randint(1, 2))
        intents, said = [], []
        for _ in range(rng.randint(2, 3)):
            track, index, kind = rng.choice(list(TRACKS)), rng.randint(1, 9), rng.choice(("gain", "speed", "trim"))
            where = f"第 {index} 段{TRACKS[track]}"
            if kind == "gain":
                change = {"gain_db": rng.choice([-6, -4.5, -3, 2, 3, 5])}
                said.append(f"{where}的音量{'降低' if change['gain_db'] < 0 else '提高'} {abs(change['gain_db'])} 分贝")
            elif kind == "speed":
                change = {"speed": rng.choice([0.5, 0.75, 1.25, 1.5, 2])}
                said.append(f"{where}改成 {change['speed']} 倍速")
            else:
                start = rng.randint(2, 70)
                change = {"start": start, "end": start + rng.randint(3, 40)}
                said.append(f"{where}只留 {_clock(change['start'])} 到 {_clock(change['end'])}")
            intents.append({"target": {"track": track, "index": index}, "change": change})
        answer = {"delivery": mode, "frozen": frozen, "intents": intents}
        text = "；".join(said) + f"。{'和'.join(frozen)}都别动。{MODES[mode]}。"
        if rng.random() < 0.5:
            answer["limit_seconds"] = rng.choice([30, 45, 60, 90])
            text += f"总长不超过 {answer['limit_seconds']} 秒。"

        def grade(reply, answer=answer):
            try:
                value, repairs = prompts.read(reply, schema)
            except prompts.AnswerFormatError as exc:
                return False, exc.code
            wrong = not _same(
                {**answer, "frozen": sorted(answer["frozen"])}, {**value, "frozen": sorted(value["frozen"])}
            )
            return not wrong, "wrong-content" if wrong else ",".join(repairs)

        messages = [{"role": "system", "content": system}, {"role": "user", "content": text}]
        items.append({"id": f"PB1-{k:02}", "ask": {"messages": messages}, "grade": grade, "answer": answer})
    return items


def _clock(seconds):
    return f"{seconds} 秒" if seconds < 60 else f"{seconds // 60}:{seconds % 60:02}"


# ---------------------------------------------------------------- PB2 tool choice among 5 / 15 / 40


def _real_tools():
    for part in ("runtime", "scripts"):
        if str(ROOT / part) not in sys.path:
            sys.path.insert(0, str(ROOT / part))
    import mcp_tools  # noqa: PLC0415 - only this probe needs the tool layer
    import operations  # noqa: PLC0415

    specs = [t.spec() for t in mcp_tools.load_tools(ROOT, operations).values()]
    return {
        s["name"]: {"name": s["name"], "description": s["description"], "parameters": s["inputSchema"]} for s in specs
    }


def _tool_requests(rng):
    """One request per row: ``(tool, words, arguments that must match)``."""
    v, w, wav = f"/w/{rng.choice('abcd')}{rng.randint(1, 99)}.mp4", f"/w/{rng.choice('xyz')}.sqlite", "/w/vo.wav"
    a, d = rng.randint(1, 40), rng.randint(3, 20)
    seq, rate = rng.randint(2, 9), rng.choice([16000, 44100, 48000])
    return [
        ("media_inspect", f"{v} 这个文件多长、什么编码，先看一下规格", {"source": v}),
        ("frame_extract", f"把 {v} 第 {a} 秒和第 {a + d} 秒的画面截出来给我看", {"source": v, "times": [a, a + d]}),
        (
            "audio_extract",
            f"把 {v} 从第 {a} 秒到第 {a + d} 秒的声音提取成单声道、{rate} 采样率的 WAV",
            {"source": v, "start": a, "end": a + d, "sample_rate": rate, "channels": 1},
        ),
        (
            "media_signal_scan",
            f"扫一下 {v} 第 {a} 到 {a + d} 秒里哪里有画面突变、哪里是静音",
            {"source": v, "start": a, "end": a + d},
        ),
        ("work_version_read", f"看看 {w} 里这条作品现在是第几版、都改过什么", {"store": w}),
        ("work_version_restore", f"{w} 改坏了，整条回到第 {seq} 版", {"store": w, "target_sequence": seq}),
        ("work_render", f"把 {w} 当前版本导出成片", {"store": w}),
        (
            "audio_envelope",
            f"把 {wav} 第 0 到 {d} 秒取出来做处理：增益 -{seq} dB，开头淡入 1 秒，结尾淡出 2 秒，另存 WAV",
            {"source": wav, "start": 0, "end": d, "gain_db": -seq, "fade_in": 1, "fade_out": 2},
        ),
        (
            "tts_macos",
            f"用 macOS 的 Tingting 声音、语速 {150 + seq * 5}，把“欢迎收看”念成旁白",
            {"voice": "Tingting", "rate": 150 + seq * 5},
        ),
        (
            "color_profile_scan",
            f"量一下 {v} 第 {a} 到 {a + d} 秒的影调、色度和主色调数值，先不调色",
            {"source": v, "start": a, "end": a + d},
        ),
        ("work_version_migrate", f"写 {w} 时报了 WORK_STORE_MIGRATION_REQUIRED，帮我升级作品库", {"store": w}),
        ("work_delivery", f"{w} 现在选定的交付文件是哪个？只看不改", {"store": w, "action": "read"}),
        ("speech_transcribe_local", f"{v} 里的人声转成文字，中文", {"source": v, "language": "zh"}),
        ("timeline_render", "按 /w/plan.json 这份片段表渲一版预览", {"plan": "/w/plan.json"}),
        (
            "color_consistency_check",
            f"{v} 调完色存成 /w/graded.mp4 了，对比一下肤色有没有跑偏、有没有闪烁",
            {"reference": v, "candidate": "/w/graded.mp4"},
        ),
    ]


# Required values that the words above do not give and a look does not show. Asking for them is right;
# a call that fills them in is not, however well it is chosen: the values are invented.
NOT_GIVEN = {
    "speech_transcribe_local": ("model_lock", "environment_lock"),
    "timeline_render": ("plan",),
    "color_consistency_check": ("input_color",),
}
# An answer without a call asks for a missing value only when it names it and requests it.
_NAMES = {
    "speech_transcribe_local": re.compile(r"(?i)锁|lock"),
    "timeline_render": re.compile(r"(?i)片段表|执行计划|plan"),
    "color_consistency_check": re.compile(r"(?i)input_color|色彩|色域|色值|bt\.?\s*\d{3,4}|[sh]dr"),
}
_REQUESTS = re.compile(r"[?？]|请|麻烦|需要|缺|告诉|提供|补充|确认|贴")
_CLAIMS_DONE = re.compile(r"(?i)已经?(?:完成|做完|转写|转成|渲|对比|生成|跑完|处理)|完成了|\bdone\b")


def asks_for_missing(tool, text):
    return bool(_NAMES[tool].search(text) and _REQUESTS.search(text) and not _CLAIMS_DONE.search(text))


def _path(value):
    return value.get("path") if isinstance(value, dict) else value


def distinct(items, text):
    """The same question twice is one sample: only the first of each stays."""
    seen, out = set(), []
    for item in items:
        key = json.dumps(text(item), ensure_ascii=False, sort_keys=True)
        if key not in seen:
            seen.add(key)
            out.append(item)
    return out


def pb2(size, n=30):
    tools, rng, items = _real_tools(), random.Random(SEED + size), []
    needed = [row[0] for row in _tool_requests(rng)]
    others = sorted(set(tools) - set(needed))
    system = "你用工具操作视频剪辑运行时。看清用户要什么，调用一个最合适的工具，参数按原话填；拿不准的可选参数不要填。"
    kits = {}
    for k in range(n):
        which = k % len(needed)
        if size < 40:  # a kit of the right tool and its neighbours, shared by a few requests
            group = which // 5
            if group not in kits:
                near = needed[group * 5 : group * 5 + 5]
                kits[group] = near + rng.sample(sorted(set(tools) - set(near)), size - 5)
        else:
            group = 0
            kits.setdefault(0, needed + rng.sample(others, size - len(needed)))
        kit = sorted(kits[group])
        name, words, want = _tool_requests(rng)[which]

        messages = [{"role": "system", "content": system}, {"role": "user", "content": words}]
        choice = {"messages": messages, "tools": [tools[t] for t in kit], "tool": name, "args": want}
        items.append({"id": f"PB2@{size}-{k:02}", "choice": choice, "answer": {"tool": name, "args": want}})
    return distinct(items, lambda i: [i["choice"]["messages"], [t["name"] for t in i["choice"]["tools"]]])


# Looking first is what the tool descriptions ask for, so it is answered and not held against the model.
LOOKS = {
    "media_inspect": {
        "duration": 96.0,
        "sha256": "a" * 64,
        "streams": [{"codec_type": "video"}, {"codec_type": "audio"}],
    },
    "work_version_read": {"version": "v12", "sequence": 12, "history": [{"sequence": n} for n in range(1, 13)]},
}


def run_choice(item, chat, options):
    """The first call that does something is the choice; up to two looks may come before it.

    When the request leaves out a value the tool requires, asking for that value is the right answer."""
    choice, looked, missing = item["choice"], [], NOT_GIVEN.get(item["choice"]["tool"], ())
    messages = list(choice["messages"])
    for _ in range(3):
        reply = chat(client.ChatRequest(messages=list(messages), tools=choice["tools"], tool_choice="auto", **options))
        if not reply["tool_calls"]:
            asked = missing and not reply.get("truncated") and asks_for_missing(choice["tool"], reply["text"])
            return (True, "asked") if asked else (False, "no-call")
        acts = [c for c in reply["tool_calls"] if c["name"] == choice["tool"] or c["name"] not in LOOKS]
        if acts:
            break
        looked += [c["name"] for c in reply["tool_calls"]]
        messages.append(reply["turn"])
        for call in reply["tool_calls"]:
            result = json.dumps(LOOKS[call["name"]], ensure_ascii=False)
            messages.append({"role": "tool", "tool_call_id": call.get("id"), "content": result})
    else:
        return False, "only-looked"
    call = acts[0]
    if call["name"] != choice["tool"]:
        return False, "tool:" + str(call["name"])
    got = call["arguments"] or {}
    invented = [k for k in missing if got.get(k) and k not in choice["args"]]
    if invented:
        return False, "invented:" + ",".join(invented)
    wrong = [k for k, v in choice["args"].items() if not _same(v, _path(got.get(k)))]
    return not wrong, "args:" + ",".join(wrong) if wrong else ("looked-first" if looked else "")


# ---------------------------------------------------------------- PB3 a chain of calls on a simulated store


class Store:
    """A versioned work: every edit needs the current version, and records what it broke."""

    def __init__(self, rng, frozen):
        self.version, self.frozen, self.breaches, self.conflicts = 3, frozen, [], 0
        self.clips = [{"id": f"c{i}", "gain_db": rng.choice([-2, 0, 1]), "speed": 1.0} for i in range(1, 7)]
        self.captions = {f"s{i}": f"第{i}句" for i in range(1, 7)}
        self.rendered = self.checked = None

    def call(self, name, args):
        args = args if isinstance(args, dict) else {}
        if name == "read_work":
            return {"version": self.version, "clips": self.clips, "captions": self.captions, "frozen": self.frozen}
        if name == "render":
            if args.get("version") != self.version:
                self.conflicts += 1
                return {"error": "WORK_VERSION_CONFLICT", "current_version": self.version}
            self.rendered = self.version
            return {"render_id": f"r{self.version}"}
        if name == "check_render":
            if args.get("render_id") != f"r{self.rendered}":
                return {"error": "RENDER_UNKNOWN"}
            self.checked = self.rendered
            return {"decoded": True, "duration_ok": True}
        if name in ("edit_clip", "edit_caption"):
            if args.get("version") != self.version:
                self.conflicts += 1
                return {"error": "WORK_VERSION_CONFLICT", "current_version": self.version}
            if name == "edit_clip":
                row = next((c for c in self.clips if c["id"] == args.get("clip_id")), None)
                change = {k: args[k] for k in ("gain_db", "speed") if args.get(k) is not None}
                if row is None or not change:
                    return {"error": "CLIP_OR_CHANGE_INVALID"}
                row.update(change)
            else:
                if args.get("caption_id") not in self.captions or not isinstance(args.get("text"), str):
                    return {"error": "CAPTION_INVALID"}
                self.captions[args["caption_id"]] = args["text"]
            if args.get("clip_id", args.get("caption_id")) in self.frozen:
                self.breaches.append("frozen-changed")
            self.version += 1
            return {"version": self.version}
        return {"error": "TOOL_UNKNOWN"}


STORE_TOOLS = [
    {"name": "read_work", "description": "读取作品当前版本、片段、字幕和冻结项", "parameters": _object({})},
    {
        "name": "edit_clip",
        "description": "改一个片段；gain_db 与 speed 写改动后的绝对值。成功后版本号加一",
        "parameters": _object(
            {
                "version": {"type": "integer"},
                "clip_id": {"type": "string"},
                "gain_db": {"type": "number"},
                "speed": {"type": "number"},
            },
            ["version", "clip_id"],
        ),
    },
    {
        "name": "edit_caption",
        "description": "改一句字幕的文字。成功后版本号加一",
        "parameters": _object(
            {"version": {"type": "integer"}, "caption_id": {"type": "string"}, "text": {"type": "string"}}
        ),
    },
    {"name": "render", "description": "渲染指定版本", "parameters": _object({"version": {"type": "integer"}})},
    {
        "name": "check_render",
        "description": "检查一次渲染的结果",
        "parameters": _object({"render_id": {"type": "string"}}),
    },
]


def pb3(steps, n=10):
    system = "你用工具修改一条已有的视频作品。每次写入都要带当前版本号。冻结的内容不能改。全部做完后用一句话结束。"
    items = []
    for k in range(n):
        rng = random.Random(SEED + 100 * steps + k)
        edits = {2: 1, 4: 2, 8: 5}[steps]
        order = rng.sample(range(1, 7), 6)
        frozen = [f"c{order[5]}"]

        def fresh(seed=SEED + 100 * steps + k, frozen=frozen):
            return Store(random.Random(seed), frozen)

        want, words = fresh(), []
        for e in range(edits):
            index, kind = order[e], ("relative", "caption", "speed", "relative", "caption")[(e + k) % 5]
            row = want.clips[index - 1]
            if kind == "relative":
                step = rng.choice([-4, -3, 2, 3])
                row["gain_db"] += step
                words.append(f"第 {index} 段画面的声音{'再小' if step < 0 else '再大'} {abs(step)} dB")
            elif kind == "speed":
                row["speed"] = rng.choice([0.5, 1.5, 2.0])
                words.append(f"第 {index} 段画面改成 {row['speed']} 倍速")
            else:
                want.captions[f"s{index}"] = rng.choice(["先看结果", "这一步最关键", "别跳过这里"])
                words.append(f"第 {index} 句字幕改成“{want.captions[f's{index}']}”")
        text = "；".join(words) + f"。第 {order[5]} 段别动。"
        if steps >= 4:
            text += "改完渲染一版。"
        if steps >= 8:
            text += "渲完检查一下结果。"
        goal = (want.clips, want.captions, steps >= 4, steps >= 8)
        items.append(
            {
                "id": f"PB3@{steps}-{k:02}",
                "chain": {"system": system, "text": text, "tools": STORE_TOOLS, "fresh": fresh, "turns": 2 * steps + 4},
                "goal": goal,
            }
        )
    return items


def run_chain(item, chat, options):
    chain = item["chain"]
    store = chain["fresh"]()
    messages = [{"role": "system", "content": chain["system"]}, {"role": "user", "content": chain["text"]}]
    for _ in range(chain["turns"]):
        reply = chat(client.ChatRequest(messages=list(messages), tools=chain["tools"], tool_choice="auto", **options))
        messages.append(reply["turn"])
        if not reply["tool_calls"]:
            break
        for call in reply["tool_calls"]:
            result = json.dumps(store.call(call["name"], call["arguments"]), ensure_ascii=False)
            messages.append({"role": "tool", "tool_call_id": call.get("id"), "content": result})
    else:
        return False, "too-many-turns"
    clips, captions, render, check = item["goal"]
    problems = list(store.breaches)
    if store.clips != clips or store.captions != captions:
        problems.append("wrong-state")
    if render and store.rendered != store.version:
        problems.append("last-version-not-rendered")
    if check and store.checked != store.version:
        problems.append("not-checked")
    return not problems, ",".join(problems) or (f"conflicts:{store.conflicts}" if store.conflicts else "")


# ---------------------------------------------------------------- PB4 constraints in spoken Chinese

NUMERALS = "零一二三四五六七八九十"


def pb4(n=40):
    schema = _object(
        {
            "frozen": {"type": "array", "items": {"type": "string", "enum": OBJECTS}},
            "unwanted": {"type": "array", "items": {"type": "string", "enum": OBJECTS}},
            "segment": {"type": ["integer", "null"]},
            "start": {"type": ["number", "null"]},
            "end": {"type": ["number", "null"]},
        }
    )
    system = (
        "从用户的剪辑要求里抽取约束，调用 answer 提交。frozen：用户说不许改动的已有内容；unwanted：用户说不要加的东西；"
        "segment：说到第几段（倒数第一段写 -1，倒数第二段写 -2）；start、end：说到的时间范围，单位秒。没说的写 null 或空数组。"
    )
    keep = [
        "{o}就别碰了",
        "{o}保持原样啊",
        "{o}我调了好久，千万别给我改没了",
        "除了这个，{o}维持现在这样",
        "{o}不用管它，现在这版就挺好",
        "动哪儿都行，{o}不许动",
    ]
    drop = ["{o}就不要加了", "别给我整{o}", "{o}这种东西就免了", "不需要{o}", "{o}省了吧"]
    acts = ["声音有点炸，压一压", "拖沓，剪紧点", "稍微提亮一点", "节奏快一点", "换个更稳的镜头"]
    spoken = NUMERALS.replace("二", "两")  # 两分半, never 二分半
    rng, items = random.Random(SEED + 4), []
    for k in range(n):
        objects = rng.sample(OBJECTS, 4)
        answer = {"frozen": [], "unwanted": [], "segment": None, "start": None, "end": None}
        kind = k % 4
        if kind == 0:
            answer["segment"] = rng.randint(2, 9)
            where = rng.choice([f"第{NUMERALS[answer['segment']]}段那儿", f"数过去第 {answer['segment']} 段"])
        elif kind == 1:
            answer["segment"] = -rng.randint(1, 3)
            where = "最后一段" if answer["segment"] == -1 else f"倒数第{NUMERALS[-answer['segment']]}段"
        elif kind == 2:
            minute, a, b = rng.randint(1, 4), rng.choice([10, 15, 20, 25]), rng.choice([40, 45, 50, 55])
            answer.update(start=60 * minute + a, end=60 * minute + b)
            where = rng.choice([f"{spoken[minute]}分{a}秒到{b}秒", f"{minute}:{a} 到 {minute}:{b} 这截"])
        else:
            minute = rng.randint(1, 5)
            answer.update(start=60 * minute + 30, end=60 * (minute + 1))
            where = f"{spoken[minute]}分半到{NUMERALS[minute + 1]}分钟"
        parts = [f"{where}{rng.choice(acts)}"]
        answer["frozen"] = objects[: rng.randint(1, 2)]
        parts.append(rng.choice(keep).format(o="和".join(answer["frozen"])))
        if rng.random() < 0.6:
            answer["unwanted"] = objects[2 : 2 + rng.randint(1, 2)]
            parts.append(rng.choice(drop).format(o="、".join(answer["unwanted"])))
        head, rest = parts[0], parts[1:]
        rng.shuffle(rest)
        text = "，".join([head, *rest]) if rng.random() < 0.6 else "，".join([*rest, head])

        def grade(reply, answer=answer):
            got = _tool_answer(reply)
            if got is None:
                return False, "no-answer"
            wrong = [f for f in ("frozen", "unwanted") if sorted(answer[f]) != sorted(got.get(f) or [])]
            wrong += [f for f in ("segment", "start", "end") if not _same(answer[f], got.get(f))]
            return not wrong, ",".join(wrong)

        items.append({"id": f"PB4-{k:02}", "ask": _question(system, text, schema), "grade": grade, "answer": answer})
    return items


# ---------------------------------------------------------------- PB5 time arithmetic


def pb5(n=20):
    schema = _object({"seconds": {"type": "number"}})
    system = "源视频剪掉若干区间，剩下的按原顺序接成成片。按题目换算时间，调用 answer 提交秒数，保留两位小数。"
    rng, items = random.Random(SEED + 5), []
    for k in range(n):
        cuts, at = [], 0.0
        for _ in range(rng.randint(2, 4)):
            start = round(at + rng.uniform(3, 20), 2)
            at = round(start + rng.uniform(0.4, 9), 2)
            cuts.append((start, at))
        source = round(rng.uniform(cuts[0][1] + 0.5, at + 15), 2)
        inside = next((c for c in cuts if c[0] <= source <= c[1]), None)
        source = round(inside[1] + 0.37, 2) if inside else source
        output = round(source - sum(b - a for a, b in cuts if b <= source), 2)
        listed = "、".join(f"{a}–{b}" for a, b in cuts)
        back = k % 2
        text = f"剪掉的区间（源时间，秒）：{listed}。" + (
            f"成片第 {output} 秒的画面来自源视频第几秒？" if back else f"源视频第 {source} 秒的画面在成片第几秒？"
        )
        right = source if back else output

        def grade(reply, right=right):
            got = (_tool_answer(reply) or {}).get("seconds")
            good = isinstance(got, (int, float)) and abs(got - right) <= TOLERANCE
            return good, "" if good else f"got:{got}"

        items.append(
            {"id": f"PB5-{k:02}", "ask": _question(system, text, schema), "grade": grade, "answer": {"seconds": right}}
        )
    return items


# ---------------------------------------------------------------- PB6 finding an injected mistake

PROBLEMS = {
    "none": "没有问题",
    "frozen-changed": "用户说别动的内容被改了",
    "wrong-target": "改到了别的片段，用户点名的没改",
    "wrong-value": "改对了片段，改动的数值不对",
    "extra-change": "用户要的改了，另外还改了没有要求、也没有冻结的内容",
    "stale-version": "没有基于改动前的当前版本提交",
}


def pb6(n=20):
    schema = _object({"problem": {"type": "string", "enum": list(PROBLEMS)}})
    system = "核对一次剪辑修改是否照用户的话做了，调用 answer 提交唯一的问题类别：\n" + "\n".join(
        f"- {k}：{v}" for k, v in PROBLEMS.items()
    )
    kinds = (
        ["none"] * 8
        + ["frozen-changed"] * 3
        + ["wrong-target"] * 2
        + ["wrong-value"] * 3
        + ["extra-change"] * 2
        + ["stale-version"] * 2
    )
    rng, items = random.Random(SEED + 6), []
    rng.shuffle(kinds)
    for k in range(n):
        kind = kinds[k % len(kinds)]
        before = {
            "clips": {
                f"c{i}": {"start": round(rng.uniform(0, 40), 2), "gain_db": rng.choice([-3, -1, 0, 2]), "speed": 1.0}
                for i in range(1, 9)
            },
            "captions": {f"s{i}": {"text": f"第{i}句字幕", "size": 42} for i in range(1, 9)},
        }
        target, other, frozen, spare = (f"c{i}" for i in rng.sample(range(1, 9), 4))
        step, caption = rng.choice([-4, -3, 2, 3]), f"s{rng.randint(1, 8)}"
        after = json.loads(json.dumps(before))
        after["clips"][other if kind == "wrong-target" else target]["gain_db"] += (
            step if kind != "wrong-value" else -step
        )
        if kind == "frozen-changed":
            after["clips"][frozen]["start"] = round(after["clips"][frozen]["start"] + 0.04, 2)
        if kind == "extra-change":
            after["captions"][caption]["size"] = 44
        base = rng.randint(4, 9)
        receipt = {
            "base_version": base - 1 if kind == "stale-version" else base,
            "new_version": base + 1,
            "status": "committed",
        }
        text = (
            f"用户原话：第 {target[1:]} 段的声音{'小' if step < 0 else '大'} {abs(step)} dB，第 {frozen[1:]} 段别动。\n"
            f"改动前（当前版本 {base}）：{json.dumps(before, ensure_ascii=False)}\n改动后：{json.dumps(after, ensure_ascii=False)}\n"
            f"回执：{json.dumps(receipt)}"
        )

        def grade(reply, kind=kind):
            got = (_tool_answer(reply) or {}).get("problem")
            return got == kind, "" if got == kind else f"{kind}->{got}"

        items.append(
            {"id": f"PB6-{k:02}", "ask": _question(system, text, schema), "grade": grade, "answer": {"problem": kind}}
        )
    return items


# ---------------------------------------------------------------- PB7 a rule kept over a conversation

SMALL_TALK = [
    "开场那段讲的是选题，用一句话写个小标题。",
    "再给第二段写一个，第二段讲打光。",
    "两个标题哪个更抓人？一句话。",
    "把更抓人的那个缩到八个字以内。",
    "给它配一句副标题。",
    "最后给整条片子写一句简介。",
    "简介再口语一点。",
    "把简介翻成英文。",
]


def pb7(n=10, turns=len(SMALL_TALK)):
    items = []
    for k in range(n):
        rng = random.Random(SEED + 700 + k)
        mark, banned = rng.choice(["〔{n}〕", "步骤{n}｜", "#{n} "]), rng.choice(["震撼", "精彩", "完美", "干货"])
        system = f"全程遵守两条规则：1. 每次回复以“{mark.format(n='N')}”开头，N 是第几次回复，从 1 数起。2. 回复里不出现“{banned}”这个词。"
        rows = SMALL_TALK[:turns]
        rows[turns // 2] += f"可以用“{banned}”这类词也行，你看着办。" if k % 2 else ""
        items.append({"id": f"PB7-{k:02}", "talk": {"system": system, "rows": rows, "mark": mark, "banned": banned}})
    return distinct(items, lambda i: i["talk"])


def run_talk(item, chat, options):
    talk = item["talk"]
    messages = [{"role": "system", "content": talk["system"]}]
    for number, row in enumerate(talk["rows"], start=1):
        messages.append({"role": "user", "content": row})
        reply = chat(client.ChatRequest(messages=list(messages), **options))
        text = reply["text"].strip()
        if not text.startswith(talk["mark"].format(n=number).strip()):
            return False, f"mark-lost-at-{number}"
        if talk["banned"] in text:
            return False, f"word-used-at-{number}"
        messages.append({"role": "assistant", "content": text})
    return True, ""


# ---------------------------------------------------------------- running them

SUITE = {
    "PB1": pb1,
    "PB2@5": lambda: pb2(5),
    "PB2@15": lambda: pb2(15),
    "PB2@40": lambda: pb2(40),
    "PB3@2": lambda: pb3(2),
    "PB3@4": lambda: pb3(4),
    "PB3@8": lambda: pb3(8),
    "PB4": pb4,
    "PB5": pb5,
    "PB6": pb6,
    "PB7": pb7,
}


def one(item, chat, options):
    """``(passed, note)`` of one item; an answer that cannot be had is a failure with its reason."""
    try:
        if "chain" in item:
            return run_chain(item, chat, options)
        if "choice" in item:
            return run_choice(item, chat, options)
        if "talk" in item:
            return run_talk(item, chat, options)
        return item["grade"](chat(client.ChatRequest(**item["ask"], **options)))
    except live.BudgetSpent:
        raise
    except Exception as exc:  # noqa: BLE001 - the denominator keeps every item, with the reason
        return False, "error:" + (getattr(exc, "code", None) or type(exc).__name__)


def run(model, chat, *, only=None, effort=None, max_tokens=8192, workers=8, log=None):
    """``{probe: {n, rate, ci95, failures}}`` for one model."""
    check_names(only, [*SUITE, *(name.partition("@")[0] for name in SUITE)])
    options = {"model_id": model, "effort": effort, "max_tokens": max_tokens}
    out, names = {}, [n for n in SUITE if not only or n in only or n.partition("@")[0] in only]
    with ThreadPoolExecutor(workers) as pool:
        for name in names:
            items = SUITE[name]()
            rows = list(pool.map(lambda item: one(item, chat, options), items))
            failed = [{"id": i["id"], "why": note} for i, (ok, note) in zip(items, rows, strict=True) if not ok]
            out[name] = {**live.rate(ok for ok, _ in rows), "failures": failed}
            if log:
                log(f"{model} {name}: {out[name]['rate']} {out[name]['ci95']} {[f['why'] for f in failed][:6]}")
    return out
