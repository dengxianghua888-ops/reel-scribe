"""Capability availability from the runtime dependency inventory (roadmap batch 1.4)."""

from harness.evals.materials import archetype
from harness.intent import availability, task_spec

BLOCKED = "DEPENDENCY_BLOCKED"
OK = "DECLARED_DEPENDENCIES_PRESENT_NOT_EXECUTED"
DIAG = {
    "schema": "editing-install-diagnostics/1",
    "atomic": {
        "speech-transcribe-local": {
            "status": BLOCKED,
            "recovery": [
                "Run this command with the same Python interpreter used by the target runtime.",
                "Bind a current ASR environment lock with path and SHA-256.",
            ],
        },
        "transcript-import": {"status": OK, "recovery": []},
        "frame-extract": {"status": BLOCKED, "recovery": ["Install ffmpeg."]},
        "tts-macos": {"status": BLOCKED, "recovery": ["Run on macOS with `say`."]},
    },
    "complex": {
        "raven-speech-edit": {
            "status": "CONDITIONAL_DEPENDENCIES_UNKNOWN",
            "atomic_dependencies": ["speech-transcribe-local", "transcript-import"],
            "atomic_statuses": {"speech-transcribe-local": BLOCKED, "transcript-import": OK},
        },
        "raven-only-tts": {
            "status": "CONDITIONAL_DEPENDENCIES_UNKNOWN",
            "atomic_dependencies": ["tts-macos"],
            "atomic_statuses": {"tts-macos": BLOCKED},
        },
    },
}


def test_summary_separates_unavailable_from_degraded():
    a = availability.from_diagnostics(DIAG)
    assert a["unavailable"] == ["frame-extract", "raven-only-tts", "speech-transcribe-local", "tts-macos"]
    assert a["degraded"] == {"raven-speech-edit": ["speech-transcribe-local"]}
    # the generic "same interpreter" line is dropped when a specific step exists
    assert a["recovery"]["speech-transcribe-local"] == ["Bind a current ASR environment lock with path and SHA-256."]
    assert a["recovery"]["raven-speech-edit"] == a["recovery"]["speech-transcribe-local"]


def test_degraded_scenario_is_listed_not_down_weighted():
    a = availability.from_diagnostics(DIAG)
    spec = task_spec.compile_spec("把这段口播里的口误和重复删掉", brief=archetype("talking"), availability=a)
    assert spec["scenario"] == "raven-speech-edit"
    gap = spec["capability_gaps"][0]
    assert gap["reason"] == "dependency-degraded" and gap["blocked"] == ["speech-transcribe-local"]


def test_blocked_operation_is_reported_with_recovery():
    a = availability.from_diagnostics(DIAG)
    spec = task_spec.compile_spec("截一下01:20那一帧", brief=archetype("generic-video"), availability=a)
    assert spec["routing"]["decision"] == "fast_path"
    assert spec["capability_gaps"] == [
        {
            "id": "frame-extract",
            "reason": "capability-unavailable",
            "blocked": ["frame-extract"],
            "recovery": ["Install ffmpeg."],
            "alternatives": [],
        }
    ]


def test_plain_unavailable_list_still_works_and_offers_alternatives():
    spec = task_spec.compile_spec(
        "把这段口播里的口误和重复删掉", brief=archetype("talking"), unavailable=("raven-speech-edit",)
    )
    gap = next(g for g in spec["capability_gaps"] if g["id"] == "raven-speech-edit")
    assert gap["reason"] == "capability-unavailable" and "raven-speech-edit" not in gap["alternatives"]


def test_real_inventory_has_the_expected_shape():
    a = availability.diagnose()
    assert a["source"] == "editing-install-diagnostics/1"
    assert set(a) == {"schema", "source", "unavailable", "degraded", "recovery"}
    assert all(isinstance(v, list) for v in a["degraded"].values())


def test_blocked_atomic_offers_only_true_fallbacks():
    a = availability.from_diagnostics(DIAG)
    rows = [
        {"kind": "atomic", "target": "speech-transcribe-local", "candidates": []},
        {"kind": "atomic", "target": "frame-extract", "candidates": []},
    ]
    got = {g["id"]: g["alternatives"] for g in availability.gaps(rows, a, alternatives=["raven-speech-edit"])}
    assert got == {"speech-transcribe-local": ["transcript-import"], "frame-extract": []}
