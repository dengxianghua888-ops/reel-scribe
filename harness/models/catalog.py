"""Open model catalog: load, validate, query lifecycle and update verification.

The catalog is data (``registry/model-catalog.json``). Adding or back-filling a model is a data
change; this module only enforces structure and computes effective status on a given date.
"""

import copy
import datetime as dt
import json
import re
from pathlib import Path
from urllib.parse import urlparse

from harness.api_keys import NAME_RE

ROOT = Path(__file__).resolve().parents[2]
CATALOG_PATH = ROOT / "registry" / "model-catalog.json"

SCHEMA = "model-catalog/1"
VERIFICATION = ("api-listed", "official-doc", "official-snippet", "secondary", "unverified")
LIFECYCLE = ("current", "active", "preview", "limited", "alias", "deprecated", "retired")
TIERS = ("T1", "T2", "T3")
PROTOCOLS = ("openai-chat", "openai-responses", "anthropic-messages")
DATA_CLASSES = ("utterance", "transcript", "frames", "audio", "media_file")
SELECTABLE = ("current", "active", "preview")
WARN_DAYS = 30
DATE_RE = re.compile(r"\d{4}-\d{2}-\d{2}")


class CatalogError(ValueError):
    pass


def load(path=None):
    doc = json.loads(Path(path or CATALOG_PATH).read_text(encoding="utf-8"))
    validate(doc)
    return doc


def _date(value, code):
    if value is None:
        return None
    if not isinstance(value, str) or not DATE_RE.fullmatch(value):
        raise CatalogError(code)
    return dt.date.fromisoformat(value)


def _check_url(url, provider_id):
    parsed = urlparse(url)
    local = parsed.hostname in ("127.0.0.1", "localhost", "::1")
    if parsed.scheme != "https" and not (parsed.scheme == "http" and local):
        raise CatalogError("PROVIDER_URL_HTTPS_REQUIRED:" + provider_id)
    if parsed.username or parsed.password or parsed.query or parsed.fragment:
        raise CatalogError("PROVIDER_URL_INVALID:" + provider_id)


def validate(doc):
    if not isinstance(doc, dict) or doc.get("schema") != SCHEMA:
        raise CatalogError("CATALOG_SCHEMA_INVALID")
    _date(doc.get("as_of"), "CATALOG_AS_OF_INVALID")
    providers = {}
    for p in doc.get("providers", []):
        pid = p.get("id")
        if not isinstance(pid, str) or pid in providers:
            raise CatalogError("PROVIDER_ID_INVALID_OR_DUPLICATE")
        if not p.get("protocols") or set(p["protocols"]) - set(PROTOCOLS):
            raise CatalogError("PROVIDER_PROTOCOL_INVALID:" + pid)
        if not isinstance(p.get("base_urls"), dict) or not p["base_urls"]:
            raise CatalogError("PROVIDER_BASE_URL_REQUIRED:" + pid)
        for url in p["base_urls"].values():
            _check_url(url, pid)
        env = p.get("credential_env")
        if env is not None and not NAME_RE.fullmatch(env):
            raise CatalogError("PROVIDER_CREDENTIAL_ENV_INVALID:" + pid)
        policy = p.get("data_policy")
        if (
            not isinstance(policy, dict)
            or set(policy) != set(DATA_CLASSES)
            or not all(type(v) is bool for v in policy.values())
        ):
            raise CatalogError("PROVIDER_DATA_POLICY_INVALID:" + pid)
        if p.get("verification") not in VERIFICATION:
            raise CatalogError("PROVIDER_VERIFICATION_INVALID:" + pid)
        for header in p.get("extra_headers", {}):
            if header.lower() in ("authorization", "x-api-key", "api-key"):
                raise CatalogError("CATALOG_MUST_NOT_HOLD_CREDENTIAL_HEADER:" + pid)
        providers[pid] = p
    ids = {}
    for m in doc.get("models", []):
        mid = m.get("id")
        if not isinstance(mid, str) or mid in ids:
            raise CatalogError("MODEL_ID_INVALID_OR_DUPLICATE")
        if m.get("provider") not in providers or mid != m["provider"] + "/" + m.get("api_model", ""):
            raise CatalogError("MODEL_PROVIDER_OR_ID_MISMATCH:" + mid)
        if m.get("lifecycle") not in LIFECYCLE:
            raise CatalogError("MODEL_LIFECYCLE_INVALID:" + mid)
        if m.get("prior_tier") not in TIERS:
            raise CatalogError("MODEL_TIER_INVALID:" + mid)
        if m.get("verification") not in VERIFICATION:
            raise CatalogError("MODEL_VERIFICATION_INVALID:" + mid)
        if m["verification"] != "api-listed" and m["verification"] != "unverified" and not m.get("sources"):
            raise CatalogError("MODEL_SOURCE_REQUIRED:" + mid)
        retire_after = _date(m.get("retire_after"), "MODEL_DATE_INVALID:" + mid)
        retired_on = _date(m.get("retired_on"), "MODEL_DATE_INVALID:" + mid)
        if m["lifecycle"] == "deprecated" and retire_after is None:
            raise CatalogError("DEPRECATED_REQUIRES_RETIRE_AFTER:" + mid)
        if m["lifecycle"] == "retired" and retired_on is None and not m.get("replaced_by"):
            raise CatalogError("RETIRED_REQUIRES_DATE:" + mid)
        if (m["lifecycle"] == "alias") != (m.get("alias_of") is not None):
            raise CatalogError("ALIAS_TARGET_MISMATCH:" + mid)
        ids[mid] = m
    for m in ids.values():
        for key in ("alias_of", "replaced_by"):
            if m.get(key) is not None and m[key] not in ids:
                raise CatalogError("MODEL_REFERENCE_UNKNOWN:" + m["id"] + ":" + key)
    for e in doc.get("embedding_models", []):
        if e.get("kind") not in ("embedding", "reranker") or e.get("verification") not in VERIFICATION:
            raise CatalogError("EMBEDDING_ENTRY_INVALID:" + str(e.get("id")))
        if e.get("default") and e.get("excluded"):
            raise CatalogError("EXCLUDED_MODEL_CANNOT_BE_DEFAULT:" + e["id"])
    for kind in ("embedding", "reranker"):
        if sum(1 for e in doc.get("embedding_models", []) if e["kind"] == kind and e.get("default")) > 1:
            raise CatalogError("MULTIPLE_DEFAULTS:" + kind)
    return True


def index(doc):
    return {m["id"]: m for m in doc["models"]}


def provider(doc, provider_id):
    for p in doc["providers"]:
        if p["id"] == provider_id:
            return p
    raise CatalogError("PROVIDER_UNKNOWN:" + provider_id)


def resolve(doc, model_id):
    """Follow aliases to the served target; returns the target entry."""
    models = index(doc)
    seen = set()
    entry = models.get(model_id)
    if entry is None:
        raise CatalogError("MODEL_UNKNOWN:" + model_id)
    while entry.get("alias_of"):
        if entry["id"] in seen:
            raise CatalogError("ALIAS_CYCLE:" + model_id)
        seen.add(entry["id"])
        entry = models[entry["alias_of"]]
    return entry


def status_on(entry, on_date):
    """Effective lifecycle on a date plus an optional advance warning."""
    on_date = on_date if isinstance(on_date, dt.date) else dt.date.fromisoformat(on_date)
    retired_on = _date(entry.get("retired_on"), "MODEL_DATE_INVALID")
    retire_after = _date(entry.get("retire_after"), "MODEL_DATE_INVALID")
    if retired_on is not None and on_date >= retired_on:
        return {"lifecycle": "retired", "warning": None}
    if retired_on is not None and entry["lifecycle"] == "retired":
        # backtesting a date before the retirement: the model was still callable, on notice
        return {
            "lifecycle": "deprecated",
            "warning": "RETIRES_ON:" + retired_on.isoformat() + ":REPLACE_WITH:" + str(entry.get("replaced_by")),
        }
    if retire_after is not None:
        if on_date >= retire_after:
            return {"lifecycle": "retired", "warning": None}
        if (retire_after - on_date).days <= WARN_DAYS:
            return {
                "lifecycle": entry["lifecycle"],
                "warning": "RETIRES_ON:" + retire_after.isoformat() + ":REPLACE_WITH:" + str(entry.get("replaced_by")),
            }
    return {"lifecycle": entry["lifecycle"], "warning": None}


def selectable(doc, on_date, *, trusted_only=True, providers=None, tiers=None, include_open_weights=True):
    """Models a matrix run may pick on ``on_date``; aliases, limited and retired entries are excluded."""
    trusted = set(doc.get("trusted_for_matrix", VERIFICATION[:3]))
    rows = []
    for m in doc["models"]:
        state = status_on(m, on_date)
        if state["lifecycle"] not in SELECTABLE:
            continue
        if trusted_only and m["verification"] not in trusted:
            continue
        if providers is not None and m["provider"] not in providers:
            continue
        if tiers is not None and m["prior_tier"] not in tiers:
            continue
        if not include_open_weights and m.get("open_weights"):
            continue
        rows.append(dict(m, effective=state))
    return rows


def mark_api_listed(doc, provider_id, listed_ids, on_date):
    """Return a copy with catalog entries confirmed by a provider's model list upgraded.

    Unknown listed IDs are returned separately as candidates; they are never auto-added.
    """
    updated = copy.deepcopy(doc)
    listed = set(listed_ids)
    confirmed, missing = [], []
    for m in updated["models"]:
        if m["provider"] != provider_id:
            continue
        if m["api_model"] in listed:
            m["verification"] = "api-listed"
            m["api_listed_on"] = on_date
            confirmed.append(m["id"])
        elif m["lifecycle"] in SELECTABLE:
            missing.append(m["id"])
    known = {m["api_model"] for m in updated["models"] if m["provider"] == provider_id}
    candidates = sorted(listed - known)
    validate(updated)
    return updated, {
        "provider": provider_id,
        "confirmed": sorted(confirmed),
        "catalog_not_listed": sorted(missing),
        "listed_not_in_catalog": candidates,
    }
