"""Provider requests are built from the catalog without credentials; replay never stores headers."""

import json

import pytest

from harness.models import catalog, client


@pytest.fixture(scope="module")
def doc():
    return catalog.load()


TOOL = {
    "name": "pick",
    "description": "choose",
    "parameters": {
        "type": "object",
        "properties": {"id": {"type": "string"}, "note": {"type": "string"}},
        "required": ["id"],
    },
}


def test_strict_schema_round_trip():
    strict = client.to_strict_schema(TOOL["parameters"])
    assert strict["additionalProperties"] is False and set(strict["required"]) == {"id", "note"}
    assert strict["properties"]["note"]["type"] == ["string", "null"]
    assert client.restore_optional({"id": "a", "note": None}, TOOL["parameters"]) == {"id": "a"}


def test_openai_is_asked_through_the_responses_endpoint(doc):
    call = {"type": "function_call", "call_id": "c1", "name": "pick", "arguments": "{\"id\": \"x\"}"}
    thought = {"type": "reasoning", "id": "rs_1", "encrypted_content": "…"}
    said = {"type": "message", "content": [{"type": "output_text", "text": "ok"}]}
    usage = {"input_tokens": 7, "output_tokens": 3, "total_tokens": 10}
    payload = {"model": "m", "status": "completed", "output": [thought, said, call], "usage": usage}
    reply = client.parse("openai-responses", payload)
    assert reply["text"] == "ok" and not reply["truncated"] and client.tokens_of(reply["usage"]) == 10
    assert reply["tool_calls"][0]["arguments"] == {"id": "x"} and reply["tool_calls"][0]["id"] == "c1"

    messages = [{"role": "system", "content": "s"}, {"role": "user", "content": "hi"}, reply["turn"]]
    messages.append({"role": "tool", "tool_call_id": "c1", "content": "done"})
    req = client.ChatRequest(
        "openai/gpt-6-luna", messages, tools=[TOOL], tool_choice="pick", effort="high", max_tokens=99
    )
    http = client.build(doc, req)
    assert http.url.endswith("/v1/responses") and http.credential_env == "OPENAI_API_KEY"
    body = http.body
    assert body["max_output_tokens"] == 99 and body["reasoning"] == {"effort": "high"}
    assert not {"max_tokens", "messages", "reasoning_effort"} & set(body)
    # nothing is stored there, so the turn goes back whole: its reasoning, then the call, then the result
    assert body["store"] is False and body["include"] == ["reasoning.encrypted_content"]
    result = {"type": "function_call_output", "call_id": "c1", "output": "done"}
    assert body["input"] == [*messages[:2], thought, said, call, result]
    assert body["tools"][0]["name"] == "pick" and body["tools"][0]["strict"] is False
    assert body["tool_choice"] == {"type": "function", "name": "pick"}


def test_a_responses_reply_that_was_cut_off_refused_or_failed_is_told_apart():
    cut = {"status": "incomplete", "incomplete_details": {"reason": "max_output_tokens"}, "output": []}
    assert client.parse("openai-responses", cut)["truncated"] is True
    no = {"output": [{"type": "message", "content": [{"type": "refusal", "refusal": "no"}]}]}
    assert client.parse("openai-responses", no)["text"] == "no"
    bad = {"output": [{"type": "function_call", "name": "p", "arguments": "{", "call_id": "c"}]}
    assert client.parse("openai-responses", bad)["tool_calls"][0]["arguments"] is None
    with pytest.raises(client.ClientError, match="PROVIDER_FAILED:server_error"):
        client.parse("openai-responses", {"status": "failed", "error": {"code": "server_error"}, "output": []})


def test_openai_chat_request_maps_effort_and_tools(doc):
    req = client.ChatRequest(
        "openai/gpt-6.2-sol",
        [{"role": "user", "content": "hi"}],
        tools=[TOOL],
        tool_choice="pick",
        effort="high",
        strict=True,
    )
    http = client.build(doc, req, protocol="openai-chat")
    assert http.url.endswith("/chat/completions") and http.credential_env == "OPENAI_API_KEY"
    assert http.body["max_completion_tokens"] == 1024 and "max_tokens" not in http.body
    assert http.body["reasoning_effort"] == "high"
    assert http.body["tools"][0]["function"]["strict"] is True
    assert http.body["tool_choice"] == {"type": "function", "function": {"name": "pick"}}
    assert not any(k.lower() in ("authorization", "x-api-key") for k in http.headers)


def test_deepseek_strict_uses_beta_url_and_effort_levels(doc):
    req = client.ChatRequest(
        "deepseek/deepseek-v4-pro",
        [{"role": "user", "content": "hi"}],
        tools=[TOOL],
        effort="medium",
        strict=True,
        temperature=0.2,
    )
    http = client.build(doc, req)
    assert "/beta" in http.url and http.body["reasoning_effort"] == "high"
    assert "temperature" not in http.body and any(d.startswith("temperature:") for d in http.dropped)


def test_anthropic_messages_shape_and_unmapped_effort(doc):
    req = client.ChatRequest(
        "anthropic/claude-sonnet-5-5",
        [{"role": "system", "content": "be brief"}, {"role": "user", "content": "hi"}],
        tools=[TOOL],
        tool_choice="required",
        effort="low",
        temperature=0.5,
    )
    http = client.build(doc, req)
    assert http.url.endswith("/v1/messages") and http.body["system"] == "be brief"
    assert http.body["tools"][0]["input_schema"] == TOOL["parameters"] and http.body["tool_choice"] == {"type": "any"}
    assert "effort:not-mapped" in http.dropped and "temperature" not in http.body


def test_parse_both_protocols():
    oa = client.parse(
        "openai-chat",
        {
            "model": "m",
            "choices": [
                {
                    "message": {
                        "content": "ok",
                        "tool_calls": [{"function": {"name": "pick", "arguments": "{\"id\": \"x\"}"}}],
                    }
                }
            ],
        },
    )
    assert oa["tool_calls"][0]["arguments"] == {"id": "x"} and oa["model_served"] == "m"
    bad = client.parse(
        "openai-chat", {"choices": [{"message": {"tool_calls": [{"function": {"name": "p", "arguments": "{"}}]}}]}
    )
    assert bad["tool_calls"][0]["arguments"] is None
    an = client.parse(
        "anthropic-messages",
        {
            "model": "c",
            "content": [{"type": "text", "text": "a"}, {"type": "tool_use", "name": "pick", "input": {"id": "y"}}],
        },
    )
    assert an["text"] == "a" and an["tool_calls"][0]["arguments"] == {"id": "y"}


def test_cassette_records_without_headers_and_replays(doc, tmp_path):
    http = client.build(doc, client.ChatRequest("openai/gpt-6.2-sol", [{"role": "user", "content": "hi"}]))
    fake = client.FakeModel([{"model": "gpt", "choices": [{"message": {"content": "hello"}}]}])
    cassette = client.Cassette(tmp_path / "c.jsonl")
    assert client.send(http, fake, cassette=cassette, record=True)["choices"][0]["message"]["content"] == "hello"
    stored = (tmp_path / "c.jsonl").read_text(encoding="utf-8")
    assert "authorization" not in stored.lower() and "headers" not in json.loads(stored.splitlines()[0])
    assert client.send(http, client.FakeModel([]), cassette=client.Cassette(tmp_path / "c.jsonl"))["model"] == "gpt"
    with pytest.raises(client.CassetteMiss):
        client.send(
            client.build(doc, client.ChatRequest("openai/gpt-6.2-sol", [{"role": "user", "content": "other"}])),
            fake,
            cassette=client.Cassette(tmp_path / "c.jsonl"),
        )


def test_live_send_requires_credential_by_name(doc):
    http = client.build(doc, client.ChatRequest("deepseek/deepseek-v4-pro", [{"role": "user", "content": "hi"}]))
    seen = {}

    def transport(h, secret):
        seen["name"] = secret.name
        return {"ok": True}

    with pytest.raises(Exception, match="CREDENTIAL_MISSING:DEEPSEEK_API_KEY"):
        client.send(http, transport, environ={})
    assert client.send(http, transport, environ={"DEEPSEEK_API_KEY": "v"}) == {"ok": True}
    assert seen["name"] == "DEEPSEEK_API_KEY"
