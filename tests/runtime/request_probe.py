"""Run an operation only as far as its first top-level field check.

Every loaded binding of ``exact_keys`` is swapped for a recorder. When the
recorder sees the request object itself it runs the real check and then stops
the operation, so no file is read and nothing is written. generation-task and
model-text check their field sets with their own tables; the store and profile
constructors they reach next are swapped for the same stop. Every module is
restored afterwards.
"""

import importlib
import sys

import contract_core
import generation_dispatch
import model_text_dispatch
import operations


class Stop(Exception):
    """The request passed the operation's first field check."""


REAL = contract_core.exact_keys
for _row in operations.OPERATIONS:
    importlib.import_module(_row.module)

_STOPPED = (
    (generation_dispatch, 'GenerationStore'),
    (model_text_dispatch, 'TextCallStore'),
    (model_text_dispatch, 'ProfileRegistry'),
)


def _stop(*args, **kwargs):
    raise Stop()


def first_check(request):
    """('pass', None) when the first field check accepts the request, else ('reject', message)."""

    def recorder(obj, allowed, required=()):
        if obj is request or (isinstance(obj, dict) and obj == request):
            REAL(obj, allowed, required)
            raise Stop()
        return REAL(obj, allowed, required)

    swapped = []
    for module in list(sys.modules.values()):
        try:
            bound = vars(module).get('exact_keys')
        except TypeError:
            continue
        if bound is REAL and module is not contract_core:
            swapped.append((module, 'exact_keys', bound))
            module.exact_keys = recorder
    for module, name in _STOPPED:
        swapped.append((module, name, getattr(module, name)))
        setattr(module, name, _stop)
    try:
        row = operations.find(request.get('operation'))
        if row is None:
            return 'reject', 'UNSUPPORTED_OPERATION'
        function = getattr(importlib.import_module(row.module), row.function)
        try:
            function(request, None, None)
        except Stop:
            return 'pass', None
        except (ValueError, TypeError, KeyError) as exc:
            return 'reject', str(exc)
        raise AssertionError('operation finished without reaching its field check: ' + row.name)
    finally:
        for module, name, value in reversed(swapped):
            setattr(module, name, value)
