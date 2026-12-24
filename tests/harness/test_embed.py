"""Embedding backends, the vector cache and honest fusion (roadmap batch 7, gap G13).

No embedding model runs here. ``HashingEmbedder`` stands in for one, and the recorded file under test
is made from it: these tests prove the path, not how well any real embedding model retrieves.
"""

import json
import math

import pytest

from harness import api_keys
from harness import config as harness_config
from harness.intent import cards, embed, retrieve, route
from harness.models import client

INDEX = cards.load_index()
TEXTS = [retrieve.doc_text(r) for r in INDEX["entries"]]
QUERIES = ["第二段换个镜头，其他别动", "把这段口播精剪一下", "make a highlight reel of this match"]
HASHING = retrieve.HashingEmbedder(64)


def settings(**changes):
    return {**harness_config.load(environ={}), **changes}


class Counting:
    """An embedder that counts what it was asked and can be told to fail."""

    def __init__(self, inner=HASHING, model_id="counting", fail_after=None):
        self.inner, self.model_id, self.asked, self.fail_after = inner, model_id, [], fail_after

    def embed(self, texts):
        if self.fail_after is not None and len(self.asked) >= self.fail_after:
            raise TimeoutError("the request text would be here: " + str(texts))
        self.asked.append(list(texts))
        return self.inner.embed(texts)


def sized(numbers):
    """One model name, whatever size its vectors have."""
    return Counting(retrieve.HashingEmbedder(numbers), "m")


# ---------------------------------------------------------------- recorded vectors


def test_recorded_vectors_give_the_same_ranking_as_the_model_they_came_from(tmp_path):
    path = tmp_path / "vectors.json"
    embed.record(HASHING, TEXTS + QUERIES, path, note="hashing bigrams, not a model")
    raw = path.read_text(encoding="utf-8")
    assert not any(q in raw for q in QUERIES), "a recorded file holds hashes, never the texts"
    live, replay = (retrieve.Retriever(INDEX, e) for e in (HASHING, embed.RecordedEmbedder(path)))
    for query in QUERIES:
        a, b = live.search(query), replay.search(query)
        assert [c["id"] for c in a["candidates"]] == [c["id"] for c in b["candidates"]]
        assert a["backend"] == b["backend"] == "bm25+hashing-bigram-64"
        for x, y in zip(a["candidates"], b["candidates"], strict=True):
            assert x["score"] == pytest.approx(y["score"], abs=1e-5)


def test_a_request_that_was_not_recorded_falls_back_and_says_so(tmp_path):
    embed.record(HASHING, TEXTS, tmp_path / "v.json")
    found = retrieve.Retriever(INDEX, embed.RecordedEmbedder(tmp_path / "v.json")).search(QUERIES[0])
    plain = retrieve.Retriever(INDEX).search(QUERIES[0])
    assert found["backend"] == "bm25" and found["vector_error"] == "VECTOR_NOT_RECORDED"
    assert found["candidates"] == plain["candidates"] and "vector_error" not in plain


# ---------------------------------------------------------------- the cache


def test_card_vectors_are_embedded_once_and_requests_never_reach_the_disk(tmp_path):
    first, second = Counting(), Counting()
    a = retrieve.Retriever(INDEX, first, embed.VectorCache(first, tmp_path))
    b = retrieve.Retriever(INDEX, second, embed.VectorCache(second, tmp_path))
    assert len(first.asked) == 1 and second.asked == []
    assert [c["id"] for c in a.search(QUERIES[0])["candidates"]] == [
        c["id"] for c in b.search(QUERIES[0])["candidates"]
    ]
    files = [p for p in tmp_path.rglob("*") if p.is_file()]
    assert len(files) == 1
    held = json.loads(files[0].read_text(encoding="utf-8"))["vectors"]
    assert set(held) == {embed.text_key(t) for t in TEXTS}


def test_only_a_changed_card_is_embedded_again(tmp_path):
    embed.VectorCache(HASHING, tmp_path).embed(TEXTS)
    again = Counting(model_id=HASHING.model_id)
    cache = embed.VectorCache(again, tmp_path)
    cache.embed(["新的卡片说明", *TEXTS[1:]])
    assert again.asked == [["新的卡片说明"]] and cache.stats == {"reused": len(TEXTS) - 1, "embedded": 1, "saved": True}


@pytest.mark.parametrize("content", ["", "{", "[]", '{"schema": "vector-cache/1", "model": "other", "vectors": {}}'])
def test_a_broken_cache_file_is_rebuilt(tmp_path, content):
    cache = embed.VectorCache(HASHING, tmp_path)
    cache.path.parent.mkdir(parents=True)
    cache.path.write_text(content, encoding="utf-8")
    assert len(cache.embed(TEXTS[:3])) == 3 and cache.stats["embedded"] == 3
    assert embed.VectorCache(HASHING, tmp_path).embed(TEXTS[:3]) and cache.path.stat().st_size > 100


def test_a_model_that_changed_its_size_under_the_same_name_is_embedded_afresh(tmp_path):
    embed.VectorCache(sized(32), tmp_path).embed(TEXTS[:3])
    rows = embed.VectorCache(sized(64), tmp_path).embed(TEXTS[:4])
    assert {len(r) for r in rows} == {64}


def test_a_changed_size_is_noticed_even_when_every_card_is_kept(tmp_path):
    embed.VectorCache(sized(32), tmp_path).embed(TEXTS)
    model = sized(64)
    found = retrieve.Retriever(INDEX, model, embed.VectorCache(model, tmp_path))
    assert model.asked == []
    fresh = retrieve.Retriever(INDEX, sized(64)).search(QUERIES[0])
    assert found.search(QUERIES[0]) == fresh and "vector_error" not in fresh
    assert found.search(QUERIES[1])["backend"] == "bm25+m"
    assert model.asked == [[QUERIES[0]], TEXTS, [QUERIES[1]]]
    again = sized(64)  # and the file is good again
    assert "vector_error" not in retrieve.Retriever(INDEX, again, embed.VectorCache(again, tmp_path)).search(QUERIES[0])
    assert again.asked == [[QUERIES[0]]]


def test_a_model_that_never_agrees_with_itself_is_left_out_after_one_try():
    class Unsteady(Counting):
        def embed(self, texts):
            self.asked.append(list(texts))
            return retrieve.HashingEmbedder(32 if len(texts) == 1 else 64).embed(texts)

    model = Unsteady()
    found = retrieve.Retriever(INDEX, model)
    for _ in range(3):
        answer = found.search(QUERIES[0])
        assert (answer["backend"], answer["vector_error"]) == ("bm25", "EMBEDDING_SIZE_UNSTABLE")
    assert model.asked == [TEXTS, [QUERIES[0]], TEXTS]


def test_a_folder_that_cannot_be_written_costs_only_the_reuse(tmp_path):
    (tmp_path / "file").write_text("x", encoding="utf-8")
    cache = embed.VectorCache(HASHING, tmp_path / "file")
    assert len(cache.embed(TEXTS[:2])) == 2 and cache.stats["saved"] is False


def test_the_cache_lives_in_the_user_folder_and_never_in_the_repository():
    assert embed.cache_dir({"EDITING_HARNESS_CACHE": "/x"}).as_posix() == "/x"
    assert embed.cache_dir({"XDG_CACHE_HOME": "/c"}).as_posix() == "/c/editing-skill-library"
    assert cards.ROOT not in embed.cache_dir({}).parents


# ---------------------------------------------------------------- the endpoint


def endpoint(answer, provider="deepseek", **changes):
    seen = []

    def reply(http):
        seen.append(http)
        return answer(http.body["input"])

    made = embed.EndpointEmbedder(
        provider, "embedding-x", settings=settings(**changes), transport=client.FakeModel(reply)
    )
    return made, seen


def vectors(texts):
    rows = [{"index": i, "embedding": [3.0, 4.0 + i]} for i in range(len(texts))]
    return {"data": rows[::-1]}


def test_an_endpoint_without_its_key_sends_and_counts_nothing():
    def transport(http, secret):
        raise AssertionError("nothing may be sent")

    made = embed.EndpointEmbedder("deepseek", "embedding-x", settings=settings(), transport=transport, environ={})
    with pytest.raises(api_keys.SecretError, match="CREDENTIAL_MISSING"):
        made.embed(["一"])
    assert made.ledger.rows() == []


def test_the_endpoint_batches_restores_the_order_and_counts_what_it_sent():
    made, seen = endpoint(vectors)
    rows = made.embed([str(i) for i in range(70)])
    assert [len(h.body["input"]) for h in seen] == [64, 6] and seen[0].url.endswith("/embeddings")
    assert rows[0] == pytest.approx([0.6, 0.8]) and all(math.isclose(sum(x * x for x in r), 1) for r in rows)
    assert made.ledger.rows()[0]["classes"] == {"utterance": 2} and "authorization" not in str(seen[0].headers).lower()


def test_the_data_policy_holds_for_embeddings_too():
    made, seen = endpoint(vectors, deny={"utterance": ["deepseek"]})
    found = retrieve.Retriever(INDEX, made).search(QUERIES[0])
    assert found["backend"] == "bm25" and found["vector_error"] == "EGRESS_DENIED" and seen == []
    made, seen = endpoint(vectors, provider="local", local_only=True)
    assert len(made.embed(["a"])) == 1 and seen[0].url.startswith("http://127.0.0.1")


@pytest.mark.parametrize(
    "payload",
    [
        {"data": []},
        {"data": [{"index": 1, "embedding": [1.0]}]},
        {"data": [{"index": 0, "embedding": [0.0, 0.0]}]},
        {"data": [{"index": 0, "embedding": [float("nan")]}]},
        {"data": [{"index": 0, "embedding": []}]},
    ],
)
def test_an_answer_that_is_not_a_vector_per_text_is_refused(payload):
    made, _ = endpoint(lambda texts: payload)
    with pytest.raises(embed.EmbedError):
        made.embed(["a"])


# ---------------------------------------------------------------- fusion


class Offset:
    """The same model with a large part common to every text, as many real embedding models have."""

    model_id = "offset"

    def __init__(self, share):
        self.a, self.b = math.sqrt(1 - share), math.sqrt(share)

    def embed(self, texts):
        return [[self.b] + [self.a * x for x in v] for v in HASHING.embed(texts)]


def test_a_model_that_finds_everything_alike_does_not_inflate_the_evidence():
    plain, offset = retrieve.Retriever(INDEX, HASHING), retrieve.Retriever(INDEX, Offset(0.5))
    assert offset.background > 0.45 > plain.background
    for query in QUERIES:
        a = {c["id"]: c["score"] for c in plain.search(query, k=69)["candidates"]}
        b = {c["id"]: c["score"] for c in offset.search(query, k=69)["candidates"]}
        assert set(a) == set(b)
        assert max(abs(a[i] - b[i]) for i in a) < 0.03, query


def test_a_failing_model_changes_nothing_but_the_ranking_and_never_quotes_the_request():
    late = Counting(fail_after=1)
    found = retrieve.Retriever(INDEX, late).search(QUERIES[0])
    assert found["backend"] == "bm25" and found["vector_error"] == "TimeoutError"
    assert QUERIES[0] not in json.dumps(found, ensure_ascii=False)


# ---------------------------------------------------------------- the settings


def test_retrieval_stays_lexical_until_an_embedder_is_configured(tmp_path):
    made = route.make_retriever(settings())
    assert made.backend == "bm25" and made.search(QUERIES[0]).get("vector_error") is None
    embed.record(HASHING, TEXTS + QUERIES, tmp_path / "v.json")
    row = {"kind": "recorded", "path": str(tmp_path / "v.json")}
    made = route.make_retriever(settings(embedder=row), cache_directory=tmp_path / "cache")
    assert made.search(QUERIES[0])["backend"] == "bm25+hashing-bigram-64"
    assert route.route(QUERIES[0], work_exists=True, retriever=made)["decision"]["kind"] in ("route", "disambiguate")


def test_a_configured_embedder_that_cannot_start_is_reported_and_routing_goes_on():
    row = {"kind": "recorded", "path": "/does/not/exist.json"}
    found = route.make_retriever(settings(embedder=row)).search(QUERIES[0])
    assert found["backend"] == "bm25" and found["vector_error"] == "FileNotFoundError" and found["candidates"]


@pytest.mark.parametrize(
    "row",
    ["qwen", {}, {"kind": "magic"}, {"kind": "recorded"}, {"kind": "openai-compatible", "model": "m"}]
    + [{"kind": "local", "key": "x"}, {"kind": "recorded", "path": ""}],
)
def test_a_wrong_embedder_setting_is_refused(row):
    with pytest.raises(harness_config.ConfigError, match="EMBEDDER_INVALID"):
        harness_config.validate({"schema": harness_config.SCHEMA, "embedder": row})
