"""Tiers, knobs, project settings and the egress policy (roadmap batch 7, M6.1 and M6.9)."""

import copy
import json

import pytest

from harness import config as harness_config
from harness.models import catalog, egress, tiers

DOC = catalog.load()


def write(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False), encoding="utf-8")
    return path


def profile(model, probes, **extra):
    return {
        "schema": "model-profile/1",
        "model": model,
        "measured_on": "2026-12-20",
        "simulated": False,
        "probes": {k: {"rate": v, "n": 40} for k, v in probes.items()},
        **extra,
    }


# ---------------------------------------------------------------- the config file


def test_every_knob_has_the_same_fields_in_every_tier_and_active_ones_name_their_code():
    config = tiers.load()
    assert set(config["knobs"]) == set(tiers.KNOBS)
    for key, row in config["knobs"].items():
        assert set(row["T1"]) == set(row["T2"]) == set(row["T3"]), key
        if row["status"] == "active":
            assert (tiers.ROOT / row["code"].split(":")[0]).is_file(), key
        else:
            assert row["code"] is None and row["note"], key


@pytest.mark.parametrize(
    "change, code",
    [
        (lambda d: d["knobs"].pop("K7"), "TIERS_KNOBS_INCOMPLETE"),
        (lambda d: d["knobs"]["K4"]["T3"].update(mode="telepathy"), "KNOB_VALUE_INVALID:K4.mode@T3"),
        (lambda d: d["knobs"]["K6"]["T1"].update(retries=-1), "KNOB_VALUE_INVALID:K6.retries@T1"),
        (lambda d: d["knobs"]["K5"]["T1"].clear(), "KNOB_FIELDS_DIFFER_BY_TIER:K5"),
        (lambda d: d["knobs"]["K9"].update(code=None), "KNOB_STATUS_NEEDS_CODE:K9"),
        (lambda d: d["ladder"].reverse(), "LADDER_INVALID"),
        (lambda d: d["probe_rules"].pop(), "PROBE_RULES_INVALID"),
        (lambda d: d.update(unknown_model_tier="T4"), "TIERS_UNKNOWN_MODEL_TIER_INVALID"),
        (lambda d: d["tightened_by_failure"].append("K99"), "TIGHTENED_KNOB_UNKNOWN"),
    ],
)
def test_a_broken_tier_file_is_refused(change, code):
    doc = copy.deepcopy(tiers.load())
    change(doc)
    with pytest.raises(tiers.TierError, match=code.split(":")[0]) as caught:
        tiers.validate(doc)
    assert code in str(caught.value)


# ---------------------------------------------------------------- which tier


def test_probe_thresholds_pick_the_highest_tier_and_an_unmeasured_probe_never_counts():
    strong = {"PB2@40": 0.93, "PB3@8": 0.85, "PB4": 0.95, "PB6": 0.8}
    assert tiers.tier_from_probes({k: {"rate": v} for k, v in strong.items()}) == "T1"
    strong.pop("PB6")
    assert tiers.tier_from_probes({k: {"rate": v} for k, v in strong.items()}) == "T3"
    middle = {"PB2@15": 0.85, "PB3@4": 0.7, "PB4": 0.8}
    assert tiers.tier_from_probes({k: {"rate": v} for k, v in middle.items()}) == "T2"
    assert tiers.tier_from_probes({}) == "T3"


def test_without_a_profile_the_catalog_prior_applies_and_an_unknown_model_starts_at_t2(tmp_path):
    known = tiers.tier_of("deepseek/deepseek-v4-pro", doc=DOC, directory=tmp_path)
    assert (known["tier"], known["source"], known["measured"]) == ("T2", "catalog-prior", False)
    unknown = tiers.tier_of("nobody/new-model", doc=DOC, directory=tmp_path)
    assert (unknown["tier"], unknown["source"], unknown["measured"]) == ("T2", "default-for-unknown-model", False)


def test_the_newest_measured_profile_wins_and_a_simulated_one_never_counts(tmp_path):
    model = "deepseek/deepseek-v4-pro"
    old = profile(model, {"PB2@15": 0.9, "PB3@4": 0.9, "PB4": 0.9}, measured_on="2026-12-01")
    new = profile(model, {"PB4": 0.3}, pick_accuracy=0.62, knob_overrides={"K6": {"retries": 1}})
    write(tmp_path / "deepseek" / "deepseek-v4-pro@2026-12-01.json", old)
    write(tmp_path / "deepseek" / "deepseek-v4-pro@2026-12-20.json", new)
    write(
        tmp_path / "deepseek" / "deepseek-v4-pro@2026-12-21.json",
        profile(model, {"PB2@40": 1, "PB3@8": 1, "PB4": 1, "PB6": 1}, measured_on="2026-12-21", simulated=True),
    )
    row = tiers.tier_of(model, doc=DOC, directory=tmp_path)
    assert (row["tier"], row["source"], row["measured"]) == ("T3", "profile:2026-12-20", True)
    assert row["pick_accuracy"] == 0.62
    assert tiers.knobs_for(row["tier"], row["overrides"])["K6"]["retries"] == 1


@pytest.mark.parametrize(
    "change, code",
    [
        (lambda d: d.pop("simulated"), "MODEL_PROFILE_MUST_SAY_SIMULATED"),
        (lambda d: d["probes"]["PB4"].update(rate=1.2), "MODEL_PROFILE_PROBE_INVALID:PB4"),
        (lambda d: d["probes"]["PB4"].update(n=0), "MODEL_PROFILE_PROBE_INVALID:PB4"),
        (lambda d: d.pop("measured_on"), "MODEL_PROFILE_INVALID"),
    ],
)
def test_a_broken_profile_is_refused(change, code):
    doc = profile("a/b", {"PB4": 0.9})
    change(doc)
    with pytest.raises(tiers.TierError) as caught:
        tiers.validate_profile(doc)
    assert str(caught.value) == code


# ---------------------------------------------------------------- knobs


def test_tightening_moves_only_the_listed_knobs_one_tier_down():
    before = tiers.knobs_for("T1")
    after, lower = tiers.tighten(before, "T1")
    changed = {k for k in tiers.KNOBS if before[k] != after[k]}
    assert lower == "T2" and changed == {"K4", "K7", "K8"}  # K5 is free in T1 and T2 alike
    again, lowest = tiers.tighten(after, lower)
    assert lowest == "T3" and again["K5"] == {"edits": "candidates"}
    assert again["K10"] == before["K10"] and again["K6"] == before["K6"]
    assert tiers.tighten(again, "T3") == (again, "T3")
    assert tiers.knobs_for("T1") == before, "the loaded config must not change"


def test_overrides_are_checked_like_the_file():
    with pytest.raises(tiers.TierError, match="KNOB_OVERRIDE_UNKNOWN"):
        tiers.knobs_for("T2", {"K6": {"patience": 3}})
    with pytest.raises(tiers.TierError, match="KNOB_VALUE_INVALID:K6.retries"):
        tiers.knobs_for("T2", {"K6": {"retries": "2"}})


def test_only_listed_templates_may_end_in_a_finished_work_for_a_weak_model():
    weak, strong = tiers.knobs_for("T3"), tiers.knobs_for("T1")
    for template in ("fast-path/timeline-patch", "speech-cleanup", "local-revision"):
        assert tiers.allows_final(template, weak), template
    for template in ("highlights", "captions", "speech-cleanup-2", "local-revision/other"):
        assert not tiers.allows_final(template, weak), template
        assert tiers.allows_final(template, strong), template


# ---------------------------------------------------------------- settings and egress


def test_settings_default_to_the_cautious_side_and_refuse_unknown_fields(tmp_path):
    assert harness_config.load(environ={}) == harness_config.DEFAULTS
    path = write(tmp_path / "c.json", {"schema": "harness-config/1", "local_only": True})
    loaded = harness_config.load(environ={harness_config.ENV: str(path)})
    assert loaded["local_only"] is True and loaded["slim_entry"] is False and loaded["models"] == {}
    for bad, code in (
        ({"api_key": "x"}, "FIELD_UNKNOWN:api_key"),
        ({"local_only": "yes"}, "BOOLEAN_REQUIRED:local_only"),
        ({"allow": {"secrets": ["deepseek"]}}, "DATA_CLASS_UNKNOWN:allow"),
        ({"deny": {"frames": "openai"}}, "PROVIDERS_REQUIRED:deny"),
        ({"models": {"backup": []}}, "MODELS_INVALID"),
    ):
        with pytest.raises(harness_config.ConfigError, match=code):
            harness_config.validate({"schema": "harness-config/1", **bad})


def test_no_key_can_be_kept_in_the_settings_file():
    assert not any("key" in name or "secret" in name or "token" in name for name in harness_config.DEFAULTS)


def test_the_catalog_policy_decides_what_may_leave_and_the_user_can_open_or_close_a_class():
    provider = catalog.provider(DOC, "deepseek")
    base = harness_config.load(environ={})
    assert egress.denied_classes(provider, ["utterance", "transcript"], base) == []
    assert egress.denied_classes(provider, ["utterance", "frames"], base) == ["frames"]
    opened = {**base, "allow": {"frames": ["deepseek"]}}
    assert egress.denied_classes(provider, ["frames"], opened) == []
    closed = {**opened, "deny": {"frames": ["deepseek"], "transcript": ["deepseek"]}}
    assert egress.denied_classes(provider, ["frames", "transcript", "utterance"], closed) == ["frames", "transcript"]
    with pytest.raises(egress.EgressDenied, match="EGRESS_DENIED:deepseek:transcript:data-policy"):
        egress.require(provider, ["transcript"], closed)
    with pytest.raises(egress.EgressDenied, match="DATA_CLASS_UNKNOWN"):
        egress.denied_classes(provider, ["gossip"], base)


def test_local_only_admits_only_this_machine_whatever_else_is_opened():
    settings = {**harness_config.load(environ={}), "local_only": True, "allow": {"utterance": ["deepseek"]}}
    for provider in DOC["providers"]:
        denied = egress.denied_classes(provider, ["utterance"], settings)
        assert denied == ([] if provider["id"] == "local" else ["utterance"]), provider["id"]
    with pytest.raises(egress.EgressDenied, match="local-only"):
        egress.require(catalog.provider(DOC, "openai"), ["utterance"], settings)


def test_the_ledger_counts_classes_and_keeps_no_content():
    ledger = egress.Ledger()
    remote, local = catalog.provider(DOC, "deepseek"), catalog.provider(DOC, "local")
    ledger.sent(remote, ["utterance", "transcript"])
    ledger.sent(remote, ["utterance"])
    ledger.sent(local, ["utterance"])
    assert ledger.rows() == [
        {"provider": "deepseek", "local": False, "calls": 2, "classes": {"transcript": 1, "utterance": 2}},
        {"provider": "local", "local": True, "calls": 1, "classes": {"utterance": 1}},
    ]
