"""R3 retrieval over capability cards: char-bigram BM25, optional embeddings, priors, adjacency.

BM25 is pure standard library and always available. An embedder (local model or an
OpenAI-compatible endpoint) can be fused in; when it is missing or fails, retrieval stays on
BM25 and reports ``backend: bm25``. Fusion is a convex combination of absolute evidence
rather than reciprocal-rank fusion: RRF flattens score gaps (1/61 vs 1/62),
and max-normalisation turns a weak accidental match into full confidence; the router's
route-or-disambiguate decision needs both the gaps and the absolute level.
"""

import hashlib
import math
import re
from collections import Counter

from harness.intent import normalize as nz

K1, B = 1.2, 0.75
ALPHA = 0.5  # lexical weight when an embedder is present
BM25_HALF = 4.0  # BM25 score that maps to lexical evidence 0.5 (absolute, not max-normalised)
PRIOR_FLOOR = 0.05  # base score for a scenario surfaced by material priors alone
UNAVAILABLE_WEIGHT = 0.5
_ASCII_WORD = re.compile(r"[A-Za-z][A-Za-z0-9.+-]*|\d+(?:\.\d+)?")
_STOP = set("的了把吧呢啊吗个请")
# Words every editing request shares; they carry no scenario signal and only add noise
# ("剪一版" must not pull towards version families). Delivery-mode words (分析, 方案, 导出) are
# consumed by R1 and say nothing about the scenario either. Removed from queries and cards alike.
GENERIC = re.compile(
    r"能不能|可不可以|可以|麻烦|帮我|帮忙|给我|谢谢|辛苦|看着办|随便|一下|一点|一版|一条|一个|一支|一段|"
    r"分析|诊断|评估|点评|方案|思路|建议|导出|出片|渲染|适合|直接|"
    r"[1一](?:版|条|个|支|段)|这些|那些|这个|那个|这条|那条|这段|那段|剪辑|剪|做|弄|处理|成片|短视频|视频|片子|素材"
)


SYNONYMS = {"竖屏": "竖版", "横屏": "横版", "方屏": "方版"}


def tokens(text):
    text = nz.normalize(text)
    for a, b in SYNONYMS.items():
        text = text.replace(a, b)
    text = GENERIC.sub(" ", text.lower())
    out = [w for w in _ASCII_WORD.findall(text)]
    han = re.sub(r"[A-Za-z0-9.+\-\s,.:;!?\"'()~/]+", "|", text)
    for chunk in han.split("|"):
        chunk = "".join(ch for ch in chunk if ch not in _STOP)
        if len(chunk) == 1:
            out.append(chunk)
        out.extend(chunk[i : i + 2] for i in range(len(chunk) - 1))
    return out


# bump when tokenization, stop words or scoring change: index_digest alone does not pin retrieval
VERSION = "0.3.0"

# description clauses that say what an entry is NOT for ("不用于…", "单人口播优先口播 Skill") would
# otherwise count as evidence FOR it; cards carry those cases in ``not_when`` instead
EXCLUSION = re.compile(r"不用于|不适用|不负责|不处理|不自动|不替代|不做|优先.{0,12}Skill|改用|请用|交给")


def positive_description(text):
    clauses = re.split(r"(?<=[；;。，,])", text)
    return "".join(c for c in clauses if not EXCLUSION.search(c))


def doc_text(row):
    return " ".join([row["summary"], positive_description(row["description"])] + list(row.get("use_when", [])))


class BM25:
    def __init__(self, rows):
        self.ids = [r["id"] for r in rows]
        self.docs = [Counter(tokens(doc_text(r))) for r in rows]
        self.lengths = [sum(d.values()) for d in self.docs]
        self.avg = sum(self.lengths) / max(1, len(self.lengths))
        df = Counter()
        for d in self.docs:
            df.update(d.keys())
        n = len(self.docs)
        self.idf = {t: math.log(1 + (n - f + 0.5) / (f + 0.5)) for t, f in df.items()}

    def scores(self, query):
        q = Counter(tokens(query))
        out = {}
        for cid, doc, length in zip(self.ids, self.docs, self.lengths, strict=True):
            s = 0.0
            for term, qf in q.items():
                f = doc.get(term)
                if f:
                    s += self.idf[term] * f * (K1 + 1) / (f + K1 * (1 - B + B * length / self.avg))
            out[cid] = s
        return out


class HashingEmbedder:
    """Deterministic char-bigram hashing vectors: a dependency-free stand-in for tests."""

    def __init__(self, dims=256):
        self.dims = dims
        self.model_id = "hashing-bigram-" + str(dims)

    def embed(self, texts):
        vectors = []
        for text in texts:
            v = [0.0] * self.dims
            for t in tokens(text):
                h = int(hashlib.md5(t.encode("utf-8")).hexdigest(), 16)
                v[h % self.dims] += 1.0 if (h >> 8) & 1 else -1.0
            norm = math.sqrt(sum(x * x for x in v)) or 1.0
            vectors.append([x / norm for x in v])
        return vectors


class SentenceTransformerEmbedder:
    """Local embedding model (default ``Qwen/Qwen3-Embedding-0.6B``); requires the retrieval extra."""

    def __init__(self, model_id="Qwen/Qwen3-Embedding-0.6B"):
        from sentence_transformers import SentenceTransformer  # optional dependency

        self.model_id = model_id
        self._model = SentenceTransformer(model_id)

    def embed(self, texts):
        return [list(map(float, v)) for v in self._model.encode(list(texts), normalize_embeddings=True)]


def _cos(a, b):
    return sum(x * y for x, y in zip(a, b, strict=True))


class Retriever:
    def __init__(self, index, embedder=None):
        self.rows = {r["id"]: r for r in index["entries"]}
        self.bm25 = BM25(index["entries"])
        self.embedder = embedder
        self.backend = "bm25"
        self._vectors = None
        if embedder is not None:
            try:
                self._vectors = dict(
                    zip(self.rows, embedder.embed([doc_text(r) for r in self.rows.values()]), strict=True)
                )
                self.backend = "bm25+" + getattr(embedder, "model_id", "embedder")
            except Exception:  # fall back to BM25 only
                self.embedder, self._vectors = None, None

    def search(self, query, k=5, priors=None, unavailable=(), layers=None):
        bm = self.bm25.scores(query)
        candidates = [cid for cid in self.rows if layers is None or self.rows[cid]["layer"] in layers]
        combined = {c: bm[c] / (bm[c] + BM25_HALF) for c in candidates}
        if self._vectors is not None:
            try:
                qv = self.embedder.embed([query])[0]
                for c in candidates:
                    combined[c] = ALPHA * combined[c] + (1 - ALPHA) * max(0.0, _cos(qv, self._vectors[c]))
            except Exception:
                pass
        priors = priors or {}
        final = {}
        for c in candidates:
            s = combined[c]
            if s <= 0 and priors.get(c, 1.0) > 1.0:
                s = PRIOR_FLOOR  # material evidence alone can surface a scenario
            if s <= 0:
                continue
            s *= priors.get(c, 1.0)
            if c in unavailable:
                s *= UNAVAILABLE_WEIGHT
            final[c] = s
        top = sorted(final, key=lambda c: -final[c])[:k]
        results = [
            {
                "id": c,
                "score": round(final[c], 6),
                "source": "retrieval",
                "bm25": round(bm[c], 4),
                "available": c not in unavailable,
            }
            for c in top
        ]
        present = set(top)
        for row in list(results):
            for adj in self.rows[row["id"]].get("not_when", []):
                target = adj["go_to"]
                if target not in present and (layers is None or self.rows[target]["layer"] in layers):
                    present.add(target)
                    results.append(
                        {
                            "id": target,
                            "score": 0.0,
                            "source": "adjacent:" + row["id"],
                            "bm25": round(bm.get(target, 0.0), 4),
                            "available": target not in unavailable,
                        }
                    )
        return {"backend": self.backend, "candidates": results}
