"""Model tiers and the knobs each tier turns on (``registry/harness-tiers.json``).

A tier is where a run starts, not a verdict: it comes from a measured ``model-profile/1`` when one
exists, else from the catalog's prior, else T2, and the report says which. Invariants (frozen
objects, read-back, one versioned write, no unverified claim) are code for every tier and are not
knobs. ``tighten`` moves single knobs one tier down after a failed check, for that step only.
"""

import copy
import json
from pathlib import Path

from harness.models import catalog, client

ROOT = Path(__file__).resolve().parents[2]
CONFIG_PATH = ROOT / "registry" / "harness-tiers.json"
PROFILE_DIR = ROOT / "evals" / "model-profiles"
SCHEMA = "harness-tiers/1"
PROFILE_SCHEMA = "model-profile/1"
TIERS = ("T1", "T2", "T3")
KNOBS = tuple(f"K{i}" for i in range(1, 14))
RUNGS = ("final", "candidate", "editable-plan", "text-plan", "analysis")
CHOICES = {
    ("K4", "mode"): ("tool", "strict", "json-text"),
    ("K5", "edits"): ("free", "candidates"),
    ("K6", "corroborate"): ("contradiction", "target", "required"),
    ("K7", "context"): ("full", "core", "slot"),
    ("K8", "hints"): ("none", "checklist", "steps"),
    ("K9", "escalate_to"): (None, "T1", "T2"),
    ("K10", "final"): ("all", "t3_safe"),
    ("K13", "judgment"): client.EFFORT_LEVELS,
    ("K13", "format"): client.EFFORT_LEVELS,
}
COUNTS = {("K2", "offer"): 2, ("K6", "retries"): 0, ("K11", "votes"): 1, ("K12", "calls_per_task"): 1}


class TierError(ValueError):
    pass


def _check_value(key, name, value, where=""):
    if (key, name) in CHOICES and value not in CHOICES[key, name]:
        raise TierError(f"KNOB_VALUE_INVALID:{key}.{name}{where}")
    if (key, name) in COUNTS and (type(value) is not int or value < COUNTS[key, name]):
        raise TierError(f"KNOB_VALUE_INVALID:{key}.{name}{where}")


def validate(doc):
    if not isinstance(doc, dict) or doc.get("schema") != SCHEMA:
        raise TierError("TIERS_SCHEMA_INVALID")
    if doc.get("unknown_model_tier") not in TIERS:
        raise TierError("TIERS_UNKNOWN_MODEL_TIER_INVALID")
    knobs = doc.get("knobs", {})
    if set(knobs) != set(KNOBS):
        raise TierError("TIERS_KNOBS_INCOMPLETE:" + ",".join(sorted(set(KNOBS) ^ set(knobs))))
    for key, row in knobs.items():
        if row.get("status") not in ("active", "declared") or (row["status"] == "active") != bool(row.get("code")):
            raise TierError("KNOB_STATUS_NEEDS_CODE:" + key)
        fields = {tier: set(row.get(tier) or ()) for tier in TIERS}
        if not fields["T1"] or fields["T1"] != fields["T2"] or fields["T1"] != fields["T3"]:
            raise TierError("KNOB_FIELDS_DIFFER_BY_TIER:" + key)
        for tier in TIERS:
            for name, value in row[tier].items():
                _check_value(key, name, value, "@" + tier)
    if [r.get("rung") for r in doc.get("ladder", [])] != list(RUNGS):
        raise TierError("LADDER_INVALID")
    if [r.get("tier") for r in doc.get("probe_rules", [])] != list(TIERS) or doc["probe_rules"][-1]["all"]:
        raise TierError("PROBE_RULES_INVALID")
    if set(doc.get("tightened_by_failure", [])) - set(KNOBS):
        raise TierError("TIGHTENED_KNOB_UNKNOWN")
    if not all(r.get("template") and r.get("why") for r in doc.get("t3_safe", [])):
        raise TierError("T3_SAFE_INVALID")
    return doc


_CONFIG = None


def load(path=None):
    global _CONFIG
    if path is not None:
        return validate(json.loads(Path(path).read_text(encoding="utf-8")))
    if _CONFIG is None:
        _CONFIG = validate(json.loads(CONFIG_PATH.read_text(encoding="utf-8")))
    return _CONFIG


# ---------------------------------------------------------------- which tier


def tier_from_probes(probes, config=None):
    """The highest tier whose probe thresholds all hold; an unmeasured probe never satisfies one."""
    for rule in (config or load())["probe_rules"]:
        if all((probes.get(name) or {}).get("rate", -1) >= floor for name, floor in rule["all"].items()):
            return rule["tier"]
    raise TierError("PROBE_RULES_INVALID")


def validate_profile(doc):
    if doc.get("schema") != PROFILE_SCHEMA or not doc.get("model") or not doc.get("measured_on"):
        raise TierError("MODEL_PROFILE_INVALID")
    if doc.get("simulated") not in (True, False):
        raise TierError("MODEL_PROFILE_MUST_SAY_SIMULATED")
    for name, row in doc.get("probes", {}).items():
        if not 0 <= row.get("rate", -1) <= 1 or row.get("n", 0) < 1:
            raise TierError("MODEL_PROFILE_PROBE_INVALID:" + name)
    return doc


def find_profile(model_id, directory=None):
    """The newest measured profile of a model: ``<provider>/<model>@<date>.json``; simulated ones never count."""
    provider, _, name = model_id.partition("/")
    folder = Path(directory or PROFILE_DIR) / provider
    found = []
    for path in sorted(folder.glob(name + "@*.json")) if folder.is_dir() else []:
        doc = validate_profile(json.loads(path.read_text(encoding="utf-8")))
        if doc["model"] == model_id and not doc["simulated"]:
            found.append((doc["measured_on"], doc))
    return max(found, key=lambda row: row[0])[1] if found else None


def tier_of(model_id, *, doc=None, profile=None, directory=None, config=None):
    """``{tier, source, measured, ...}`` for a model: measured profile, else catalog prior, else the default.

    A simulated profile sets the tier but is never called a measurement."""
    config = config or load()
    profile = profile or find_profile(model_id, directory)
    if profile is not None:
        return {
            "model": model_id,
            "tier": tier_from_probes(profile["probes"], config),
            "source": ("simulated-profile:" if profile.get("simulated") else "profile:") + profile["measured_on"],
            "measured": not profile.get("simulated"),
            "pick_accuracy": profile.get("pick_accuracy"),
            "overrides": profile.get("knob_overrides", {}),
        }
    try:
        tier, source = catalog.resolve(doc or catalog.load(), model_id)["prior_tier"], "catalog-prior"
    except catalog.CatalogError:
        tier, source = config["unknown_model_tier"], "default-for-unknown-model"
    return {
        "model": model_id,
        "tier": tier,
        "source": source,
        "measured": False,
        "pick_accuracy": None,
        "overrides": {},
    }


# ---------------------------------------------------------------- knobs


def knobs_for(tier, overrides=None, config=None):
    config = config or load()
    if tier not in TIERS:
        raise TierError("TIER_UNKNOWN:" + str(tier))
    knobs = {key: copy.deepcopy(config["knobs"][key][tier]) for key in KNOBS}
    for key, fields in (overrides or {}).items():
        if key not in knobs or set(fields) - set(knobs[key]):
            raise TierError("KNOB_OVERRIDE_UNKNOWN:" + str(key))
        for name, value in fields.items():
            _check_value(key, name, value)
        knobs[key].update(fields)
    return knobs


def tighten(knobs, tier, config=None):
    """One step down for the knobs a failed check tightens; returns ``(knobs, tier used for them)``."""
    config = config or load()
    lower = TIERS[min(TIERS.index(tier) + 1, len(TIERS) - 1)]
    out = copy.deepcopy(knobs)
    for key in config["tightened_by_failure"]:
        out[key] = copy.deepcopy(config["knobs"][key][lower])
    return out, lower


def allows_final(template, knobs, config=None):
    """Whether this tier may deliver a finished Work for a template (K10)."""
    if knobs["K10"]["final"] == "all":
        return True
    return any(
        template == row["template"] or (row["template"].endswith("/") and template.startswith(row["template"]))
        for row in (config or load())["t3_safe"]
    )
