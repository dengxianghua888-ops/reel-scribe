"""Request-contract primitives shared by every runtime operation.

Standard library only; imports no other runtime module.
"""

import hashlib
import json
import math
from pathlib import Path
import re
from fractions import Fraction


_CODE = re.compile(r'[A-Z][A-Z0-9_]*[A-Z0-9]')


def error_code(message):
    """The leading upper-case code of an error message, or None."""
    head = str(message).split(':', 1)[0].strip()
    return head if _CODE.fullmatch(head) else None


class ContractError(ValueError):
    """A request or input the runtime refuses.

    ``str(error)`` is the message receipts have always carried; callers match on it.
    The keyword fields add structure without changing it: ``code`` (the message's
    leading code unless given), ``path`` (where the offending value sits, when
    known), ``hint`` (what to change), ``retryable`` (True when the same intent may
    succeed after re-reading state, False when the request itself must change,
    None when unknown) and ``details`` (a small JSON object such as field names).
    """

    def __init__(self, message, *, code=None, path=None, hint=None, retryable=None, details=None):
        super().__init__(message)
        self.code = code or error_code(message)
        self.path, self.hint, self.retryable, self.details = path, hint, retryable, details


class OperationCancelled(ContractError):
    pass


# A caller that is a model fills a gap with something plausible unless the refusal says to ask.
ASK_FOR_FILE = (
    'No such file. Use only paths that the user or an earlier result gave. If the user gave this one, say that it is '
    'missing; if nobody did, ask the user for it. Do not try another path.'
)
ASK_FOR_COLOR = (
    'The file does not say how its picture is to be read. Ask the user how it was recorded or exported, and write '
    'caller-declared only once they have said so.'
)


def require(condition, message, **detail):
    if not condition:
        raise ContractError(message, **detail)


def sha256(path):
    h = hashlib.sha256()
    with Path(path).open('rb') as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b''):
            h.update(chunk)
    return h.hexdigest()


def fingerprint(value):
    return hashlib.sha256(
        json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False).encode()
    ).hexdigest()


def number(value, name, minimum=None):
    require(not isinstance(value, bool) and isinstance(value, (int, float)), 'NUMERIC_REQUIRED: ' + name)
    require(math.isfinite(value), 'NONFINITE: ' + name)
    require(minimum is None or value >= minimum, 'OUT_OF_RANGE: ' + name)
    return float(value)


def exact_keys(obj, allowed, required=()):
    require(isinstance(obj, dict), 'OBJECT_REQUIRED', retryable=False)
    unknown = sorted(set(obj) - set(allowed))
    require(
        not unknown,
        'UNKNOWN_FIELDS: ' + ','.join(unknown),
        retryable=False,
        details={'fields': unknown, 'allowed': sorted(set(allowed))},
    )
    missing = sorted(set(required) - set(obj))
    require(not missing, 'MISSING_FIELDS: ' + ','.join(missing), retryable=False, details={'fields': missing})


def error_detail(exc):
    """The structured twin of a failed receipt's ``error`` string.

    ``kind`` says which family the failure belongs to: ``contract`` (a refusal with a
    code), ``cancelled``, ``key`` and ``type`` (a KeyError or TypeError raised outside
    a contract check), ``os``, ``store`` (SQLite) or ``internal`` (a defect). The
    string itself stays in ``error``; nothing here repeats it.
    """
    detail = {}
    if isinstance(exc, OperationCancelled):
        detail = {'code': exc.code or 'CANCELLED', 'kind': 'cancelled', 'retryable': True}
    elif isinstance(exc, ContractError):
        detail = {'code': exc.code or 'CONTRACT_ERROR', 'kind': 'contract'}
        for key in ('path', 'hint', 'retryable', 'details'):
            if getattr(exc, key) is not None:
                detail[key] = getattr(exc, key)
    elif isinstance(exc, KeyError):
        detail = {'code': 'KEY_MISSING', 'kind': 'key', 'details': {'key': str(exc.args[0]) if exc.args else None}}
    elif isinstance(exc, TypeError):
        detail = {'code': 'TYPE_INVALID', 'kind': 'type'}
    elif type(exc).__module__ == 'sqlite3':
        detail = {'code': 'STORE_' + type(exc).__name__.upper(), 'kind': 'store'}
    elif isinstance(exc, OSError):
        import errno

        name = errno.errorcode.get(exc.errno) if exc.errno is not None else None
        detail = {'code': 'OS_' + name if name else 'OS_ERROR', 'kind': 'os'}
    elif isinstance(exc, ValueError):
        detail = {'code': error_code(exc) or 'VALUE_INVALID', 'kind': 'contract'}
    else:
        detail = {'code': 'INTERNAL_ERROR', 'kind': 'internal', 'details': {'exception': type(exc).__name__}}
    code = detail['code']
    if 'retryable' not in detail and code.endswith('_CONFLICT'):
        detail['retryable'] = True
        detail.setdefault('hint', 'Re-read the current version or revision, then send the request again with it.')
    return detail


def write_json(path, value):
    payload = json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False) + '\n'
    with Path(path).open('x', encoding='utf-8') as stream:
        stream.write(payload)


def source(ref, hash_required=True):
    exact_keys(ref, ['path', 'sha256'], ['path', 'sha256'] if hash_required else ['path'])
    if hash_required or 'sha256' in ref:
        require(
            isinstance(ref.get('sha256'), str) and bool(re.fullmatch('[0-9a-f]{64}', ref['sha256'])),
            'SHA256_REQUIRED',
            retryable=False,
            hint='Give the lowercase hexadecimal SHA-256 of the file bytes.',
        )
    require(isinstance(ref['path'], str) and bool(ref['path']), 'SOURCE_PATH_REQUIRED', retryable=False)
    p = Path(ref['path']).expanduser()
    require(p.is_absolute(), 'ABSOLUTE_SOURCE_PATH_REQUIRED', retryable=False)
    p = p.resolve()
    require(p.is_file(), 'SOURCE_NOT_FOUND: ' + str(p), hint=ASK_FOR_FILE)
    digest = sha256(p)
    require(not ref.get('sha256') or ref['sha256'] == digest, 'SOURCE_HASH_MISMATCH: ' + str(p))
    return {'path': str(p), 'sha256': digest, 'bytes': p.stat().st_size}


VERIFIED_JSON_LIMIT = 32 * 1024 * 1024


def verified_json(ref, label, limit=VERIFIED_JSON_LIMIT):
    """Hash and parse one bounded buffer instead of re-reading a verified path.

    Two pathname observations cannot detect a replacement that is restored
    before the second hash; the parsed bytes themselves must match the hash.
    """
    artifact = source(ref)
    require(artifact['bytes'] <= limit, label + '_FILE_TOO_LARGE')
    with open(artifact['path'], 'rb') as stream:
        payload = stream.read(limit + 1)
    require(len(payload) <= limit, label + '_FILE_TOO_LARGE')
    require(hashlib.sha256(payload).hexdigest() == artifact['sha256'], 'SOURCE_HASH_MISMATCH: ' + artifact['path'])
    artifact['bytes'] = len(payload)
    try:
        data = json.loads(payload.decode('utf-8'))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ContractError(label + '_JSON_INVALID') from exc
    return artifact, data


def frame_rate(value):
    """Parse an ffprobe rational; missing, malformed or '0/0' rates are unknown (0)."""
    try:
        return Fraction(str(value))
    except (TypeError, ValueError, ZeroDivisionError):
        return Fraction(0)


def span(start, end, duration):
    a, b = number(start, 'start', 0), number(end, 'end', 0)
    require(a < b <= duration + 0.000001, 'SOURCE_RANGE_INVALID')
    return a, b
