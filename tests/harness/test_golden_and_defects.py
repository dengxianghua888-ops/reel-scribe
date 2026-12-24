"""Batch 5: numeric golden baselines and the defect-calibration summary.

The comparison and summary tests need nothing installed. The media tests build the synthetic fixtures
and need FFmpeg, numpy and Pillow; the routing-harness CI job has none of them and skips them, the
acceptance CI jobs run them. Numbers from synthetic inputs say the program did not move; they say
nothing about how a real edit looks or sounds.
"""

import copy
import importlib.util
import json
import os
import shutil

import pytest

from harness.evals import defects, golden

FFMPEG = os.environ.get("EDITING_FFMPEG") or shutil.which("ffmpeg")
MISSING = [m for m in ("numpy", "PIL") if importlib.util.find_spec(m) is None]
needs_media = pytest.mark.skipif(
    not FFMPEG or bool(MISSING), reason="needs FFmpeg, numpy and Pillow (the acceptance CI jobs install them)"
)


def measurement():
    return {
        "schema": golden.SCHEMA,
        "environment": {"ffmpeg": "test"},
        "font_sha256": "f" * 64,
        "cases": {
            "render-clock": {
                "plan_total_frames": 190,
                "plan_clip_frames": [[0, 49], [49, 101]],
                "video_frames_decoded": 190,
                "video_duration": 7.6,
                "video_start_time": 0.0,
                "audio_start_time": 0.0,
                "audio_duration": 7.6,
                "audio_samples_decoded": 365568,
                "audio_end_minus_video_end": 0.0,
            },
            "render-colour": {
                "clip_median_delta_e2000": [0.12, 0.33],
                "clip_mean_yuv_shift": [[0.1, 0.1, 0.1], [0.2, 0.2, 0.2]],
            },
            "lut-readback": {
                "source_patch_delta_e2000": [0.5, 0.2],
                "readback_median_delta_e2000": [0.54],
                "readback_p95_delta_e2000": [1.18],
            },
            "caption-layout": {"short-cjk": {"bbox": [115, 152, 204, 167], "lines": 1, "alpha_coverage": 840.0}},
        },
    }


def failed_metrics(changed, base=None):
    base = base or golden.baseline_from(measurement())
    return sorted(r["metric"] for r in golden.compare(changed, base) if r["status"] != "passed")


def test_baseline_round_trips_and_carries_the_tolerances_it_is_compared_under():
    base = golden.baseline_from(measurement())
    assert failed_metrics(measurement(), base) == []
    assert base["cases"]["render-clock"]["video_frames_decoded"]["tolerance"] == ["exact", 0]
    assert base["cases"]["caption-layout"]["short-cjk"]["lines"]["tolerance"] == ["exact", 0]


@pytest.mark.parametrize(
    "case,path,value,metric",
    [
        ("render-clock", ["video_frames_decoded"], 191, "video_frames_decoded"),
        ("render-clock", ["plan_clip_frames"], [[0, 49], [49, 102]], "plan_clip_frames"),
        ("render-clock", ["video_duration"], 7.602, "video_duration"),
        ("render-clock", ["audio_samples_decoded"], 365568 + 1100, "audio_samples_decoded"),
        ("render-colour", ["clip_median_delta_e2000"], [0.12, 0.64], "clip_median_delta_e2000"),
        ("render-colour", ["clip_mean_yuv_shift"], [[0.1, 0.1, 0.1], [2.0, 0.2, 0.2]], "clip_mean_yuv_shift"),
        ("lut-readback", ["readback_p95_delta_e2000"], [1.6], "readback_p95_delta_e2000"),
        ("caption-layout", ["short-cjk", "bbox"], [115, 152, 207, 167], "short-cjk.bbox"),
        ("caption-layout", ["short-cjk", "lines"], 2, "short-cjk.lines"),
        ("caption-layout", ["short-cjk", "alpha_coverage"], 840.0 * 1.04, "short-cjk.alpha_coverage"),
    ],
)
def test_each_statistic_fails_outside_its_tolerance(case, path, value, metric):
    changed = measurement()
    target = changed["cases"][case]
    for key in path[:-1]:
        target = target[key]
    target[path[-1]] = value
    assert failed_metrics(changed) == [metric]


def test_small_moves_inside_tolerance_pass_and_shape_changes_fail():
    changed = measurement()
    changed["cases"]["render-clock"]["video_duration"] = 7.6009
    changed["cases"]["caption-layout"]["short-cjk"]["bbox"] = [116, 151, 205, 168]
    changed["cases"]["caption-layout"]["short-cjk"]["alpha_coverage"] = 840.0 * 1.02
    assert failed_metrics(changed) == []
    changed["cases"]["lut-readback"]["readback_median_delta_e2000"] = [0.54, 0.36]
    assert failed_metrics(changed) == ["readback_median_delta_e2000"]


def test_a_different_font_or_a_missing_case_is_reported():
    changed = measurement()
    changed["font_sha256"] = "0" * 64
    del changed["cases"]["lut-readback"]
    rows = golden.compare(changed, golden.baseline_from(measurement()))
    assert any(r["metric"] == "font_sha256" and r["status"] == "failed" for r in rows)
    assert any(r["case"] == "lut-readback" and r["status"] == "not_run" for r in rows)


def test_stored_baseline_covers_every_case_with_the_module_tolerances():
    base = golden.load_baseline()
    assert base["schema"] == golden.SCHEMA and set(base["cases"]) == set(golden.CASES)
    assert base["recorded_with"]["ffmpeg"].startswith("ffmpeg version 6.1")
    for case, metrics in base["cases"].items():
        specs = metrics.values() if case != "caption-layout" else [s for m in metrics.values() for s in m.values()]
        names = metrics if case != "caption-layout" else {k for m in metrics.values() for k in m}
        assert set(names) == set(golden.TOLERANCE[case])
        for spec in specs:
            assert spec["tolerance"][0] in ("exact", "abs", "rel")
    assert set(base["cases"]["caption-layout"]) == {name for name, _, _ in golden.CAPTIONS}
    assert base["cases"]["caption-layout"]["cjk-breaks"]["lines"]["value"] == 2


# ---------------------------------------------------------------- calibration summary


def record(n, *, missed=(), clean=()):
    return {
        "sample": n,
        "clips": 4,
        "clean": {"render": list(clean), "video-reencode": [], "audio-reencode": []},
        "defects": {c: {"detected": c not in missed} for c in defects.CLASSES},
    }


def test_summary_meets_the_release_condition_only_when_every_class_and_check_does():
    summary = defects.summarize([record(n) for n in range(20)])
    assert summary["release_condition_met"] and summary["observation_only"] == []
    assert all(d["rate"] == 1.0 for d in summary["detection"].values())


def test_weak_class_and_noisy_check_are_turned_down_to_observation():
    records = [record(n, missed=("cut-click",) if n < 2 else ()) for n in range(20)]  # 90 %
    records[3]["clean"]["render"] = ["a5.av-offset"]
    records[4]["clean"]["video-reencode"] = ["a5.av-offset"]  # 2 of 60 clean samples, 3.3 %
    summary = defects.summarize(records)
    assert summary["weak_classes"] == ["cut-click"] and summary["noisy_checks"] == ["a5.av-offset"]
    assert summary["observation_only"] == ["a5.av-offset", "a5.cut-clicks"]
    assert not summary["release_condition_met"]


def test_an_errored_sample_is_reported_and_blocks_release():
    summary = defects.summarize([record(0), {"sample": 1, "error": "RuntimeError: render failed"}])
    assert summary["errored_samples"] == [{"sample": 1, "error": "RuntimeError: render failed"}]
    assert summary["detection"]["flash-frame"]["injected"] == 1
    assert not summary["release_condition_met"]


# ---------------------------------------------------------------- media


@needs_media
def test_golden_measurement_matches_the_stored_baseline(tmp_path):
    pytest.importorskip("numpy")
    pytest.importorskip("PIL")
    measured = golden.measure(tmp_path / "golden", log=lambda line: None)
    rows = golden.compare(measured, golden.load_baseline())
    assert [r for r in rows if r["status"] != "passed"] == []


@needs_media
def test_one_calibration_sample_detects_its_defects_and_leaves_clean_copies_unflagged(tmp_path):
    pytest.importorskip("numpy")
    pytest.importorskip("PIL")
    from harness import runtime_bridge
    from harness.evals import a5_fixture

    fixture = a5_fixture.build(tmp_path / "fixture", runtime_bridge.tools())["folder"]
    classes = ("caption-overlap", "loudness", "black-frame", "colour-cast")
    result = defects.measure_sample(tmp_path, fixture, 0, 11, classes)
    assert {c: result["defects"][c]["detected"] for c in classes} == {c: True for c in classes}
    assert result["clean"] == {"render": [], "video-reencode": [], "audio-reencode": []}
    assert json.loads(json.dumps(copy.deepcopy(result)))  # plain JSON record
