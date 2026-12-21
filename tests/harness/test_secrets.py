"""Credentials are looked up by name, masked everywhere and never serialised."""

import pickle

import pytest

from harness import secrets


def test_lookup_masks_value_and_refuses_pickle():
    s = secrets.lookup("DEEPSEEK_API_KEY", {"DEEPSEEK_API_KEY": "  sk-test-value  "})
    assert s.reveal() == "sk-test-value"
    assert "sk-test" not in repr(s) and "sk-test" not in str(s) and "DEEPSEEK_API_KEY" in repr(s)
    with pytest.raises(TypeError):
        pickle.dumps(s)


def test_missing_blank_and_invalid_names():
    assert secrets.lookup("OPENAI_API_KEY", {}) is None
    assert secrets.lookup("OPENAI_API_KEY", {"OPENAI_API_KEY": "   "}) is None
    with pytest.raises(secrets.SecretError, match="CREDENTIAL_MISSING:OPENAI_API_KEY"):
        secrets.require("OPENAI_API_KEY", {})
    for bad in ("openai_api_key", "PATH", "X_API_KEY_EXTRA", "A_API_KEY"):
        with pytest.raises(secrets.SecretError):
            secrets.check_name(bad)


def test_presence_reports_names_only_and_headers_are_redacted():
    assert secrets.presence(["DEEPSEEK_API_KEY", "OPENAI_API_KEY"], {"DEEPSEEK_API_KEY": "x"}) == {
        "DEEPSEEK_API_KEY": True,
        "OPENAI_API_KEY": False,
    }
    red = secrets.redact_headers({"Authorization": "Bearer abc", "x-api-key": "k", "content-type": "application/json"})
    assert "abc" not in str(red) and "k" != red["x-api-key"] and red["content-type"] == "application/json"
