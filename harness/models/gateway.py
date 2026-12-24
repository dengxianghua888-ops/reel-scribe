"""One place every model request goes through: data policy, retries, provider health (gaps G2 and G5).

``chat`` sends one request to one model. It refuses first what may not leave the machine, retries
overload and network errors with exponential backoff, and keeps a small health record per provider so
a provider that is down is skipped instead of hammered. Choosing another model is the caller's job:
the next model may sit in another tier and need other knobs.

Every request sent is counted, a timed-out one too: the provider may have run and billed it. One that
never left, because its credential is missing, is not.
"""

import random
import threading
import time
import urllib.error

from harness import config as harness_config
from harness import api_keys
from harness.models import catalog, client, egress

RETRYABLE = frozenset({408, 409, 425, 429, 500, 502, 503, 504, 529})
CREDENTIAL = frozenset({401, 402, 403})
OPEN_AFTER = 2  # failed chats in a row before a provider is left alone for a while


class ProviderUnavailable(RuntimeError):
    """This model cannot answer now; ``code`` says why. The caller may try another model."""

    def __init__(self, code, detail=""):
        super().__init__(f"{code}: {detail}" if detail else code)
        self.code = code


class HttpStatus(Exception):
    """An HTTP error status from a transport that is not urllib (simulations, other clients)."""

    def __init__(self, status, retry_after=None):
        super().__init__(f"HTTP {status}")
        self.status, self.retry_after = status, retry_after


def _seconds(value):
    try:
        return max(0.0, float(value))
    except (TypeError, ValueError):
        return None


def classify(exc):
    """``(code, retryable, retry_after)`` for a failed send; never includes headers or bodies."""
    if isinstance(exc, api_keys.SecretError):
        return "CREDENTIAL_MISSING", False, None
    if isinstance(exc, urllib.error.HTTPError):
        status, after = exc.code, _seconds((exc.headers or {}).get("retry-after"))
    elif isinstance(exc, HttpStatus):
        status, after = exc.status, _seconds(exc.retry_after)
    elif isinstance(exc, (TimeoutError, urllib.error.URLError, ConnectionError, OSError)):
        return "PROVIDER_UNREACHABLE", True, None
    elif isinstance(exc, (ValueError, KeyError, TypeError, IndexError, AttributeError)):
        return "PROVIDER_PAYLOAD_INVALID", True, None
    else:
        return None, False, None
    if status in CREDENTIAL:
        return f"CREDENTIAL_REFUSED_{status}", False, None
    return f"PROVIDER_HTTP_{status}", status in RETRYABLE, after


class Gateway:
    def __init__(
        self,
        transport,
        *,
        doc=None,
        settings=None,
        environ=None,
        clock=time.monotonic,
        sleep=time.sleep,
        jitter=random.random,
        retries=2,
        backoff=1.0,
        longest_wait=30.0,
        cooldown=60.0,
    ):
        self.transport, self.environ = transport, environ
        self.doc = doc or catalog.load()
        self.settings = settings or harness_config.load(environ=environ)
        self.clock, self.sleep, self.jitter = clock, sleep, jitter
        self.retries, self.backoff, self.longest_wait, self.cooldown = retries, backoff, longest_wait, cooldown
        self.ledger = egress.Ledger()
        self._health, self._lock = {}, threading.Lock()

    # ------------------------------------------------------------ health

    def _row(self, provider_id):
        return self._health.setdefault(
            provider_id, {"status": "unknown", "failures": 0, "until": 0.0, "last_error": None, "opened": 0}
        )

    def _good(self, provider_id):
        with self._lock:
            self._row(provider_id).update(status="healthy", failures=0, until=0.0, last_error=None, opened=0)

    def _bad(self, provider_id, code):
        with self._lock:
            row = self._row(provider_id)
            row["failures"] += 1
            row["last_error"] = code
            if code.startswith("CREDENTIAL"):
                row.update(status="no-credential", until=float("inf"))
            elif row["failures"] >= OPEN_AFTER:
                row["opened"] += 1
                wait = self.cooldown * 2 ** min(row["opened"] - 1, 4)
                row.update(status="cooling-down", until=self.clock() + wait)
            else:
                row["status"] = "failing"

    def health(self):
        """What is known of each provider used so far (for the report; probing costs a call, so it waits)."""
        with self._lock:
            return {k: {"status": v["status"], "last_error": v["last_error"]} for k, v in sorted(self._health.items())}

    def _ready(self, provider_id):
        with self._lock:
            row = self._row(provider_id)
            if row["until"] > self.clock():
                raise ProviderUnavailable("PROVIDER_COOLING_DOWN", f"{provider_id} ({row['last_error']})")

    # ------------------------------------------------------------ one chat

    def chat(self, request, classes):
        """Send one ``ChatRequest``; ``classes`` names the data classes its messages contain."""
        entry = catalog.resolve(self.doc, request.model_id)
        provider = catalog.provider(self.doc, entry["provider"])
        egress.require(provider, classes, self.settings)
        self._ready(provider["id"])
        http = client.build(self.doc, request)
        code = None
        for attempt in range(self.retries + 1):
            try:
                payload = client.send(
                    http, self.transport, environ=self.environ, sending=lambda: self.ledger.sent(provider, classes)
                )
                answer = client.parse(http.protocol, payload)
            except Exception as exc:
                code, again, after = classify(exc)
                if code is None:
                    raise
                if not again:
                    if code.startswith("CREDENTIAL"):
                        self._bad(provider["id"], code)
                    raise ProviderUnavailable(code, provider["id"]) from None
                wait = self.backoff * 2**attempt * (1 + self.jitter()) if after is None else after
                if attempt == self.retries or wait > self.longest_wait:
                    break
                self.sleep(wait)
                continue
            self._good(provider["id"])
            return {**answer, "provider": provider["id"], "requests": attempt + 1, "dropped": http.dropped}
        self._bad(provider["id"], code)
        raise ProviderUnavailable(code, provider["id"])
