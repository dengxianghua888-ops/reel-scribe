"""Provider requests: data policy first, then backoff and health (roadmap batch 7, M6.8 and M6.9)."""

import urllib.error

import pytest

from harness import config as harness_config
from harness.models import catalog, client, egress, gateway

DOC = catalog.load()
MODEL = "deepseek/deepseek-v4-pro"
ANSWER = {"choices": [{"message": {"content": "{}"}, "finish_reason": "stop"}], "usage": {"total_tokens": 12}}


class Clock:
    def __init__(self):
        self.now, self.slept = 0.0, []

    def __call__(self):
        return self.now

    def sleep(self, seconds):
        self.slept.append(round(seconds, 3))
        self.now += seconds


def gate(script, clock=None, settings=None, **options):
    clock = clock or Clock()
    replies = iter(script)

    def answer(http):
        item = next(replies)
        if isinstance(item, BaseException):
            raise item
        return item

    out = gateway.Gateway(
        client.FakeModel(answer),
        doc=DOC,
        settings={**harness_config.load(environ={}), **(settings or {})},
        clock=clock,
        sleep=clock.sleep,
        jitter=lambda: 0.0,
        **options,
    )
    return out, clock


def ask(g, classes=("utterance",), model=MODEL):
    return g.chat(client.ChatRequest(model, [{"role": "user", "content": "hi"}]), classes)


def test_overload_is_retried_with_growing_waits_and_the_answer_resets_the_record():
    g, clock = gate([gateway.HttpStatus(503), TimeoutError(), ANSWER])
    out = ask(g)
    assert out["requests"] == 3 and clock.slept == [1.0, 2.0]
    assert g.health() == {"deepseek": {"status": "healthy", "last_error": None}}
    assert g.ledger.rows()[0]["calls"] == 3, "a request that failed was still sent"


def test_a_stated_wait_is_respected_unless_it_is_too_long():
    g, clock = gate([gateway.HttpStatus(429, retry_after="7"), ANSWER])
    ask(g)
    assert clock.slept == [7.0]
    g, clock = gate([gateway.HttpStatus(429, retry_after="600")])
    with pytest.raises(gateway.ProviderUnavailable, match="PROVIDER_HTTP_429"):
        ask(g)
    assert clock.slept == []


def test_a_provider_that_stays_down_is_left_alone_and_tried_again_later():
    down = [gateway.HttpStatus(500)] * 6
    g, clock = gate([*down, ANSWER])
    for _ in range(2):
        with pytest.raises(gateway.ProviderUnavailable, match="PROVIDER_HTTP_500"):
            ask(g)
    assert g.health()["deepseek"]["status"] == "cooling-down"
    with pytest.raises(gateway.ProviderUnavailable, match="PROVIDER_COOLING_DOWN"):
        ask(g)
    assert g.ledger.rows()[0]["calls"] == 6, "nothing is sent while a provider cools down"
    clock.now += 61
    assert ask(g)["requests"] == 1


@pytest.mark.parametrize("status", [401, 403])
def test_a_refused_key_is_not_retried_and_the_provider_is_not_used_again(status):
    g, clock = gate([gateway.HttpStatus(status), ANSWER])
    with pytest.raises(gateway.ProviderUnavailable, match=f"CREDENTIAL_REFUSED_{status}"):
        ask(g)
    clock.now += 1e6
    with pytest.raises(gateway.ProviderUnavailable, match="COOLING_DOWN"):
        ask(g)
    assert g.health()["deepseek"]["status"] == "no-credential" and clock.slept == []


def test_a_bad_request_is_not_retried_and_says_nothing_about_health():
    g, clock = gate([gateway.HttpStatus(400), ANSWER])
    with pytest.raises(gateway.ProviderUnavailable, match="PROVIDER_HTTP_400"):
        ask(g)
    assert clock.slept == [] and ask(g)["requests"] == 1


def test_a_missing_key_is_reported_without_any_request():
    def transport(http, secret):
        raise AssertionError("nothing may be sent")

    g = gateway.Gateway(transport, doc=DOC, settings=harness_config.load(environ={}), environ={})
    with pytest.raises(gateway.ProviderUnavailable, match="CREDENTIAL_MISSING"):
        ask(g)
    assert g.ledger.rows() == [], "nothing left the machine, so nothing is counted"


def test_a_live_request_is_counted_when_it_goes_out_even_if_no_answer_comes():
    def transport(http, secret):
        assert g.ledger.rows()[0]["calls"] == len(calls) + 1
        calls.append(1)
        raise TimeoutError

    calls, clock = [], Clock()
    settings, key = harness_config.load(environ={}), {"DEEPSEEK_API_KEY": "not-a-key"}
    g = gateway.Gateway(
        transport, doc=DOC, settings=settings, environ=key, clock=clock, sleep=clock.sleep, jitter=lambda: 0.0
    )
    with pytest.raises(gateway.ProviderUnavailable, match="PROVIDER_UNREACHABLE"):
        ask(g)
    assert g.ledger.rows()[0]["calls"] == len(calls) == 3


def test_errors_never_carry_headers_or_bodies():
    error = urllib.error.HTTPError("https://api", 401, "secret-in-message", {"authorization": "Bearer sk-1"}, None)
    g, _ = gate([error])
    with pytest.raises(gateway.ProviderUnavailable) as caught:
        ask(g)
    assert "sk-1" not in str(caught.value) and "secret" not in str(caught.value)
    assert caught.value.__cause__ is None


def test_a_programming_error_is_not_mistaken_for_an_outage():
    class Bug(Exception):
        pass

    g, _ = gate([Bug()])
    with pytest.raises(Bug):
        ask(g)


def test_a_payload_that_is_not_an_answer_counts_as_a_failure():
    g, clock = gate([{"choices": "nonsense"}, ANSWER])
    assert ask(g)["requests"] == 2


def test_data_the_policy_closes_is_refused_before_anything_is_sent():
    g, _ = gate([ANSWER])
    with pytest.raises(egress.EgressDenied, match="EGRESS_DENIED:deepseek:frames"):
        ask(g, ("utterance", "frames"))
    assert g.ledger.rows() == []
    g, _ = gate([ANSWER], settings={"local_only": True})
    with pytest.raises(egress.EgressDenied, match="local-only"):
        ask(g)
    assert g.ledger.rows() == []


def test_tokens_are_read_from_both_protocols():
    assert client.tokens_of({"prompt_tokens": 3, "completion_tokens": 4}) == 7
    assert client.tokens_of({"input_tokens": 3, "output_tokens": 5}) == 8
    assert client.tokens_of({}) == 0
