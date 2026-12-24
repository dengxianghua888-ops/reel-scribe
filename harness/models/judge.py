"""A model that answers judgment nodes, with guardrails set by its tier (M6.2, M6.3, M6.4, M6.7).

``ModelJudge`` has the same interface as the scripted agent: ``judge(request) -> answer``. Around each
question it builds the prompt its knobs ask for, reads the reply back, checks it against what was
offered and against the user's own words, and then:

- one failed attempt tightens the guardrails for this step only (next tier's K4, K5, K7, K8) and the
  retry says what was wrong and how to fix it; broken form and wrong answers each have K6 retries;
- a choice the words cannot confirm is voted on when the model's measured accuracy allows it (K11);
- when attempts run out, or the tier needs an answer the words confirm (K6: ``target`` for the place to
  change, ``required`` for the change itself too) and they do not, a stronger configured model takes the
  step (K9), within the task's escalation cap (K12);
- an alternate whose tier may not finish this kind of work (K10) only proposes: the result is a candidate;
- otherwise it raises ``NoAnswer`` with the best proposal it has, and the caller delivers a lower rung.

It never fills a gap with a guess of its own, and it keeps a record of every attempt for the report.
"""

import copy
import datetime
import json
import threading
from collections import Counter

from harness import runtime_bridge
from harness.models import catalog, client, egress, gateway, prompts, tiers
from harness.plan import candidates

AGREES, CONTRADICTS, UNKNOWN = candidates.AGREES, candidates.CONTRADICTS, candidates.UNKNOWN


class NoAnswer(ValueError):
    """No usable answer for this judgment; ``proposal`` is an unconfirmed one, if there is any."""

    def __init__(self, code, detail="", proposal=None):
        super().__init__(f"JUDGMENT_NOT_OBTAINED: {code}" + (f": {detail}" if detail else ""))
        self.code, self.detail, self.proposal = code, detail, proposal


class _Rejected(Exception):
    """One attempt failed a check; ``fix`` goes back to the model."""

    def __init__(self, code, fix, shown="", format_only=False, answer=None):
        super().__init__(code)
        self.code, self.fix, self.shown, self.format_only, self.answer = code, fix, shown, format_only, answer


def output_mode(entry, wanted):
    """The K4 mode this model can really run: no native tool calls means JSON in the text."""
    if entry.get("tool_calling") != "native":
        return "json-text"
    if wanted == "strict" and entry.get("strict_schema") not in ("yes", "beta"):
        return "tool"
    return wanted


def _needs_the_words(level, op):
    """K6: whether an answer the words cannot confirm goes no further than a proposal."""
    if level == "target":
        return op == "locate"
    # which scenario is meant has no words to check against more often than not; a wrong one is caught
    # later, by the template and by the target check
    return level == "required" and op != "resolve-scenario"


class Seat:
    """One configured model and the tier it starts from."""

    def __init__(self, model_id, doc, config, profile=None, profile_dir=None):
        entry = catalog.resolve(doc, model_id)
        lifecycle = catalog.status_on(entry, datetime.date.today())
        if lifecycle["lifecycle"] == "retired":
            raise catalog.CatalogError("MODEL_RETIRED:" + model_id)
        self.model_id, self.entry, self.warning = entry["id"], entry, lifecycle["warning"]
        self.info = tiers.tier_of(self.model_id, doc=doc, profile=profile, directory=profile_dir, config=config)
        self.tier = self.info["tier"]
        self.knobs = tiers.knobs_for(self.tier, self.info["overrides"], config)


class ModelJudge:
    ladder = True  # the caller may deliver a lower rung when this judge has no answer

    def __init__(self, gate, models, *, tiers_config=None, profiles=None, profile_dir=None, on_attempt=None):
        """``models`` is the settings block ``{"primary", "alternates", "escalation"}``; ``profiles`` maps a
        model id to a ``model-profile/1`` given by the caller (simulations and tests); ``on_attempt`` sees
        what is about to be asked: ``{"request", "offered", "mode", "schema", "model"}``."""
        if not models.get("primary"):
            raise ValueError("MODEL_REQUIRED: set models.primary")
        self.gate, self.config = gate, tiers_config or tiers.load()
        self.on_attempt = on_attempt
        profiles = profiles or {}

        def seats(ids):
            return [Seat(m, gate.doc, self.config, profiles.get(m), profile_dir) for m in ids]

        self.primary = seats([models["primary"], *models.get("alternates", [])])
        self.stronger = seats(models.get("escalation", []))
        self.seat = self.primary[0]
        self.template = None  # what is being made, once known: some tiers may not finish every template
        self.answered_by = []  # seats whose answers a finished result would rest on
        self.name = "model:" + self.seat.model_id
        self.steps, self.accepted, self.proposals, self.asked = [], {}, {}, {}
        self.calls = self.tokens = self.escalations = 0
        self._lock = threading.RLock()
        self._judgments = runtime_bridge.load().judgments

    # ------------------------------------------------------------ what the caller reads

    @property
    def offer(self):
        return self.seat.knobs["K2"]["offer"]

    def summary(self):
        """The model part of the acceptance report."""
        failures = Counter(f for s in self.steps for f in s["failures"])
        sent = self.gate.ledger.rows()
        return {
            "model": self.seat.model_id,
            "tier": self.seat.tier,
            "tier_source": self.seat.info["source"],
            "tier_measured": self.seat.info["measured"],
            "model_warning": self.seat.warning,
            "knobs": copy.deepcopy(self.seat.knobs),
            "tiers_version": self.config["version"],
            "prompt_version": prompts.VERSION,
            "calls": self.calls,
            "requests": sum(r["calls"] for r in sent),  # retries after a timeout included: they may be billed
            "tokens": self.tokens,
            "steps": copy.deepcopy(self.steps),
            "guardrails": {
                "failed_attempts": dict(sorted(failures.items())),
                "tightened_steps": sum(bool(s["tightened_to"]) for s in self.steps),
                "voted_steps": sum(s["votes"] > 1 for s in self.steps),
                "escalations": self.escalations,
                "failovers": sum(len(s["failover"]) for s in self.steps),
                "steps_without_answer": sum(s["status"] != "answered" for s in self.steps),
            },
            "egress": sent,
            "providers": self.gate.health(),
        }

    # ------------------------------------------------------------ one judgment

    def __call__(self, request):
        return self.ask(request)

    def ask(self, request, *, for_candidate=False):
        """The answer to one judgment. ``for_candidate`` accepts one the words cannot confirm: it will
        only be used for a candidate the user has not adopted."""
        with self._lock:
            node = request["node_id"]
            self.asked[node] = copy.deepcopy(request)
            self.accepted.pop(node, None)  # an earlier answer belonged to an earlier question
            self.proposals.pop(node, None)
            step = {
                "node": node,
                "op": request["op"],
                "status": "no-answer",
                "model": None,
                "tier": None,
                "attempts": 0,
                "failures": [],
                "repairs": [],
                "tightened_to": None,
                "votes": 0,
                "escalated": False,
                "failover": [],
                "verdict": None,
                "reason": None,
                "for_candidate": for_candidate,
            }
            self.steps.append(step)
            try:
                answer = self._climb(request, step, for_candidate)
            except NoAnswer as exc:
                step["reason"] = exc.code
                if exc.proposal is not None:
                    self.proposals[node] = exc.proposal
                raise
            step["status"] = "answered"
            self.accepted[node] = answer
            return copy.deepcopy(answer)

    def _climb(self, request, step, for_candidate):
        try:
            return self._sit(self.primary, request, step, for_candidate)
        except NoAnswer as exc:
            target = self.seat.knobs["K9"]["escalate_to"]
            able = [s for s in self.stronger if target and tiers.TIERS.index(s.tier) <= tiers.TIERS.index(target)]
            if not able or self.escalations >= self.seat.knobs["K12"]["escalations_per_task"]:
                raise
            self.escalations += 1
            step["escalated"] = True
            try:
                return self._sit(able, request, step, for_candidate)
            except NoAnswer as higher:
                raise NoAnswer(higher.code, higher.detail, higher.proposal or exc.proposal) from None

    def _sit(self, seats, request, step, for_candidate):
        """Ask the first model that can be reached; an alternate brings its own tier and knobs."""
        last = None
        for seat in seats:
            try:
                answer = self._attempts(seat, request, step, for_candidate)
            except (gateway.ProviderUnavailable, egress.EgressDenied) as exc:
                last = getattr(exc, "code", None) or str(exc)
                step["failover"].append({"from": seat.model_id, "why": last})
                continue
            if for_candidate:
                return answer
            if self.template and not tiers.allows_final(self.template, seat.knobs, self.config):
                raise NoAnswer("TEMPLATE_NOT_SAFE_FOR_TIER", f"{seat.model_id} ({seat.tier})", answer)
            self.answered_by.append(seat)
            return answer
        code = "EGRESS_DENIED" if str(last).startswith("EGRESS_DENIED") else "MODEL_UNAVAILABLE"
        raise NoAnswer(code, str(last))

    def _attempts(self, seat, request, step, for_candidate):
        knobs, tier = seat.knobs, seat.tier
        retries, feedback, format_only, room = knobs["K6"]["retries"], None, False, 1
        failures, valid, proposal = Counter(), [], None
        step.update(model=seat.model_id, tier=seat.tier)
        while True:
            try:
                answer, verdict, enumerated = self._once(
                    seat, knobs, request, step, feedback, format_only, room, len(valid)
                )
            except _Rejected as bad:
                # counted apart: a slip in the JSON says nothing about whether the model knows the answer
                failures[bad.format_only] += 1
                step["failures"].append(bad.code)
                proposal = bad.answer if bad.answer is not None else proposal
                if failures[bad.format_only] > retries:
                    raise NoAnswer(bad.code, bad.fix, proposal) from None
                knobs, tier = tiers.tighten(knobs, tier, self.config)
                step["tightened_to"] = tier
                feedback, format_only = {"answer": bad.shown, "fix": bad.fix}, bad.format_only
                room = 2 * room if bad.code == "ANSWER_CUT_OFF" else room
                continue
            step["verdict"] = verdict
            if verdict == AGREES:
                return answer
            valid.append(answer)
            feedback, format_only = None, False
            accuracy = seat.info["pick_accuracy"]
            trusted = accuracy is not None and accuracy > self.config["vote_floor"]
            votes = seat.knobs["K11"]["votes"] if enumerated and trusted else 1
            step["votes"] = len(valid)
            if len(valid) < votes:
                continue
            chosen = self._majority(valid)
            if chosen is None:
                raise NoAnswer("JUDGMENT_NO_MAJORITY", f"{votes} 次选择各不相同")
            if _needs_the_words(seat.knobs["K6"]["corroborate"], request["op"]) and not for_candidate:
                raise NoAnswer("ANSWER_NOT_CONFIRMED_BY_REQUEST", candidates.assess(request, chosen)[1], chosen)
            return chosen

    @staticmethod
    def _majority(valid):
        counts = Counter(json.dumps(a, ensure_ascii=False, sort_keys=True) for a in valid)
        text, n = counts.most_common(1)[0]
        return json.loads(text) if n * 2 > len(valid) else None

    # ------------------------------------------------------------ one attempt

    def _once(self, seat, knobs, request, step, feedback, format_only, room, vote):
        if self.calls >= self.seat.knobs["K12"]["calls_per_task"]:
            raise NoAnswer("CALL_BUDGET_SPENT", f"{self.calls} 次调用")
        offered = candidates.offer(request) if knobs["K5"]["edits"] == "candidates" else []
        if vote and offered:  # another order for another vote, so a habit of picking "1" does not win
            shift = vote % len(offered)
            offered = [{**c, "n": n} for n, c in enumerate(offered[shift:] + offered[:shift], start=1)]
        mode = output_mode(seat.entry, knobs["K4"]["mode"])
        messages, tools, schema = prompts.build(request, knobs, offered=offered, mode=mode, feedback=feedback)
        chat = client.ChatRequest(
            model_id=seat.model_id,
            messages=messages,
            tools=tools,
            tool_choice=prompts.TOOL if tools else None,
            effort=knobs["K13"]["format" if format_only else "judgment"],
            max_tokens=seat.knobs["K12"]["max_tokens"] * min(room, 4),
            strict=mode == "strict",
        )
        step["attempts"] += 1
        self.calls += 1
        if self.on_attempt:
            about = {"request": request, "offered": offered, "mode": mode, "schema": schema, "model": seat.model_id}
            self.on_attempt(about)
        response = self.gate.chat(chat, prompts.data_classes(request))
        self.tokens += client.tokens_of(response["usage"])
        shown = response["text"] or json.dumps([c["raw_arguments"] for c in response["tool_calls"]], ensure_ascii=False)
        try:
            value, repairs = prompts.read(response, schema)
        except prompts.AnswerFormatError as exc:
            raise _Rejected(exc.code, exc.fix, shown, format_only=True) from None
        step["repairs"] = sorted(set(step["repairs"]) | set(repairs))
        answer = self._canonical(request, offered, value, shown)
        if request["op"] != "resolve-scenario":
            try:
                settled = self._judgments.validate(request["op"], request["options"], answer, request.get("limits"))
            except self._judgments.JudgmentError as exc:
                raise _Rejected(exc.code, exc.fix, shown) from None
            # the same picks in another order are the same answer
            answer = {key: settled.get(key, value) for key, value in answer.items()}
        verdict, message = candidates.assess(request, answer)
        if verdict == CONTRADICTS:
            raise _Rejected("ANSWER_CONTRADICTS_REQUEST", message, shown, answer=answer)
        return answer, verdict, bool(offered) or request["op"] in ("resolve-scenario", "select")

    def _canonical(self, request, offered, value, shown):
        if not offered:
            return value["id"] if request["op"] == "resolve-scenario" else value
        numbers = value["pick"] if isinstance(value["pick"], list) else [value["pick"]]
        rows = [c for c in offered if c["n"] in numbers]
        if candidates.NONE_FITS in numbers or not rows:
            raise _Rejected("NO_OFFERED_CHOICE_FITS", "请再逐项对照一遍原话；确实都不对，就再选一次 0。", shown)
        return candidates.merge(request, rows)


def from_settings(settings, transport, *, environ=None, **options):
    """The judge the project settings describe, or ``None`` when no model is configured."""
    if not settings["models"].get("primary"):
        return None
    return ModelJudge(gateway.Gateway(transport, settings=settings, environ=environ), settings["models"], **options)
