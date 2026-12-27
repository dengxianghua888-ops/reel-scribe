"""Provider-neutral chat requests, response parsing, cassettes and a scripted fake model.

Nothing here performs a network call unless ``send`` is given a real transport. Tests use the
cassette replay or ``FakeModel``; live runs happen only when a person supplies credentials.
"""

import copy
import hashlib
import json
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path

from harness import api_keys
from harness.models import catalog
from harness.models import strict as strict_schema

EFFORT_LEVELS = ("off", "low", "medium", "high", "max")
REPLY_LIMITS = ("max_tokens", "max_completion_tokens", "max_output_tokens")  # what ``build`` may call the longest reply


class ClientError(ValueError):
    pass


@dataclass
class ChatRequest:
    model_id: str
    messages: list
    tools: list = field(default_factory=list)  # [{"name", "description", "parameters": JSON Schema}]
    tool_choice: str | None = None  # None, "auto", "required" or a tool name
    effort: str | None = None
    max_tokens: int = 1024
    strict: bool = False
    temperature: float | None = None


@dataclass
class HttpRequest:
    url: str
    headers: dict
    body: dict
    protocol: str
    credential_env: str | None
    dropped: list


def to_strict_schema(schema):
    """The strict function-calling form of a schema (see ``strict.StrictForm``).

    For flat answer schemas ``restore_optional`` undoes the null-filling; anything with unions, maps or
    free objects needs ``StrictForm.restore``.
    """
    return strict_schema.StrictForm(schema).schema


def restore_optional(value, original_schema):
    """Drop ``None`` values for properties that were optional in the original schema."""
    if isinstance(value, dict) and isinstance(original_schema, dict):
        props = original_schema.get("properties", {})
        required = set(original_schema.get("required", []))
        out = {}
        for key, item in value.items():
            if item is None and key not in required:
                continue
            out[key] = restore_optional(item, props.get(key, {}))
        return out
    if isinstance(value, list) and isinstance(original_schema, dict):
        return [restore_optional(v, original_schema.get("items", {})) for v in value]
    return value


def _effort_field(entry, effort, dropped):
    if effort is None:
        return {}
    if effort not in EFFORT_LEVELS:
        raise ClientError("EFFORT_INVALID")
    reasoning = entry.get("reasoning") or {}
    param, levels = reasoning.get("param"), reasoning.get("levels") or {}
    if param is None or effort not in levels:
        dropped.append("effort:not-mapped")
        return {}
    return {param: levels[effort]}


def _responses_items(messages):
    """Chat messages as Responses input items. A turn the model took goes back as it came, reasoning included."""
    items = []
    for message in messages:
        if message["role"] == "tool":
            items.append(
                {"type": "function_call_output", "call_id": message["tool_call_id"], "output": message["content"]}
            )
        elif "output" in message:
            items += message["output"]
        else:
            items.append({"role": message["role"], "content": message["content"]})
    return items


def _responses_body(request, tools, effort):
    """Nothing is kept at the provider (``store``), so the reasoning a next step needs is asked for, encrypted."""
    body = {"input": _responses_items(request.messages), "store": False, "include": ["reasoning.encrypted_content"]}
    if effort:
        body["reasoning"] = {"effort": next(iter(effort.values()))}
    if tools:  # "strict" is on when it is left out
        body["tools"] = [
            {"type": "function", "name": n, "description": d, "parameters": p, "strict": bool(request.strict)}
            for n, d, p in tools
        ]
    if request.tool_choice in ("auto", "required"):
        body["tool_choice"] = request.tool_choice
    elif request.tool_choice:
        body["tool_choice"] = {"type": "function", "name": request.tool_choice}
    return body


def build(doc, request, region=None, protocol=None):
    """Translate a ``ChatRequest`` into a provider HTTP request without credentials."""
    entry = catalog.resolve(doc, request.model_id)
    prov = catalog.provider(doc, entry["provider"])
    protocol = protocol or prov["protocols"][0]
    if protocol not in prov["protocols"]:
        raise ClientError("PROTOCOL_UNSUPPORTED:" + protocol)
    urls = prov["base_urls"]
    if request.strict and "strict-beta" in urls and entry.get("strict_schema") == "beta":
        base = urls["strict-beta"]
    else:
        base = urls[region] if region else next(iter(urls.values()))
    dropped = []
    tools = []
    for tool in request.tools:
        params = to_strict_schema(tool["parameters"]) if request.strict else tool["parameters"]
        tools.append((tool["name"], tool.get("description", ""), params))
    limit = "max_output_tokens" if protocol == "openai-responses" else "max_tokens"
    if protocol == "openai-chat" and "openai-responses" in prov["protocols"]:
        limit = "max_completion_tokens"  # OpenAI's own chat endpoint refuses the old name for reasoning models
    body = {"model": entry["api_model"], limit: request.max_tokens}
    if request.temperature is not None:
        if entry.get("sampling_supported") is True or entry.get("sampling_supported") == "unknown":
            body["temperature"] = request.temperature
        else:
            dropped.append("temperature:" + str(entry.get("sampling_supported")))
    effort = _effort_field(entry, request.effort, dropped)
    headers = {"content-type": "application/json"}
    headers.update(prov.get("extra_headers", {}))
    if protocol == "openai-responses":
        body.update(_responses_body(request, tools, effort))
        return HttpRequest(
            base.rstrip("/") + "/responses", headers, body, protocol, prov.get("credential_env"), dropped
        )
    body.update(effort)
    if protocol == "openai-chat":
        body["messages"] = request.messages
        if tools:
            body["tools"] = [
                {
                    "type": "function",
                    "function": dict(
                        {"name": n, "description": d, "parameters": p}, **({"strict": True} if request.strict else {})
                    ),
                }
                for n, d, p in tools
            ]
        if request.tool_choice in ("auto", "required"):
            body["tool_choice"] = request.tool_choice
        elif request.tool_choice:
            body["tool_choice"] = {"type": "function", "function": {"name": request.tool_choice}}
        url = base.rstrip("/") + "/chat/completions"
    else:
        system = [m["content"] for m in request.messages if m["role"] == "system"]
        body["messages"] = [m for m in request.messages if m["role"] != "system"]
        if system:
            body["system"] = "\n\n".join(system)
        if tools:
            body["tools"] = [{"name": n, "description": d, "input_schema": p} for n, d, p in tools]
        if request.tool_choice == "required":
            body["tool_choice"] = {"type": "any"}
        elif request.tool_choice == "auto":
            body["tool_choice"] = {"type": "auto"}
        elif request.tool_choice:
            body["tool_choice"] = {"type": "tool", "name": request.tool_choice}
        url = base.rstrip("/") + ("/messages" if base.rstrip("/").endswith("/v1") else "/v1/messages")
    return HttpRequest(url, headers, body, protocol, prov.get("credential_env"), dropped)


def _call(name, raw, call_id):
    """A tool call whose arguments came as JSON text; ``arguments`` is None when that text is not JSON."""
    try:
        parsed = json.loads(raw) if isinstance(raw, str) else raw
    except json.JSONDecodeError:
        parsed = None
    return {"name": name, "arguments": parsed, "raw_arguments": raw, "id": call_id}


def _read_responses(payload):
    """``(texts, calls, truncated, turn)`` of a Responses API payload."""
    if payload.get("status") == "failed":
        raise ClientError("PROVIDER_FAILED:" + str((payload.get("error") or {}).get("code")))
    output, texts, calls = payload.get("output") or [], [], []
    for item in output:
        if item.get("type") == "function_call":
            calls.append(_call(item.get("name"), item.get("arguments", "{}"), item.get("call_id")))
        elif item.get("type") == "message":
            texts += [part.get("text") or part.get("refusal") or "" for part in item.get("content") or []]
    cut = (payload.get("incomplete_details") or {}).get("reason") == "max_output_tokens"
    return texts, calls, cut, {"role": "assistant", "output": output}


def parse(protocol, payload):
    """Canonical response: text, tool calls with dict arguments, served model, usage."""
    calls, texts, finish, turn = [], [], None, None
    if protocol == "openai-chat":
        choice = (payload.get("choices") or [{}])[0]
        message, finish = choice.get("message") or {}, choice.get("finish_reason")
        turn = {"role": "assistant", **message}
        if message.get("content"):
            texts.append(message["content"])
        for call in message.get("tool_calls") or []:
            fn = call.get("function", {})
            calls.append(_call(fn.get("name"), fn.get("arguments", "{}"), call.get("id")))
    elif protocol == "openai-responses":
        texts, calls, cut, turn = _read_responses(payload)
        finish = "length" if cut else None
    elif protocol == "anthropic-messages":
        finish = payload.get("stop_reason")
        turn = {"role": "assistant", "content": payload.get("content") or []}
        for block in payload.get("content") or []:
            if block.get("type") == "text":
                texts.append(block.get("text", ""))
            elif block.get("type") == "tool_use":
                calls.append(
                    {
                        "name": block.get("name"),
                        "arguments": block.get("input"),
                        "raw_arguments": block.get("input"),
                        "id": block.get("id"),
                    }
                )
    else:
        raise ClientError("PROTOCOL_UNSUPPORTED:" + protocol)
    return {
        "text": "\n".join(texts),
        "tool_calls": calls,
        "model_served": payload.get("model"),
        "usage": payload.get("usage") or {},
        "truncated": finish in ("length", "max_tokens"),
        "turn": turn,  # what a conversation appends before tool results: providers want their own form back
    }


def tokens_of(usage):
    """Input plus output tokens from either protocol's usage block (0 when it reports none)."""
    if isinstance(usage.get("total_tokens"), int):
        return usage["total_tokens"]
    names = ("prompt_tokens", "completion_tokens", "input_tokens", "output_tokens")
    return sum(usage[n] for n in names if isinstance(usage.get(n), int))


def request_key(http):
    canonical = json.dumps({"url": http.url, "body": http.body}, sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


class CassetteMiss(KeyError):
    pass


class Cassette:
    """JSON-lines record/replay keyed by URL and body; headers (and credentials) are never stored."""

    def __init__(self, path):
        self.path = Path(path)
        self.entries = {}
        if self.path.exists():
            for line in self.path.read_text(encoding="utf-8").splitlines():
                if line.strip():
                    row = json.loads(line)
                    self.entries[row["key"]] = row

    def replay(self, http):
        key = request_key(http)
        if key not in self.entries:
            raise CassetteMiss(key)
        return copy.deepcopy(self.entries[key]["response"])

    def record(self, http, response):
        key = request_key(http)
        row = {"key": key, "url": http.url, "body": http.body, "response": response}
        self.entries[key] = row
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.path.open("a", encoding="utf-8") as stream:
            stream.write(json.dumps(row, ensure_ascii=False, sort_keys=True) + "\n")


class FakeModel:
    """Scripted responder for offline tests: a list of payloads or a callable(http) -> payload."""

    def __init__(self, script):
        self.script = script
        self.calls = []

    def __call__(self, http):
        self.calls.append(http)
        if callable(self.script):
            return self.script(http)
        if not self.script:
            raise ClientError("FAKE_SCRIPT_EXHAUSTED")
        return self.script.pop(0)


def urllib_transport(timeout=120):
    def transport(http, secret):
        headers = dict(http.headers)
        if secret is not None:
            if http.protocol == "anthropic-messages":
                headers["x-api-key"] = secret.reveal()
            else:
                headers["authorization"] = "Bearer " + secret.reveal()
        data = json.dumps(http.body).encode("utf-8")
        req = urllib.request.Request(http.url, data=data, headers=headers, method="POST")
        with urllib.request.urlopen(req, timeout=timeout) as response:
            return json.loads(response.read().decode("utf-8"))

    return transport


def send(http, transport, *, environ=None, cassette=None, record=False, sending=None):
    """Send through ``transport``; with a cassette, replay first and optionally record misses.

    ``transport`` is called as ``transport(http, secret)`` for live transports or ``transport(http)``
    for a ``FakeModel``. Credentials are looked up by variable name at call time only. ``sending()`` is
    called when a request goes out: not for a replay, and not when the credential is missing.
    """
    if cassette is not None:
        try:
            return cassette.replay(http)
        except CassetteMiss:
            if not record:
                raise
    args = (http,)
    if not isinstance(transport, FakeModel):
        args += (api_keys.require(http.credential_env, environ) if http.credential_env else None,)
    if sending is not None:
        sending()
    payload = transport(*args)
    if cassette is not None and record:
        cassette.record(http, payload)
    return payload
