"""Project settings for model use: which models, what may leave the machine, optional features.

Read from the JSON file named by ``EDITING_HARNESS_CONFIG``; without one the defaults apply. Keys
never go here: a provider's key is looked up by environment variable name at call time. Defaults are
the cautious side: no model is configured, nothing beyond the catalog's own data policy may be sent,
the long router stays the entry and retrieval stays lexical.
"""

import copy
import json
import os
from pathlib import Path

from harness.models import catalog

SCHEMA = "harness-config/1"
ENV = "EDITING_HARNESS_CONFIG"
DEFAULTS = {
    "schema": SCHEMA,
    "local_only": False,  # true: only providers served from this machine, whatever the catalog allows
    "models": {},  # {"primary": id, "alternates": [ids], "escalation": [ids]}
    "allow": {},  # data class -> provider ids the user opened beyond the catalog's default
    "deny": {},  # data class -> provider ids the user closed
    "slim_entry": False,
    "embedder": None,  # one of EMBEDDERS: {"kind": "openai-compatible", "provider": id, "model": name} ...
}
# kind -> (required fields, optional fields); see harness/intent/embed.py
EMBEDDERS = {
    "local": (set(), {"model"}),
    "openai-compatible": ({"provider", "model"}, {"region"}),
    "recorded": ({"path"}, set()),
}


class ConfigError(ValueError):
    pass


def validate(doc):
    if not isinstance(doc, dict) or doc.get("schema") != SCHEMA:
        raise ConfigError("HARNESS_CONFIG_SCHEMA_INVALID")
    unknown = set(doc) - set(DEFAULTS)
    if unknown:
        raise ConfigError("HARNESS_CONFIG_FIELD_UNKNOWN:" + ",".join(sorted(unknown)))
    for name in ("local_only", "slim_entry"):
        if type(doc.get(name, False)) is not bool:
            raise ConfigError("HARNESS_CONFIG_BOOLEAN_REQUIRED:" + name)
    for name in ("allow", "deny"):
        rows = doc.get(name, {})
        if not isinstance(rows, dict) or set(rows) - set(catalog.DATA_CLASSES):
            raise ConfigError("HARNESS_CONFIG_DATA_CLASS_UNKNOWN:" + name)
        if not all(isinstance(v, list) and all(isinstance(p, str) for p in v) for v in rows.values()):
            raise ConfigError("HARNESS_CONFIG_PROVIDERS_REQUIRED:" + name)
    models = doc.get("models", {})
    if not isinstance(models, dict) or set(models) - {"primary", "alternates", "escalation"}:
        raise ConfigError("HARNESS_CONFIG_MODELS_INVALID")
    row = doc.get("embedder")
    if row is not None:
        required, optional = EMBEDDERS.get(row.get("kind") if isinstance(row, dict) else None, (None, None))
        if required is None or not required <= set(row) - {"kind"} <= required | optional:
            raise ConfigError("HARNESS_CONFIG_EMBEDDER_INVALID")
        if not all(isinstance(v, str) and v for v in row.values()):
            raise ConfigError("HARNESS_CONFIG_EMBEDDER_INVALID")
    return doc


def load(path=None, environ=None):
    environ = os.environ if environ is None else environ
    path = path or environ.get(ENV)
    out = copy.deepcopy(DEFAULTS)
    if path:
        out.update(validate(json.loads(Path(path).read_text(encoding="utf-8"))))
    return out
