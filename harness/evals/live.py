"""Metered calls to real models: a spending cap, resumable records and Wilson intervals (batch 8.3).

``Meter`` is the transport a ``Gateway`` sends through. Before each request it checks the cap, after
each reply it adds the cost at the *ceiling* prices below, so a run stops early rather than late. The
totals live in one locked file, shared by threads and processes. Replies are kept in the run folder,
keyed by request and repetition, so a run that stopped continues without paying twice. Requests go to
the folder without credentials; the folder is never part of the repository.
"""

import contextlib
import fcntl
import hashlib
import json
import math
import threading
import time
from pathlib import Path

from harness.models import client, gateway

# CNY per million tokens: cached input, new input, output. The highest prices reported by the press for
# weekday peak hours (August 2026); the provider's own page could not be read from here. They only stop
# a run: what it really cost is the difference of the account balance before and after.
CEILING = {
    "deepseek-v4-pro": (0.6, 9.5, 28.5),
    "deepseek-flash": (0.1, 3.2, 9.5),
}
RESERVE = 0.15  # CNY held back for the requests that are already on their way


class BudgetSpent(RuntimeError):
    """The run's cap is reached; nothing more is sent. Never retried, never mistaken for a model error."""


def cost(model, usage):
    """Cost of one reply in CNY at the ceiling prices; an unlisted model is refused, not guessed."""
    cached, fresh, out = CEILING[model]
    hit = usage.get("prompt_cache_hit_tokens") or 0
    new = usage.get("prompt_cache_miss_tokens")
    new = (usage.get("prompt_tokens") or 0) - hit if new is None else new
    return (hit * cached + new * fresh + (usage.get("completion_tokens") or 0) * out) / 1e6


class Meter:
    def __init__(self, folder, limit, *, send=None, timeout=120, log=None):
        self.folder, self.limit = Path(folder), limit
        self.folder.mkdir(parents=True, exist_ok=True)
        self.send = send or client.urllib_transport(timeout)
        self.totals, self.replies = self.folder / "spent.json", self.folder / "replies"
        self.replies.mkdir(exist_ok=True)
        self._here = threading.local()

    @contextlib.contextmanager
    def repetition(self, name):
        """Requests inside belong to this repetition: the same text asked twice is two samples."""
        before = getattr(self._here, "state", None)
        self._here.state = {"name": str(name), "seen": {}}
        try:
            yield
        finally:
            self._here.state = before

    def _update(self, **more):
        with self.totals.open("a+", encoding="utf-8") as stream:
            fcntl.flock(stream, fcntl.LOCK_EX)
            stream.seek(0)
            row = json.loads(stream.read() or "{}")
            for key, value in more.items():
                row[key] = round(row.get(key, 0) + value, 6)
            if more:
                stream.seek(0)
                stream.truncate()
                stream.write(json.dumps(row))
        return row

    def spent(self):
        return self._update()

    def _path(self, http):
        """One file per question, repetition and time it was asked within that repetition."""
        state = getattr(self._here, "state", None) or {"name": "", "seen": {}}
        key = client.request_key(http)
        n = state["seen"][key] = state["seen"].get(key, 0) + 1
        return self.replies / (hashlib.sha256(f"{key}|{state['name']}|{n}".encode()).hexdigest()[:32] + ".json")

    def __call__(self, http, secret):
        path = self._path(http)
        if path.is_file():
            return json.loads(path.read_text(encoding="utf-8"))["payload"]
        if http.body["model"] not in CEILING:
            raise BudgetSpent("PRICE_UNKNOWN: " + http.body["model"])
        if self.spent().get("cny", 0) + RESERVE >= self.limit:
            raise BudgetSpent(f"BUDGET_SPENT: limit {self.limit} CNY")
        started = time.monotonic()
        try:
            payload = self.send(http, secret)
        except Exception:
            self._update(requests=1, failed=1)
            raise
        seconds, usage = round(time.monotonic() - started, 3), payload.get("usage") or {}
        self._update(
            requests=1,
            cny=cost(http.body["model"], usage),
            prompt_tokens=usage.get("prompt_tokens") or 0,
            cached_tokens=usage.get("prompt_cache_hit_tokens") or 0,
            completion_tokens=usage.get("completion_tokens") or 0,
        )
        payload["_seconds"] = seconds
        row = {"url": http.url, "body": http.body, "payload": payload}
        part = path.with_suffix(f".{threading.get_ident()}.part")
        part.write_text(json.dumps(row, ensure_ascii=False), encoding="utf-8")
        part.replace(path)
        return payload


def gate(meter, settings, environ=None, **options):
    """A gateway over the meter; more patient than the default, since a lost sample is a lost sample."""
    return gateway.Gateway(meter, settings=settings, environ=environ, **{"retries": 4, "cooldown": 5.0, **options})


def wilson(hits, n, z=1.96):
    if not n:
        return None
    p, d = hits / n, 1 + z * z / n
    middle, half = (p + z * z / (2 * n)) / d, z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / d
    return [round(max(0.0, middle - half), 4), round(min(1.0, middle + half), 4)]


def rate(flags):
    flags = list(flags)
    n = len(flags)
    return {"n": n, "rate": round(sum(flags) / n, 4) if n else None, "ci95": wilson(sum(flags), n)}


def paired(a, b):
    """Two groups on the same cases: difference a - b in points, its 95% interval, and the disagreements.

    The interval is the Wald interval for paired proportions with a pseudo-count of 0.5 on each side of
    the disagreement (Agresti-Min), which keeps a small sample from reporting a zero-width interval.
    """
    if len(a) != len(b) or not a:
        raise ValueError("PAIRED_SAMPLES_DIFFER")
    n, only_a, only_b = (
        len(a),
        sum(x and not y for x, y in zip(a, b, strict=True)),
        sum(y and not x for x, y in zip(a, b, strict=True)),
    )
    m, p, q = n + 2, (only_a + 0.5) / (n + 2), (only_b + 0.5) / (n + 2)
    half = 1.96 * math.sqrt(max(p + q - (p - q) ** 2, 0) / m)
    return {
        "n": n,
        "difference": round(100 * (only_a - only_b) / n, 2),
        "ci95": [round(100 * (p - q - half), 2), round(100 * (p - q + half), 2)],
        "only_first": only_a,
        "only_second": only_b,
    }
