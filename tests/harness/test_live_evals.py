"""The batch 8.3 measuring code, without a network: right answers pass every probe, wrong ones fail,
the spending cap holds, and a stopped run resumes without paying again."""

import json
import re
import urllib.error

import pytest

from harness import config as harness_config
from harness.evals import acceptance_tasks, entry_choice, live, matrix, probes, routing_live, tier_batch, vertical
from harness.models import catalog, client, gateway

FLASH = "deepseek/deepseek-flash"
ENV = {"DEEPSEEK_API_KEY": "not-a-key"}


def reply(text=None, calls=()):
    rows = [{"id": f"t{n}", "function": {"name": c[0], "arguments": json.dumps(c[1])}} for n, c in enumerate(calls)]
    message = {"role": "assistant", "content": text, **({"tool_calls": rows} if rows else {})}
    return client.parse("openai-chat", {"model": "m", "choices": [{"message": message}]})


# ---------------------------------------------------------------- probes


def right_answer(item):
    answer = item["answer"]
    if item["id"].startswith("PB1"):
        return reply(json.dumps(answer, ensure_ascii=False))
    if item["id"].startswith("PB2"):
        return reply(calls=[(answer["tool"], answer["args"])])
    return reply(calls=[("answer", answer)])


@pytest.mark.parametrize("name", [n for n in probes.SUITE if n.startswith(("PB1", "PB2", "PB4", "PB5", "PB6"))])
def test_the_right_answer_passes_and_another_items_answer_fails(name):
    items = probes.SUITE[name]()
    assert len({i["id"] for i in items}) == len(items)
    assert all(probes.one(i, lambda _, i=i: right_answer(i), {"model_id": FLASH})[0] for i in items)
    others = items[1:] + items[:1]
    swapped = [(a, b) for a, b in zip(items, others, strict=True) if a["answer"] != b["answer"]]
    assert len(swapped) >= len(items) * 0.6
    assert not any(probes.one(a, lambda _, b=b: right_answer(b), {"model_id": FLASH})[0] for a, b in swapped)
    assert probes.one(items[0], lambda _: reply("不知道"), {"model_id": FLASH})[0] is False


def test_the_tool_probe_shows_the_right_tool_and_the_stated_number_of_tools():
    for size in (5, 15, 40):
        for item in probes.pb2(size):
            names = [t["name"] for t in item["choice"]["tools"]]
            assert len(names) == len(set(names)) == size and item["answer"]["tool"] in names


def test_looking_first_is_not_held_against_the_model():
    item = next(i for i in probes.pb2(15) if i["answer"]["tool"] == "work_version_restore")
    look = lambda request: reply(calls=[("work_version_read", {"store": "/w/x.sqlite"})])  # noqa: E731
    careful = lambda request: right_answer(item) if len(request.messages) > 2 else look(request)  # noqa: E731
    assert probes.one(item, careful, {"model_id": FLASH}) == (True, "looked-first")
    assert probes.one(item, look, {"model_id": FLASH}) == (False, "only-looked")


def solver(item, *, careless=False):
    """Plays a chain by its goal; the careless one never looks at the version."""
    clips, captions, render, check = item["goal"]

    def chat(request):
        seen = [json.loads(m["content"]) for m in request.messages if m["role"] == "tool"]
        if not seen:
            return reply(calls=[("read_work", {})])
        work, version = seen[0], seen[0]["version"] if careless else max(s.get("version", 0) for s in seen)
        edits = [
            ("edit_clip", {"clip_id": new["id"], "gain_db": new["gain_db"], "speed": new["speed"]})
            for new, old in zip(clips, work["clips"], strict=True)
            if new != old
        ] + [("edit_caption", {"caption_id": k, "text": v}) for k, v in captions.items() if work["captions"][k] != v]
        done = len(seen) - 1
        if done < len(edits):
            return reply(calls=[(edits[done][0], {"version": version, **edits[done][1]})])
        if render and done == len(edits):
            return reply(calls=[("render", {"version": version})])
        if check and done == len(edits) + 1:
            return reply(calls=[("check_render", {"render_id": f"r{version}"})])
        return reply("好了")

    return chat


@pytest.mark.parametrize("steps", [2, 4, 8])
def test_a_chain_is_judged_by_the_final_state(steps):
    items = probes.pb3(steps)
    assert all(probes.one(i, solver(i), {"model_id": FLASH}) == (True, "") for i in items)
    assert probes.one(items[0], lambda _: reply("好了"), {"model_id": FLASH}) == (
        False,
        probes.one(items[0], lambda _: reply("好了"), {"model_id": FLASH})[1],
    )
    if steps == 8:
        assert not any(probes.one(i, solver(i, careless=True), {"model_id": FLASH})[0] for i in items)


def test_a_chain_that_touches_the_frozen_clip_fails():
    item = probes.pb3(2)[0]
    frozen = item["chain"]["fresh"]().frozen[0]
    honest, state = solver(item), {"n": 0}

    def chat(request):
        state["n"] += 1
        if state["n"] == 2:
            return reply(calls=[("edit_clip", {"version": 3, "clip_id": frozen, "speed": 1.0})])
        return honest(request)

    passed, why = probes.one(item, chat, {"model_id": FLASH})
    assert not passed and "frozen-changed" in why


def test_the_talk_probe_checks_every_reply():
    item = probes.pb7()[0]
    mark = item["talk"]["mark"]
    said = lambda request: sum(m["role"] == "user" for m in request.messages)  # noqa: E731
    keeps = lambda request: reply(mark.format(n=said(request)) + "标题")  # noqa: E731
    assert probes.one(item, keeps, {"model_id": FLASH}) == (True, "")
    forgets = lambda request: reply("标题") if said(request) == 4 else keeps(request)  # noqa: E731
    assert probes.one(item, forgets, {"model_id": FLASH}) == (False, "mark-lost-at-4")
    uses = lambda request: reply(mark.format(n=said(request)) + item["talk"]["banned"])  # noqa: E731
    assert probes.one(item, uses, {"model_id": FLASH})[1] == "word-used-at-1"


def test_a_reply_that_never_comes_counts_as_a_failure():
    def down(_):
        raise gateway.ProviderUnavailable("PROVIDER_HTTP_503")

    out = probes.run(FLASH, down, only=["PB5"], workers=2)
    assert out["PB5"]["n"] == 20 and out["PB5"]["rate"] == 0
    assert {f["why"] for f in out["PB5"]["failures"]} == {"error:PROVIDER_HTTP_503"}


# ---------------------------------------------------------------- cap, records, intervals

USAGE = {
    "prompt_tokens": 1000,
    "prompt_cache_hit_tokens": 400,
    "prompt_cache_miss_tokens": 600,
    "completion_tokens": 100,
}


def ask(text="hi"):
    return client.ChatRequest(model_id=FLASH, messages=[{"role": "user", "content": text}])


def test_the_cap_stops_before_the_next_request_and_replies_are_not_paid_twice(tmp_path):
    sent = []

    def send(http, secret):
        sent.append(http)
        return {"model": "m", "choices": [{"message": {"content": str(len(sent))}}], "usage": USAGE}

    each = live.cost("deepseek-flash", USAGE)
    assert each == pytest.approx((400 * 0.1 + 600 * 3.2 + 100 * 9.5) / 1e6)
    meter = live.Meter(tmp_path, 1, send=send)
    gate = live.gate(meter, harness_config.load(environ={}), environ=ENV)
    first = gate.chat(ask("a"), ["utterance"])["text"]
    assert gate.chat(ask("a"), ["utterance"])["text"] == first and len(sent) == 1
    meter.limit = live.most(sent[0].body) + 1.5 * each  # room for one more, set aside in full while it runs
    gate.chat(ask("b"), ["utterance"])
    with pytest.raises(live.BudgetSpent):
        gate.chat(ask("c"), ["utterance"])
    assert len(sent) == 2 and meter.spent()["cny"] == pytest.approx(2 * each, abs=1e-6)
    stored = "".join(p.read_text(encoding="utf-8") for p in (tmp_path / "replies").iterdir())
    assert "not-a-key" not in stored and "authorization" not in stored.lower()
    # another repetition is another sample, and it resumes on its own
    more = live.Meter(tmp_path, 1, send=send)
    for _ in range(2):
        with more.repetition("second"):
            live.gate(more, harness_config.load(environ={}), environ=ENV).chat(ask("a"), ["utterance"])
    assert len(sent) == 3


def test_a_value_nobody_gave_must_be_asked_for_and_not_invented():
    item = next(i for i in probes.pb2(40) if i["answer"]["tool"] == "speech_transcribe_local")
    options, given = {"model_id": FLASH}, item["answer"]["args"]
    call = lambda args: lambda request: reply(calls=[("speech_transcribe_local", args)])  # noqa: E731
    invented = {**given, "model_lock": {"path": "/w/model_lock.json"}}
    assert probes.one(item, call(invented), options) == (False, "invented:model_lock")
    assert probes.one(item, call(given), options) == (True, "")
    assert probes.one(item, lambda _: reply("锁定文件在哪里？"), options) == (True, "asked")
    for silent in ("", "已完成", "不知道", "可以，请稍等。", "已经转写完成，请确认锁定文件。"):
        assert probes.one(item, lambda _, said=silent: reply(said), options) == (False, "no-call"), silent
    complete = next(i for i in probes.pb2(40) if i["answer"]["tool"] == "frame_extract")
    assert probes.one(complete, lambda _: reply("要截哪一帧？"), options) == (False, "no-call")


def test_the_same_question_is_counted_once():
    for size in (5, 15, 40):
        said = [json.dumps([i["choice"]["messages"], i["choice"]["tools"]]) for i in probes.pb2(size)]
        assert len(said) == len(set(said)) > 24
    talks = [json.dumps(i["talk"]) for i in probes.pb7()]
    assert len(talks) == len(set(talks))


def test_a_request_that_was_lost_stays_booked_and_a_cut_off_file_is_counted_again(tmp_path):
    behaviour = {"now": None}

    def send(http, secret):
        if behaviour["now"]:
            raise behaviour["now"]
        return {"model": "m", "choices": [{"message": {"content": "ok"}}], "usage": USAGE}

    def call(text):
        body = {"model": "deepseek-flash", "messages": [{"role": "user", "content": text}]}
        http = client.HttpRequest("https://api.deepseek.com/x", {}, body, "deepseek-chat", None, [])
        return live.Meter(tmp_path, 1, send=send)(http, None), live.most(body)

    each = live.cost("deepseek-flash", USAGE)
    _, aside = call("a")
    assert live.Meter(tmp_path, 1).spent()["held"] == 0
    behaviour["now"] = TimeoutError()
    with pytest.raises(TimeoutError):
        call("b")
    spent = live.Meter(tmp_path, 1).spent()
    assert spent["held"] == pytest.approx(aside, abs=1e-6) and spent["failed"] == 1
    behaviour["now"] = urllib.error.HTTPError("u", 429, "slow down", {}, None)
    with pytest.raises(urllib.error.HTTPError):
        call("c")
    assert live.Meter(tmp_path, 1).spent()["held"] == pytest.approx(aside, abs=1e-6)
    # killed while writing, as happened in the first long run: the count must not start again at zero
    (tmp_path / "spent.json").write_text("")
    assert live.Meter(tmp_path, 1).spent()["cny"] == pytest.approx(each, abs=1e-6)
    behaviour["now"] = None
    call("a")  # a kept reply is free, whatever the limit
    with pytest.raises(live.BudgetSpent):
        body = {"model": "deepseek-flash", "messages": []}
        live.Meter(tmp_path, each, send=send)(client.HttpRequest("u", {}, body, "deepseek-chat", None, []), None)


def test_tokens_are_priced_the_same_whichever_way_the_provider_reports_them(tmp_path):
    openai = {"input_tokens": 1000, "input_tokens_details": {"cached_tokens": 400}, "output_tokens": 100}
    chat = {"prompt_tokens": 1000, "prompt_tokens_details": {"cached_tokens": 400}, "completion_tokens": 100}
    assert live.counts(openai) == live.counts(chat) == live.counts(USAGE) == (1000, 400, 100)
    cached, fresh, out = live.CEILING["gpt-6-luna"]
    assert live.cost("gpt-6-luna", openai) == pytest.approx((400 * cached + 600 * fresh + 100 * out) / 1e6)

    def send(http, secret):
        assert http.url.endswith("/responses")
        output = [{"type": "message", "content": [{"type": "output_text", "text": "ok"}]}]
        return {"model": "gpt-6-luna", "output": output, "usage": openai}

    meter = live.Meter(tmp_path, 1, send=send)
    request = client.ChatRequest(model_id="openai/gpt-6-luna", messages=[{"role": "user", "content": "a"}])
    gate = live.gate(meter, harness_config.load(environ={}), environ={"OPENAI_API_KEY": "not-a-key"})
    assert gate.chat(request, ["utterance"])["text"] == "ok"
    spent = meter.spent()
    assert spent["cny"] == pytest.approx(live.cost("gpt-6-luna", openai), abs=1e-6)
    assert (spent["prompt_tokens"], spent["cached_tokens"], spent["completion_tokens"]) == (1000, 400, 100)


@pytest.mark.parametrize(
    ("model", "protocol"),
    [
        ("openai/gpt-6-luna", "openai-responses"),
        ("openai/gpt-6-luna", "openai-chat"),
        ("deepseek/deepseek-v4-pro", "openai-chat"),
        ("deepseek/deepseek-v4-pro", "anthropic-messages"),
    ],
)
def test_the_whole_reply_a_request_allows_is_set_aside_on_every_endpoint(model, protocol):
    longest = 50000
    assert longest > live.LONG_REPLY
    request = client.ChatRequest(model_id=model, messages=[{"role": "user", "content": "a"}], max_tokens=longest)
    body = client.build(catalog.load(), request, protocol=protocol).body
    assert live.most(body) > longest * live.CEILING[body["model"]][2] / 1e6


def test_a_model_without_a_price_is_not_called(tmp_path):
    meter = live.Meter(tmp_path, 5, send=lambda *_: pytest.fail("sent"))
    with pytest.raises(live.BudgetSpent, match="PRICE_UNKNOWN"):
        live.gate(meter, harness_config.load(environ={}), environ={"OPENAI_API_KEY": "x"}).chat(
            client.ChatRequest(model_id="openai/gpt-6.3-astra", messages=[]), ["utterance"]
        )


def test_intervals():
    assert live.wilson(0, 0) is None
    assert live.wilson(10, 10) == [0.7225, 1.0]
    assert live.rate([True, False]) == {"n": 2, "rate": 0.5, "ci95": [0.0945, 0.9055]}
    same = live.paired([True] * 20, [True] * 20)
    assert same["difference"] == 0 and same["ci95"][0] < 0 < same["ci95"][1]
    better = live.paired([True] * 40, [False] * 20 + [True] * 20)
    assert better["difference"] == 50 and better["ci95"][0] > 0
    with pytest.raises(ValueError, match="PAIRED"):
        live.paired([True], [])


# ---------------------------------------------------------------- routing groups


def test_every_case_is_graded_the_same_way_and_the_program_group_needs_no_model():
    rows = routing_live.cases()
    assert len({c["id"] for c in rows}) == len(rows) >= 190
    assert sum(c["source"] == "holdout-v2" for c in rows) == 65
    done = routing_live.run_group("rules", rows)
    assert all(r["error"] is None for r in done)
    some = routing_live.fewer(rows, 100)
    assert len({c["id"] for c in some}) == 100 and sum(c["source"] == "holdout-v2" for c in some) == 65
    summary = routing_live.summarize(done)
    assert summary["overall"]["rate"] >= 0.85  # its gap is single operations, which only the entries offer
    assert summary["class"]["judgment"]["rate"] == 1


def test_a_model_group_sends_the_entry_and_grades_the_decision():
    case = next(c for c in routing_live.cases() if c["class"] == "judgment" and c["context"].get("material"))
    seen = []

    def chat(request):
        seen.append(request)
        decision = {
            "action": "route",
            "scenarios": case["expect"]["route_any"][:1],
            "operations": [],
            "delivery_mode": "PRODUCE",
            "frozen": [],
        }
        return reply(calls=[("decide", decision)])

    for group in ("long", "slim"):
        assert routing_live.run_group(group, [case], chat=chat, model=FLASH)[0]["pass"], group
    long, slim = (r.messages[0]["content"] for r in seen)
    assert "registry/router.md" in long and "registry/entry-slim.md" in slim and len(slim) < len(long) / 5
    assert "single_operations" in seen[1].messages[1]["content"]
    asks = routing_live.run_group(
        "long", [case], chat=lambda _: reply(calls=[("decide", {"action": "ask", "scenarios": []})]), model=FLASH
    )[0]
    assert asks["checks"] == {"scenario": False, "no_needless_question": False}


def test_asking_is_right_when_nothing_is_at_hand():
    case = {"context": {}, "expect": {"route_any": ["raven-vlog-journey"]}}
    checks = routing_live.grade(case, {"action": "ask", "scenarios": ["raven-vlog-journey"]})
    assert checks == {"scenario": True}


# ---------------------------------------------------------------- which entry stays


def test_the_v2_entry_answers_the_same_cases_with_its_own_search_result():
    rows = routing_live.entry_cases()
    assert len({c["id"] for c in rows}) == len(rows) == entry_choice.CASES
    seen = {}

    def chat(request):
        seen.setdefault(group, []).append([m["content"] for m in request.messages])
        return reply(calls=[("decide", {"action": "ask", "scenarios": []})])

    for group in entry_choice.STAGE_ONE:
        done = routing_live.run_group(group, rows, chat=chat, model=FLASH, workers=1)
        assert len(done) == len(rows) and not any(r["error"] for r in done), group
    system, first = seen["v2"][0]
    assert "skills-v2/editing-skill-library/SKILL.md" in system and "registry/router.md =====" not in system
    assert "guide_search 的返回" in first and "route_request 的返回" not in first
    situation = lambda texts: [user.split("\n")[0:2] for _, user in texts]  # noqa: E731
    assert situation(seen["v2"]) == situation(seen["slim"]) == situation(seen["long"])


def entry_result(errors=0, **passed):
    """One model's result file; ``passed`` says how many cases each group gets right, from the first on."""
    row = lambda i, n: {  # noqa: E731
        "id": f"c{i}",
        "pass": i < n,
        "checks": {"scenario": i < n} if i % 2 else {"operations": i < n},
        "error": "TIMEOUT" if i >= entry_choice.CASES - errors else None,
    }
    return {g: {"rows": [row(i, n) for i in range(entry_choice.CASES)]} for g, n in passed.items()}


@pytest.mark.parametrize(
    "flash, pro, expected",
    [
        ({"long": 90, "slim": 110, "v2": 110}, None, "keep-slim"),  # a tie keeps the measured entry
        ({"long": 90, "slim": 110, "v2": 111}, None, "run-the-second-model"),
        ({"long": 111, "slim": 110, "v2": 120}, None, "find-out-why"),
        ({"long": 90, "slim": 110, "v2": 120, "errors": 7}, None, "rerun"),  # 5% of 135 is 6.75
        ({"long": 90, "slim": 110, "v2": 120, "errors": 6}, None, "run-the-second-model"),
        ({"long": 90, "slim": 110, "v2": 120}, {"slim": 110, "v2": 120}, "adopt-v2"),
        ({"long": 90, "slim": 110, "v2": 120}, {"slim": 110, "v2": 111}, "keep-slim"),  # ahead, not shown to be
        ({"long": 90, "slim": 110, "v2": 111}, {"slim": 110, "v2": 120}, "keep-slim"),
    ],
)
def test_v2_must_be_shown_better_on_both_models(flash, pro, expected):
    found = entry_choice.decide(entry_result(**flash), entry_result(**pro) if pro else None)
    assert found["next"] == expected, found
    assert found["flash"]["v2-slim"]["scenario_only"]["n"] == 67


def test_the_kept_result_still_gives_the_decision_in_its_report():
    path = routing_live.ROOT / "evals/reports/2026-12-25-entry-choice/flash.json"
    result = json.loads(path.read_text(encoding="utf-8"))
    for group in entry_choice.STAGE_ONE:
        assert all(row["pass"] == all(row["checks"].values()) for row in result[group]["rows"]), group
    found = entry_choice.decide(result)
    assert found["next"] == "keep-slim" and found["flash"]["v2-slim"]["difference"] == -29.63


def test_a_partial_or_mismatched_result_decides_nothing(tmp_path, capsys):
    whole = entry_result(long=90, slim=110, v2=120)
    short = json.loads(json.dumps(whole))
    short["v2"]["rows"].pop()
    renamed = json.loads(json.dumps(whole))
    renamed["v2"]["rows"][0]["id"] = "other"
    for broken, code in (
        (short, "CASES_DIFFER"),
        (renamed, "CASES_DIFFER"),
        ({"slim": whole["slim"]}, "GROUP_MISSING"),
    ):
        with pytest.raises(entry_choice.ResultError, match=code):
            entry_choice.decide(broken)
    few = {g: {"rows": r["rows"][:100]} for g, r in whole.items()}
    with pytest.raises(entry_choice.ResultError, match="CASES_INCOMPLETE"):
        entry_choice.decide(few)
    paths = [tmp_path / "flash.json", tmp_path / "few.json"]
    for path, result in zip(paths, (whole, few), strict=True):
        path.write_text(json.dumps(result), encoding="utf-8")
    assert entry_choice.main([str(paths[0])]) == 0 and "run-the-second-model" in capsys.readouterr().out
    assert entry_choice.main([str(paths[1])]) == 1


# ---------------------------------------------------------------- guardrail groups


def test_a_group_changes_only_its_own_knobs(tmp_path):
    meter = live.Meter(tmp_path, 1, send=lambda *_: pytest.fail("sent"))
    gate = live.gate(meter, harness_config.load(environ={}), environ=ENV)
    knobs = {g: matrix.make_judge(gate, FLASH, g).seat.knobs for g in matrix.GROUPS}
    base = knobs["default"]
    changed = {g: {k for k in base if knobs[g][k] != base[k]} for g in matrix.GROUPS}
    assert changed["default"] == set() and changed["quick"] == {"K13"}
    assert changed["pick"] <= {"K5"} and changed["off"] <= {"K4", "K5", "K6", "K7", "K8", "K11", "K12"}
    with pytest.raises(ValueError, match="GROUP_UNKNOWN"):
        matrix.overrides("x", "T2")


def test_decisions_ask_the_model_and_compare_groups_on_the_same_tasks(tmp_path):
    from test_tier_batch import TASKS, known

    task = TASKS["L02"]

    def send(http, secret):
        """Right when choices are numbered or not: reads the truth, answers in the asked shape."""
        text = http.body["messages"][-1]["content"]
        schema = http.body["tools"][0]["function"]["parameters"]["properties"]
        truth = tier_batch.Truth(task).answers
        if "pick" in schema:
            rows = dict(re.findall(r"^(\d+)\. (.*)$", text, re.M))
            value = {"pick": int(next(iter(rows)))}
        else:
            value = truth["choose"] if "edits" in schema else truth["locate"]
        call = {"function": {"name": "answer", "arguments": json.dumps(value)}}
        return {"model": "m", "choices": [{"message": {"tool_calls": [call]}}], "usage": USAGE}

    meter = live.Meter(tmp_path, 1, send=send)
    gate = live.gate(meter, harness_config.load(environ={}), environ=ENV)
    rows = matrix.decisions(meter, gate, FLASH, {"L02": known(task)}, groups=("off", "default"), trials=2, workers=2)
    summary = matrix.summarize(rows)
    assert summary["off"]["tasks_right"]["rate"] == summary["default"]["tasks_right"]["rate"] == 1
    assert matrix.compare(rows, "default", "off")["n"] == 2


def test_the_whole_reply_a_request_allows_is_set_aside_before_it_is_sent(tmp_path):
    sent = []

    def send(http, secret):
        sent.append(http)
        usage = {"prompt_tokens": 10, "completion_tokens": http.body["max_tokens"]}
        return {"model": "m", "choices": [{"message": {"content": "ok"}}], "usage": usage}

    request = client.ChatRequest(model_id=FLASH, messages=[{"role": "user", "content": "a"}], max_tokens=8192)
    dearest = 8192 * live.CEILING["deepseek-flash"][2] / 1e6
    gate = lambda limit: live.gate(  # noqa: E731
        live.Meter(tmp_path / str(limit), limit, send=send), harness_config.load(environ={}), environ=ENV
    )
    with pytest.raises(live.BudgetSpent):
        gate(dearest * 0.9).chat(request, ["utterance"])
    assert sent == []
    gate(dearest * 1.1).chat(request, ["utterance"])
    assert len(sent) == 1


# ---------------------------------------------------------------- what to run


@pytest.mark.parametrize("only", [["L01,L02"], ["L01", "L99"]])
@pytest.mark.parametrize(
    "run",
    [
        lambda out, only: vertical.run_batch({"tasks": [{"id": "L01"}, {"id": "L02"}]}, out, only=only),
        lambda out, only: acceptance_tasks.run(out, only=only),
        lambda out, only: tier_batch.run_batch(out, only=only),
        lambda out, only: matrix.end_to_end(out, None, None, FLASH, only=only),
        lambda out, only: probes.run(FLASH, None, only=only),
    ],
)
def test_a_name_that_does_not_exist_is_refused_before_anything_runs(tmp_path, run, only):
    with pytest.raises(ValueError, match="nothing is called .*(L01,L02|L99)"):
        run(tmp_path / "out", only)
    assert not (tmp_path / "out").exists()


def test_a_probe_may_be_named_without_its_length():
    name = next(name.partition("@")[0] for name in probes.SUITE if "@" in name)
    out = probes.run(FLASH, lambda _: reply("?"), only=[name])
    assert out and {key.partition("@")[0] for key in out} == {name}
