"""DeepSeek on the general text ledger: the built-in provider configuration of ``model-text-deepseek``.

New calls are written to the layout and by the code of model_text_generic; this module only fixes the
provider, takes the model name from the request body and keeps the error codes and the billing
evidence schema of the older operation. Ledgers written before that (layout 2) stay readable and are
never written again. No request is made on import. Tool calls are returned as data, never executed.
"""

import json
import os
from pathlib import Path

from model_text_generic import (
    DEFAULT_ENDPOINT,
    ModelTextError,
    OpenAICompatibleTextClient,
    TextCallStore,
    deepseek_profile,
    validate_body,
)
import store_core

API_BASE = DEFAULT_ENDPOINT
RETIRED_LAYOUT = 2
STATUS_FIELDS = (
    "call_id",
    "intent_key",
    "provider_id",
    "endpoint",
    "model",
    "body_sha256",
    "budget_key",
    "reservation_micros",
    "state",
    "attempt_count",
    "error_type",
)


class DeepSeekError(ModelTextError):
    pass


def _split_body(body):
    """(model, remaining fields): the model name selects the configuration, the rest is the frozen body."""
    if not isinstance(body, dict):
        raise DeepSeekError("REQUEST_FIELDS_UNSUPPORTED")
    model = body.get("model")
    if not isinstance(model, str) or not model.strip():
        raise DeepSeekError("MODEL_REQUIRED")
    rest = {name: value for name, value in body.items() if name != "model"}
    if type(rest.get("max_tokens")) is int and rest["max_tokens"] > 393216:
        raise DeepSeekError("MAX_TOKENS_REQUIRED")
    return model, rest


class DeepSeekTextClient(OpenAICompatibleTextClient):
    """One HTTP attempt to the official endpoint; the caller persists the unknown state first."""

    def __init__(self, model, timeout_seconds=120):
        if not os.environ.get("DEEPSEEK_API_KEY"):
            raise DeepSeekError("DEEPSEEK_API_KEY_REQUIRED")
        super().__init__(deepseek_profile(model), timeout_seconds)


class DeepSeekCallStore(TextCallStore):
    """The general ledger with the names of the older operation."""

    error = DeepSeekError
    store_error = "DEEPSEEK_STORE_ERROR"
    unsupported = "TEXT_LEDGER_SCHEMA_UNSUPPORTED"
    unversioned = "TEXT_LEDGER_LEGACY_ENDPOINT_UNFROZEN"
    identity_mismatch = "FROZEN_ENDPOINT_MISMATCH"
    evidence_schema = "deepseek-billing-evidence/1"
    evidence_binds = ("body_sha256", "provider_id", "endpoint", "model")

    def _is_frozen_client(self, row, client):
        return (
            getattr(client, "provider_id", None) == row["provider_id"]
            and getattr(client, "base_url", None) == row["endpoint"]
            and callable(getattr(client, "send", None))
        )

    def create_budget(self, key, currency, limit_micros):
        self.budget_create(key, currency, limit_micros)

    def prepare(self, intent_key, body, budget_key, reservation_micros):
        model, rest = _split_body(body)
        try:
            profile = deepseek_profile(model)
            validate_body(rest, profile)
        except ModelTextError as exc:
            raise DeepSeekError(str(exc)) from None
        return super().prepare(intent_key, rest, profile, budget_key, reservation_micros)


class RetiredDeepSeekLedger:
    """A ledger of layout 2, opened read-only: its states can be queried, nothing is sent or written."""

    def __init__(self, path):
        self.path = path

    def _row(self, call_id):
        with _open_retired(self.path) as db:
            row = db.execute("SELECT * FROM calls WHERE call_id=?", (call_id,)).fetchone()
            if row is None:
                raise DeepSeekError("CALL_NOT_FOUND")
            return dict(row)

    def read(self, call_id):
        row = self._row(call_id)
        return {**{name: row[name] for name in STATUS_FIELDS}, "ledger": "READ_ONLY_RETIRED_LAYOUT"}

    def result(self, call_id):
        row = self._row(call_id)
        if row["state"] != "COMPLETE":
            raise DeepSeekError("RESULT_NOT_AVAILABLE")
        return json.loads(row["result_json"])

    def _refuse(self, *args, **kwargs):
        raise DeepSeekError("TEXT_LEDGER_READ_ONLY: this ledger has the retired layout; use a new ledger file")

    create_budget = prepare = send_once = settle_cost = _refuse


def _open_retired(path):
    return store_core.session(
        path, DeepSeekError, DeepSeekCallStore.store_error, timeout=store_core.LEDGER_TIMEOUT, readonly=True
    )


def open_ledger(path):
    """The ledger behind ``path``: a general one, created when missing, or a retired one read-only."""
    path = Path(path).resolve()
    if path.is_file() and path.stat().st_size:
        with _open_retired(path) as db:
            retired = store_core.version_of(db) == RETIRED_LAYOUT and store_core.has_table(db, "budget")
        if retired:
            return RetiredDeepSeekLedger(path)
    return DeepSeekCallStore(path)
