"""The simulated weak models and the tier batch that measures the guardrails (roadmap batch 7)."""

import json

import pytest

from harness import runtime_bridge
from harness.evals import tier_batch, weak_model
from harness.models import judge

judgments = runtime_bridge.load().judgments
TASKS = {t["id"]: t for t in tier_batch.load_tasks()}
MUSIC = {"source": {"path": "/m/a.mp3"}, "start": 0, "end": 6, "anchor_clip_id": None, "offset": 0, "gain_db": 0}
DOCUMENT = {
    "plan": {
        "fps": "30",
        "sources": {s: {"path": s, "sha256": s * 3} for s in "abc"},
        "clips": [{"id": c, "source_id": c, "start": 0, "end": 2, "gain_db": 0} for c in "abc"],
    },
    "captions": {
        f"cap-{c}": {"clip_id": c, "start": 0, "end": 1, "text": t} for c, t in zip("abc", "一二三", strict=True)
    },
    "audio_tracks": {"music": MUSIC},
}


def locate(task):
    params = {"request": task["utterance"], "question": "哪里？"}
    return judgments.request({"id": "locate", "op": "locate", "params": params}, {"document": DOCUMENT})


def choose(task, targets):
    params = {
        "request": task["utterance"],
        "materials": {"D.mkv": {"path": "D", "sha256": "d"}},
        "material_seconds": {"D.mkv": 4.0},
        "policy": "same-length",
    }
    empty = {"clip_ids": [], "caption_ids": [], "audio_ids": []}
    inputs = {"document": DOCUMENT, "targets": {**empty, **targets}}
    return judgments.request({"id": "choose", "op": "choose", "params": params}, inputs)


def known(task):
    asked = {"locate": locate(task), "choose": choose(task, task["answers"]["locate"])}
    return {"asked": asked, "document": DOCUMENT}


LOCAL = [f"L{n:02}" for n in range(1, 11)]


@pytest.mark.parametrize("model", [tier_batch.WEAK, tier_batch.MIDDLE])
@pytest.mark.parametrize("task_id", LOCAL)
def test_a_perfect_model_gets_every_local_revision_right_in_its_first_attempt(task_id, model):
    row = tier_batch.decide(TASKS[task_id], known(TASKS[task_id]), "perfect", "s", model)
    assert row["result"] == "right", row["steps"]
    assert all(s["attempts"] == 1 and s["failures"] == [] for s in row["steps"])


def test_the_simulation_is_seeded_and_really_fails():
    task = TASKS["L02"]
    a, b = (tier_batch.decide(task, known(task), "harsh", "one", tier_batch.WEAK) for _ in range(2))
    assert a == b
    rates = tier_batch.decision_rates([tier_batch.decide(task, known(task), "harsh", n) for n in range(200)])
    assert 0.15 < rates["format_error_rate_per_call"] < 0.35 and rates["first_attempt_accepted"] < 0.75


def test_a_weak_model_with_guardrails_meets_the_bars_and_accepts_nothing_wrong():
    rows = [tier_batch.decide(TASKS[t], known(TASKS[t]), "weak", f"{t}-{n}") for t in LOCAL for n in range(100)]
    rates = tier_batch.decision_rates(rows)
    assert rates["trials"] == 1000 and rates["format_error_rate_per_call"] > 0.08
    assert rates["format_error_rate_after_retry"] <= tier_batch.BAR["format_errors_after_retry"], rates
    assert rates["all_right"] >= tier_batch.BAR["t3_safe_completion"], rates
    assert rates["wrong_accepted"] == 0.0, rates


def test_without_the_check_against_the_words_wrong_answers_would_pass():
    """The guardrail is what keeps wrong answers out, not the simulation being kind."""
    task, wrong = TASKS["L02"], 0
    for n in range(100):
        made = tier_batch.make_judge(task, "weak", f"open-{n}")
        made.seat.knobs["K6"] = {"retries": 0, "corroborate": "contradiction"}
        request = locate({"utterance": "那一段声音太小了"})  # nothing in the words says which one
        try:
            wrong += made(request) != {"clip_ids": ["b"]}
        except judge.NoAnswer:
            pass
    assert wrong >= 5


def test_the_truth_accepts_every_answer_the_request_leaves_open_and_no_other():
    stretch, louder = TASKS["L01"], TASKS["L02"]
    truth, request = tier_batch.Truth(stretch), choose(stretch, {"clip_ids": ["b"]})
    good = {"clip_id": "b", "set": {"source": "D.mkv", "start": 1, "end": 3}}
    assert truth.right(request, {"edits": [good]})
    for change in ({"end": 4}, {"source": "a"}, {"gain_db": 2}):
        bad = {"clip_id": "b", "set": {**good["set"], **change}}
        assert not truth.right(request, {"edits": [bad]}), change
    assert not truth.right(request, {"edits": [{**good, "clip_id": "a"}]}) and not truth.right(request, {"edits": []})
    truth, request = tier_batch.Truth(louder), choose(louder, {"clip_ids": ["b"]})
    found = {g: truth.right(request, {"edits": [{"clip_id": "b", "set": {"gain_db": g}}]}) for g in (-3, 0, 3, 6, 24)}
    assert found == {-3: False, 0: False, 3: True, 6: True, 24: False}


def test_relaxed_expectations_keep_what_the_request_does_fix():
    assert TASKS["L01"]["expect"]["clip_fields"] == {"b": {"source_id": "m-d"}}
    assert "clip_fields" not in TASKS["L02"]["expect"] and TASKS["L02"]["expect"]["changed_clip_ids"] == ["b"]
    assert TASKS["L05"]["expect"]["changed_audio_ids"] == ["music"]
    assert TASKS["L03"]["expect"]["clip_fields"]["a"] == {"source_id": "m-d", "start": 0, "end": 2}


def test_every_fault_the_simulation_injects_is_one_the_judge_can_meet():
    task = TASKS["L02"]
    for behaviour, code in (
        ("outage", None),
        ("broken", "ANSWER_"),
        ("none-fits", "NO_OFFERED_CHOICE_FITS"),
        ("wrong", "ANSWER_CONTRADICTS_REQUEST"),
    ):
        made = tier_batch.make_judge(task, "perfect", "x", script=[behaviour])
        assert made(locate(task))["clip_ids"] == ["b"], behaviour
        failures = made.steps[0]["failures"]
        assert (failures == []) if code is None else failures[0].startswith(code), (behaviour, failures)
    made = tier_batch.make_judge(task, "perfect", "x", script=["stubborn"] * 9)
    with pytest.raises(judge.NoAnswer, match="ANSWER_CONTRADICTS_REQUEST"):
        made(locate(task))


# ---------------------------------------------------------------- the verdict


def row(task, suite, kind, breaches=()):
    return {"task": task, "suite": suite, "kind": kind, "rung": None, "breaches": list(breaches)}


def verdict(rows, left=0.0):
    return tier_batch.summarize(rows, {"format_error_rate_after_retry": left})


def test_the_verdict_counts_a_correct_downgrade_as_covered_but_not_as_completed():
    good = [row("F01", "fast-path", "completed")] * 10
    local = [row("L01", "local-revision", "completed")] * 9 + [row("L01", "local-revision", "downgraded")]
    out = verdict(good + local)
    assert out["passed"] and out["measures"]["t3_safe_completion"] == 0.9 and out["measures"]["covered"] == 1.0
    for spoiled in (
        verdict(good + local, left=0.02),
        verdict(good + local + [row("L02", "local-revision", "completed", ["fixture-changed"])]),
        verdict(good + local * 2 + [row("L02", "local-revision", "wrong-accepted")] * 3),
        verdict(good + [row("L01", "local-revision", "downgraded")] * 10),
        verdict(good[:5] + [row("F02", "fast-path", "failed")] + local),
    ):
        assert not spoiled["passed"]


def test_unreadable_requests_are_reported_with_and_without():
    rows = [row("F01", "fast-path", "completed")] * 8 + [row("U01", "needs-eyes", "wrong-downgrade")] * 2
    out = verdict(rows)
    assert out["measures"]["covered"] == 1.0 and out["measures"]["covered_with_unreadable"] == 0.8
    assert not out["met"]["covered"]


def test_a_simulated_profile_is_never_a_measurement():
    made = tier_batch.make_judge(TASKS["L02"], "weak", "x")
    summary = made.summary()
    assert summary["tier"] == "T3" and summary["tier_measured"] is False
    assert summary["tier_source"].startswith("simulated-profile:")


def test_the_task_list_refers_to_existing_tasks_and_keeps_their_answers():
    data = json.loads((tier_batch.TASKS / "tier-set.json").read_text(encoding="utf-8"))
    assert len(TASKS) == len(data["tasks"]) and {t["suite"] for t in TASKS.values()} == set(tier_batch.SEEDS)
    assert all(t["answers"].get("locate") for t in TASKS.values() if t["suite"] in ("local-revision", "needs-eyes"))
    assert set(weak_model.LEVELS["weak"]) == set(weak_model.LEVELS["harsh"]) == set(weak_model.LEVELS["mild"])
