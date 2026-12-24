"""Simulated weak models: they know the right answer and get it wrong at stated rates (roadmap batch 7).

A ``SimulatedModel`` answers inside ``client.FakeModel``: it receives the real provider request a ``ModelJudge`` built and
returns a provider payload, so prompts, parsing, checks, retries, failover and the ladder all run as
they would with a real model. Around the right answer it injects faults with a seeded generator:

- repairable form errors (code fences, prose around the JSON, trailing commas, single quotes, units);
- broken form (no JSON, a cut-off object, a missing or an unknown field, an id nobody offered);
- wrong answers of the right form, and "none of these" when one does fit;
- stubborn questions: a wrong answer that comes back on every attempt;
- outages: overload and timeouts.

The rates are assumptions, not measurements of any model. They say how the program behaves when a
model fails this often; how often a real model does is measured in batch 8.
"""

import json
import random

from harness.models import gateway
from harness.plan import candidates

# Per attempt, except ``stubborn`` (per question). Free-form answers are harder than picking a number.
LEVELS = {
    "mild": {
        "repairable": 0.10,
        "broken": 0.05,
        "wrong_pick": 0.05,
        "wrong_free": 0.10,
        "none_fits": 0.02,
        "stubborn": 0.01,
        "outage": 0.01,
    },
    "weak": {
        "repairable": 0.20,
        "broken": 0.12,
        "wrong_pick": 0.15,
        "wrong_free": 0.30,
        "none_fits": 0.05,
        "stubborn": 0.03,
        "outage": 0.02,
    },
    "harsh": {
        "repairable": 0.30,
        "broken": 0.25,
        "wrong_pick": 0.30,
        "wrong_free": 0.50,
        "none_fits": 0.10,
        "stubborn": 0.10,
        "outage": 0.05,
    },
    "perfect": dict.fromkeys(
        ("repairable", "broken", "wrong_pick", "wrong_free", "none_fits", "stubborn", "outage"), 0.0
    ),
}


def _same(a, b):
    if isinstance(a, dict) and isinstance(b, dict):
        return {k: v for k, v in a.items() if v} == {k: v for k, v in b.items() if v}
    return a == b


class SimulatedModel:
    """``truth(request) -> {"answer": ..., "accepts": callable}`` knows the right answer for a question;
    ``accepts(answer)`` allows for more than one. ``script`` forces the first behaviours in order."""

    def __init__(self, truth, rates, seed, script=()):
        self.truth, self.rates, self.random = truth, rates, random.Random(seed)
        self.script, self.about, self.stubborn, self.log = list(script), None, {}, []

    def attend(self, about):
        """The judge's ``on_attempt`` hook: which question the next request is about."""
        self.about = about

    # ------------------------------------------------------------ choosing a behaviour

    def _behaviour(self, picking):
        if self.script:
            return self.script.pop(0)
        node, r = self.about["request"]["node_id"], self.rates
        if node not in self.stubborn:
            self.stubborn[node] = self.random.random() < r["stubborn"]
        if self.random.random() < r["outage"]:
            return "outage"
        if self.random.random() < r["broken"]:
            return "broken"
        if self.stubborn[node]:
            return "stubborn"
        if picking and self.random.random() < r["none_fits"]:
            return "none-fits"
        if self.random.random() < r["wrong_pick" if picking else "wrong_free"]:
            return "wrong"
        return "right"

    def __call__(self, http):
        request, offered = self.about["request"], self.about["offered"]
        behaviour = self._behaviour(bool(offered))
        self.log.append({"node": request["node_id"], "op": request["op"], "behaviour": behaviour})
        if behaviour == "outage":
            raise gateway.HttpStatus(503) if self.random.random() < 0.5 else TimeoutError("simulated")
        value = self._value(behaviour, request, offered)
        return self._payload(http, value, broken=behaviour == "broken")

    # ------------------------------------------------------------ the answer

    def _value(self, behaviour, request, offered):
        truth = self.truth(request)
        if offered:
            right = [c["n"] for c in offered if truth["accepts"](c["answer"])]
            if request["op"] == "locate":  # several numbers may be needed together
                wanted = {i for ids in (truth["answer"] or {}).values() for i in ids}
                right = [c["n"] for c in offered if {i for ids in c["answer"].values() for i in ids} <= wanted]
            wrong = [c["n"] for c in offered if c["n"] not in right]
            if behaviour == "none-fits" or not right and behaviour not in ("wrong", "stubborn"):
                pick = [candidates.NONE_FITS]
            elif behaviour in ("wrong", "stubborn") and wrong:
                pick = [wrong[0] if behaviour == "stubborn" else self.random.choice(wrong)]
            else:
                pick = right if request["op"] == "locate" else right[:1]
            return {"pick": pick if request["op"] == "locate" else pick[0]}
        answer = truth["answer"]
        if behaviour in ("wrong", "stubborn"):
            answer = self._wrong(request, answer, 0 if behaviour == "stubborn" else None)
        return {"id": answer} if request["op"] == "resolve-scenario" else answer

    def _wrong(self, request, answer, fixed):
        """Another answer of the right form, from the same options."""

        def choice(rows):
            return rows[fixed] if fixed is not None else self.random.choice(rows)

        op, options = request["op"], request["options"]
        if op == "resolve-scenario":
            return choice([o for o in options if o != answer] or [answer])
        if op == "locate":
            keys = {"clip": "clip_ids", "caption": "caption_ids", "audio": "audio_ids"}
            rows = [{keys[o["kind"]]: [o["id"]]} for o in options]
            return choice([r for r in rows if not _same(r, answer)])
        if op == "select":
            ids = [o["id"] for o in options]
            rows = [{"ids": [i for i in ids if (i in answer["ids"]) != (i == flip)]} for flip in ids]
            return choice([r for r in rows if r["ids"]] or [answer])
        edits = json.loads(json.dumps(answer))
        change = edits["edits"][0]["set"]
        if "gain_db" in change:
            now = options["target_details"][0]["gain_db"]
            change["gain_db"] = choice([round(2 * now - change["gain_db"], 6), 0, 40])
        elif "text" in change:
            change["text"] = choice([change["text"][:-1] or "？", change["text"] + "！"])
        else:
            change["end"] = choice([change["end"] + 1, change["end"] + 0.5])
        return edits

    # ------------------------------------------------------------ the wire form

    def _payload(self, http, value, broken):
        text = json.dumps(value, ensure_ascii=False)
        finish = "stop"
        if broken:
            text, finish = self._broken(text, value)
        elif self.random.random() < self.rates["repairable"]:
            text = self._untidy(text)
        usage = {"total_tokens": (len(json.dumps(http.body, ensure_ascii=False)) + len(text)) // 2}
        message = {"content": text}
        if http.body.get("tools"):
            message = {"tool_calls": [{"function": {"name": "answer", "arguments": text}}]}
        return {"choices": [{"message": message, "finish_reason": finish}], "usage": usage}

    def _untidy(self, text):
        kind = self.random.randrange(4)
        if kind == 0:
            return "```json\n" + text + "\n```"
        if kind == 1:
            return "好的，答案是：" + text + "。"
        if kind == 2:
            return text[:-1] + ",}"
        return text.replace('"', "'")

    def _broken(self, text, value):
        kind = self.random.randrange(5)
        if kind == 0:
            return "我觉得应该选原话里说的那个。", "stop"
        if kind == 1:
            return text[: max(1, len(text) // 2)], "length"
        if kind == 2:
            return "{}", "stop"
        if kind == 3:
            return json.dumps({"answer_is": value}, ensure_ascii=False), "stop"
        return json.dumps({"pick": 99} if "pick" in value else {"clip_ids": ["does-not-exist"]}), "stop"
