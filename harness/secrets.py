"""Credential lookup by environment-variable name only.

Values are read from the process environment at call time, never stored in the repository,
never printed and never written to receipts, cassettes or reports. A cloud proxy may inject the
real credential into outgoing requests; in that case a placeholder value is sufficient here.
"""
import os
import re

NAME_RE = re.compile(r"[A-Z][A-Z0-9_]{2,63}_(?:API_KEY|TOKEN)")
SENSITIVE_HEADERS = frozenset({"authorization", "x-api-key", "api-key", "x-goog-api-key",
                               "proxy-authorization", "cookie"})
MASK = "***"


class SecretError(ValueError):
    pass


class Secret:
    """Opaque holder; ``str``/``repr`` never reveal the value and pickling is refused."""

    __slots__ = ("_name", "_value")

    def __init__(self, name, value):
        self._name = name
        self._value = value

    @property
    def name(self):
        return self._name

    def reveal(self):
        return self._value

    def __repr__(self):
        return "Secret(" + self._name + "=" + MASK + ")"

    __str__ = __repr__

    def __reduce__(self):
        raise TypeError("SECRET_NOT_SERIALIZABLE")


def check_name(name):
    if not isinstance(name, str) or not NAME_RE.fullmatch(name):
        raise SecretError("CREDENTIAL_ENV_NAME_INVALID")
    return name


def lookup(name, environ=None):
    """Return a ``Secret`` or ``None`` when the variable is absent or blank."""
    check_name(name)
    value = (os.environ if environ is None else environ).get(name)
    if value is None or not value.strip():
        return None
    return Secret(name, value.strip())


def require(name, environ=None):
    secret = lookup(name, environ)
    if secret is None:
        raise SecretError("CREDENTIAL_MISSING:" + name)
    return secret


def presence(names, environ=None):
    """Report which credential variables are set, without values."""
    return {name: lookup(name, environ) is not None for name in names}


def redact_headers(headers):
    return {k: (MASK if k.lower() in SENSITIVE_HEADERS else v) for k, v in dict(headers).items()}
