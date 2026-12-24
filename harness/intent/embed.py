"""Embedding backends for retrieval, and the cache of card vectors (roadmap batch 7, gap G13).

An embedder has a ``model_id`` and ``embed(texts) -> list of unit vectors``. Four kinds:

- ``local``: a sentence-transformers model on this machine (the ``retrieval`` extra);
- ``openai-compatible``: ``POST <base url>/embeddings`` of a catalog provider, a local server included;
  the request goes through the data policy as ``utterance`` and is counted in the egress ledger;
- ``recorded``: vectors read from a file, for tests and offline replay; an unknown text is an error;
- none (the default): retrieval stays lexical.

Card vectors are cached in the user's cache folder, addressed by model and by the text that was
embedded; request vectors are never written to disk. Whatever fails here, retrieval falls back to
BM25 and says so: a missing model must not change anything but the ranking.
"""

import base64
import hashlib
import json
import math
import os
import struct
import tempfile
from pathlib import Path

from harness import config as harness_config
from harness.models import catalog, client, egress

RECORDED_SCHEMA = "recorded-vectors/1"
CACHE_SCHEMA = "vector-cache/1"
CACHE_ENV = "EDITING_HARNESS_CACHE"
BATCH = 64


class EmbedError(RuntimeError):
    pass


def text_key(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def unit(vector):
    """The vector scaled to length one; refuses an empty, zero or non-finite one."""
    values = [float(x) for x in vector]
    length = math.sqrt(sum(x * x for x in values))
    if not values or not math.isfinite(length) or length == 0:
        raise EmbedError("EMBEDDING_INVALID")
    return [x / length for x in values]


def _checked(vectors, count):
    rows = [unit(v) for v in vectors]
    if len(rows) != count or len({len(r) for r in rows}) > 1:
        raise EmbedError("EMBEDDING_SHAPE_INVALID")
    return rows


def _pack(vector):
    return base64.b64encode(struct.pack(f"<{len(vector)}f", *vector)).decode("ascii")


def _unpack(text):
    raw = base64.b64decode(text, validate=True)
    return list(struct.unpack(f"<{len(raw) // 4}f", raw))


def _write(path, doc):
    """Whole file or nothing, and never in place: another process may be reading it."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    handle, name = tempfile.mkstemp(dir=path.parent, prefix=path.name + ".")
    with os.fdopen(handle, "w", encoding="utf-8") as out:
        json.dump(doc, out, ensure_ascii=False, indent=0, sort_keys=True)
    os.replace(name, path)


# ---------------------------------------------------------------- backends


class EndpointEmbedder:
    """An OpenAI-compatible ``/embeddings`` endpoint of a catalog provider."""

    def __init__(self, provider_id, model, *, doc=None, settings=None, transport=None, environ=None, region=None):
        self.provider = catalog.provider(doc or catalog.load(), provider_id)
        if "openai-chat" not in self.provider["protocols"]:
            raise EmbedError("EMBEDDING_PROVIDER_UNSUPPORTED:" + provider_id)
        self.model, self.model_id = model, f"{provider_id}/{model}"
        self.settings = settings or harness_config.load(environ=environ)
        self.transport, self.environ = transport or client.urllib_transport(timeout=30), environ
        urls = self.provider["base_urls"]
        self.url = (urls[region] if region else next(iter(urls.values()))).rstrip("/") + "/embeddings"
        self.ledger = egress.Ledger()

    def _send(self, texts):
        egress.require(self.provider, ("utterance",), self.settings)
        body = {"model": self.model, "input": texts}
        headers = {"content-type": "application/json", **self.provider.get("extra_headers", {})}
        http = client.HttpRequest(self.url, headers, body, "openai-chat", self.provider.get("credential_env"), [])
        payload = client.send(
            http,
            self.transport,
            environ=self.environ,
            sending=lambda: self.ledger.sent(self.provider, ("utterance",)),
        )
        rows = sorted(payload["data"], key=lambda r: r["index"])
        if [r["index"] for r in rows] != list(range(len(texts))):
            raise EmbedError("EMBEDDING_SHAPE_INVALID")
        return [r["embedding"] for r in rows]

    def embed(self, texts):
        texts = list(texts)
        found = [v for i in range(0, len(texts), BATCH) for v in self._send(texts[i : i + BATCH])]
        return _checked(found, len(texts))


class RecordedEmbedder:
    """Vectors from a ``recorded-vectors/1`` file, addressed by the hash of the text."""

    def __init__(self, path):
        doc = json.loads(Path(path).read_text(encoding="utf-8"))
        if doc.get("schema") != RECORDED_SCHEMA:
            raise EmbedError("RECORDED_VECTORS_SCHEMA_INVALID")
        self.model_id, self._rows = doc["model"], doc["vectors"]

    def embed(self, texts):
        missing = [t for t in texts if text_key(t) not in self._rows]
        if missing:
            raise EmbedError(f"VECTOR_NOT_RECORDED: {len(missing)} of {len(texts)}")
        return _checked([_unpack(self._rows[text_key(t)]) for t in texts], len(texts))


def record(embedder, texts, path, *, note=""):
    """Embed texts once and write them as a recorded file: hashes and vectors, never the texts."""
    texts = list(dict.fromkeys(texts))
    rows = {text_key(t): _pack(v) for t, v in zip(texts, _checked(embedder.embed(texts), len(texts)), strict=True)}
    _write(path, {"schema": RECORDED_SCHEMA, "model": embedder.model_id, "note": note, "vectors": rows})


# ---------------------------------------------------------------- the cache


def cache_dir(environ=None):
    environ = os.environ if environ is None else environ
    if environ.get(CACHE_ENV):
        return Path(environ[CACHE_ENV])
    base = environ.get("XDG_CACHE_HOME") or Path.home() / ".cache"
    return Path(base) / "editing-skill-library"


class VectorCache:
    """Card vectors of one model in one file, addressed by the text that was embedded.

    A changed card is embedded again, the others are not. A file that cannot be read, or whose vectors
    do not fit the model any more, is rebuilt; a folder that cannot be written costs only the reuse.
    """

    def __init__(self, embedder, directory=None):
        self.embedder = embedder
        name = "".join(c if c.isalnum() or c in ".-" else "_" for c in embedder.model_id)
        digest = hashlib.sha256(embedder.model_id.encode("utf-8")).hexdigest()[:8]
        self.path = Path(directory or cache_dir()) / "vectors" / f"{name}-{digest}.json"
        self.stats = {"reused": 0, "embedded": 0, "saved": None}

    def _load(self):
        try:
            doc = json.loads(self.path.read_text(encoding="utf-8"))
            if doc["schema"] != CACHE_SCHEMA or doc["model"] != self.embedder.model_id:
                return {}
            return {k: unit(_unpack(v)) for k, v in doc["vectors"].items()}
        except (OSError, ValueError, KeyError, TypeError, AttributeError, struct.error, EmbedError):
            return {}

    def embed(self, texts, size=None):
        """The vectors of the texts; kept ones that do not have ``size`` numbers are embedded again."""
        texts, held = list(texts), self._load()
        held = {k: v for k, v in held.items() if size in (None, len(v))}
        missing = [t for t in dict.fromkeys(texts) if text_key(t) not in held]
        if missing:
            fresh = _checked(self.embedder.embed(missing), len(missing))
            kept = {len(held[text_key(t)]) for t in texts if text_key(t) in held}
            if kept - {len(fresh[0])}:  # the model changed its size under the same name
                missing = list(dict.fromkeys(texts))
                fresh = _checked(self.embedder.embed(missing), len(missing))
            held.update({text_key(t): v for t, v in zip(missing, fresh, strict=True)})
        rows = {text_key(t): held[text_key(t)] for t in texts}
        self.stats = {"reused": len(rows) - len(missing), "embedded": len(missing), "saved": None}
        if missing:
            packed = {k: _pack(v) for k, v in rows.items()}
            try:
                _write(self.path, {"schema": CACHE_SCHEMA, "model": self.embedder.model_id, "vectors": packed})
                self.stats["saved"] = True
            except OSError:
                self.stats["saved"] = False
        return [rows[text_key(t)] for t in texts]


# ---------------------------------------------------------------- from the settings


def from_settings(settings, *, transport=None, environ=None):
    """The embedder the project settings name, or ``None``."""
    row = settings.get("embedder")
    if row is None:
        return None
    if row["kind"] == "recorded":
        return RecordedEmbedder(row["path"])
    if row["kind"] == "openai-compatible":
        return EndpointEmbedder(
            row["provider"],
            row["model"],
            settings=settings,
            transport=transport,
            environ=environ,
            region=row.get("region"),
        )
    from harness.intent import retrieve

    return retrieve.SentenceTransformerEmbedder(row.get("model") or "Qwen/Qwen3-Embedding-0.6B")
