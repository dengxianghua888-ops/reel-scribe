"""Metered calls to real models: a spending cap, resumable records and Wilson intervals (batch 8.3).

``Meter`` is the transport a ``Gateway`` sends through. Before each request it sets the most that request
may cost aside, after the reply it books the cost at the *ceiling* prices below instead, so a run stops
early rather than late. A request that timed out or was cut off keeps its amount: the provider may have
charged for it. The totals live in one locked file, shared by threads and processes, and are counted again
from the kept replies if that file is lost. Replies are kept in the run folder, keyed by request and
repetition, so a run that stopped continues without paying twice; a limit of 0 only reads them. Requests go
to the folder without credentials; the folder is never part of the repository.

Set the limit to what may really be spent. The account balance follows the use with a delay of minutes, so
a discount guessed from it during a run is too good.
"""

import contextlib
import fcntl
import hashlib
import json
import math
import threading
import time
import urllib.error
from pathlib import Path

from harness.models import client, gateway

# CNY per million tokens: cached input, new input, output. They only stop a run: what it really cost is on
# the provider's side, in the account balance some minutes after or on the bill.
# DeepSeek: the highest prices reported by the press for weekday peak hours (August 2026).
# OpenAI: standard prices of December 2026 as quoted by a search of OpenAI's own pages, which could not be
# opened from here, at 7.2 CNY to the dollar; new input a quarter dearer, in case writing the cache is charged.
CEILING = {
    "deepseek-v4-pro": (0.6, 9.5, 28.5),
    "deepseek-flash": (0.1, 3.2, 9.5),
    "gpt-6.2-sol": (0.72, 18.0, 72.0),
    "gpt-6-luna": (0.072, 0.9, 3.6),
}
LONG_REPLY = 8192  # tokens set aside for the reply of a request that states no limit of its own


class BudgetSpent(RuntimeError):
    """The run's cap is reached; nothing more is sent. Never retried, never mistaken for a model error."""


def counts(usage):
    """``(input, cached, output)`` tokens of a usage block, whichever provider wrote it; cached is part of input."""
    taken = usage.get("prompt_tokens") or usage.get("input_tokens") or 0
    details = usage.get("prompt_tokens_details") or usage.get("input_tokens_details") or {}
    cached = usage.get("prompt_cache_hit_tokens") or details.get("cached_tokens") or 0
    return taken, cached, usage.get("completion_tokens") or usage.get("output_tokens") or 0


def cost(model, usage):
    """Cost of one reply in CNY at the ceiling prices; an unlisted model is refused, not guessed."""
    cached, fresh, out = CEILING[model]
    taken, hit, made = counts(usage)
    miss = usage.get("prompt_cache_miss_tokens")
    return (hit * cached + (taken - hit if miss is None else miss) * fresh + made * out) / 1e6


def most(body):
    """What a request may cost: nothing cached, the longest reply it allows, a token for every two bytes sent."""
    _, fresh, out = CEILING[body["model"]]
    size = len(json.dumps(body, ensure_ascii=False).encode("utf-8"))
    longest = max((body.get(name) or 0 for name in client.REPLY_LIMITS)) or LONG_REPLY
    return round((size / 2 * fresh + longest * out) / 1e6, 6)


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

    def _recount(self):
        """The totals from the kept replies: a lost or cut-off file must not set the count back to zero."""
        row = {}
        for path in sorted(self.replies.glob("*.json")):
            kept = json.loads(path.read_text(encoding="utf-8"))
            self._add(row, self._booked(kept["body"]["model"], kept["payload"].get("usage") or {}))
        return row

    @staticmethod
    def _booked(model, usage):
        taken, cached, made = counts(usage)
        return {
            "requests": 1,
            "cny": cost(model, usage),
            "prompt_tokens": taken,
            "cached_tokens": cached,
            "completion_tokens": made,
        }

    @staticmethod
    def _add(row, more):
        for key, value in more.items():
            row[key] = round(row.get(key, 0) + value, 6)

    def _update(self, *, within=None, **more):
        """Change the totals under the lock. ``within``: only if everything booked and held stays inside it."""
        with (self.folder / "spent.lock").open("a", encoding="utf-8") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            try:
                row = json.loads(self.totals.read_text(encoding="utf-8"))
            except (FileNotFoundError, json.JSONDecodeError):
                row = self._recount()
            self._add(row, more)
            if within is not None and row.get("cny", 0) + row.get("held", 0) > within:
                raise BudgetSpent(f"BUDGET_SPENT: limit {within} CNY")
            if more:
                part = self.totals.with_suffix(".part")
                part.write_text(json.dumps(row), encoding="utf-8")
                part.replace(self.totals)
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
        aside = most(http.body)
        self._update(within=self.limit, held=aside)
        started = time.monotonic()
        try:
            payload = self.send(http, secret)
        except urllib.error.HTTPError as error:
            refused = 400 <= error.code < 500  # nothing was generated, so nothing is charged
            self._update(requests=1, failed=1, held=-aside if refused else 0)
            raise
        except Exception:
            self._update(requests=1, failed=1)
            raise
        seconds, usage = round(time.monotonic() - started, 3), payload.get("usage") or {}
        self._update(held=-aside, **self._booked(http.body["model"], usage))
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
