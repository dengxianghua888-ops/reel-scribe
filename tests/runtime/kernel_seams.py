"""Test seam for runtime kernel functions.

Operation modules import kernel names at file head, so one function object is
bound in several module namespaces. Replacing it only on ``editing_runtime``
would miss every caller. ``patch_kernel`` replaces it in every loaded module that
holds that same object, the defining kernel module included, so modules imported
later during the test read the replacement too. ``kernel_patch`` is the same
seam as a context manager for unittest-style tests.
"""

from contextlib import contextmanager
import sys
from unittest import mock


def _holders(name):
    import editing_runtime

    original = getattr(editing_runtime, name)
    holders = []
    for module in list(sys.modules.values()):
        try:
            bound = vars(module).get(name)
        except TypeError:
            continue
        if bound is original:
            holders.append(module)
    names = [module.__name__ for module in holders]
    assert 'editing_runtime' in names and len(names) > 1, names
    return original, holders


def patch_kernel(monkeypatch, name, replacement):
    original, holders = _holders(name)
    for module in holders:
        monkeypatch.setattr(module, name, replacement)
    return original


@contextmanager
def kernel_patch(name, replacement):
    _, holders = _holders(name)
    patches = [mock.patch.object(module, name, replacement) for module in holders]
    for active in patches:
        active.start()
    try:
        yield
    finally:
        for active in reversed(patches):
            active.stop()
