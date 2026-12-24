"""Capability availability (roadmap batch 1.4, M2.5, gap G6) from the runtime's dependency inventory.

The runtime already ships a read-only inventory (``runtime/dependency_discovery.inspect``, also the
``diagnose_installation`` MCP tool). This module turns it into what routing needs:

- ``unavailable``: entries whose own dependencies are blocked, or complex entries whose every atomic
  dependency is blocked; retrieval down-weights them and the task spec lists them as gaps;
- ``degraded``: complex entries with some blocked atomic branches (``raven-speech-edit`` without a
  local ASR binding can still work from an imported transcript); listed, not down-weighted;
- ``recovery``: the inventory's own recovery steps for each blocked entry.

Presence of dependencies is not proof that an operation works on real media: the inventory says so
itself (``DIAGNOSTIC_ONLY_NOT_INSTALLATION_ACCEPTANCE``), and nothing here claims more.
"""

import importlib.util
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
BLOCKED = "DEPENDENCY_BLOCKED"
_GENERIC_RECOVERY = "same Python interpreter"


def empty():
    return {"schema": "capability-availability/0", "source": None, "unavailable": [], "degraded": {}, "recovery": {}}


def _recovery(row):
    steps = [r for r in row.get("recovery") or [] if _GENERIC_RECOVERY not in r]
    return steps or list(row.get("recovery") or [])[:1]


def from_diagnostics(diag):
    atomic, complex_ = diag.get("atomic", {}), diag.get("complex", {})
    unavailable = {k for k, v in atomic.items() if v.get("status") == BLOCKED}
    unavailable |= {k for k, v in complex_.items() if v.get("status") == BLOCKED}
    degraded = {}
    for cid, row in complex_.items():
        if cid in unavailable:
            continue
        blocked = sorted(a for a, status in row.get("atomic_statuses", {}).items() if status == BLOCKED)
        deps = row.get("atomic_dependencies") or []
        if blocked and deps and set(deps) <= set(blocked):
            unavailable.add(cid)
        elif blocked:
            degraded[cid] = blocked
    recovery = {k: _recovery(atomic[k]) for k in sorted(unavailable) if k in atomic}
    for cid, blocked in degraded.items():
        recovery[cid] = sorted({step for a in blocked for step in _recovery(atomic.get(a, {}))})
    return {
        "schema": "capability-availability/0",
        "source": diag.get("schema"),
        "unavailable": sorted(unavailable),
        "degraded": degraded,
        "recovery": recovery,
    }


def diagnose(root=ROOT, **kwargs):
    """Run the runtime's read-only inventory for ``root`` and summarise it."""
    path = Path(root) / "runtime" / "dependency_discovery.py"
    spec = importlib.util.spec_from_file_location("_harness_dependency_discovery", path)
    module = importlib.util.module_from_spec(spec)
    import sys

    runtime_dir = str(path.parent)
    sys.path.insert(0, runtime_dir)  # the inventory imports its runtime siblings
    try:
        spec.loader.exec_module(module)
        return from_diagnostics(module.inspect(Path(root).resolve(), **kwargs))
    finally:
        sys.path.remove(runtime_dir)


# An atomic fallback must reach the same user goal by another route. A card's ``not_when`` is not
# enough: it says "this request is really X" (frame-extract → still-image-render is the opposite
# direction), not "X can stand in".
ATOMIC_FALLBACKS = {
    "speech-transcribe-local": ["transcript-import"],  # no local ASR: import a transcript the user already has
}


def gaps(intents, availability, alternatives=()):
    """Gap rows for the intents a spec plans, with recovery steps and available alternatives.

    ``alternatives`` are ranked scenarios and apply to scenario intents only.
    """
    if not availability:
        return []
    unavailable, degraded = set(availability["unavailable"]), availability["degraded"]
    out = []
    for row in intents:
        targets = [row["target"]] if row["target"] else list(row["candidates"])
        for target in targets:
            if target in unavailable:
                # ranked scenarios can stand in for a scenario, never for an atomic operation
                pool = alternatives if row["kind"] == "scenario" else ATOMIC_FALLBACKS.get(target, ())
                alt = [a for a in pool if a not in unavailable and a != target][:2]
                out.append(
                    {
                        "id": target,
                        "reason": "capability-unavailable",
                        "blocked": [target],
                        "recovery": availability["recovery"].get(target, []),
                        "alternatives": alt,
                    }
                )
            elif target in degraded:
                out.append(
                    {
                        "id": target,
                        "reason": "dependency-degraded",
                        "blocked": degraded[target],
                        "recovery": availability["recovery"].get(target, []),
                        "alternatives": [],
                    }
                )
    seen, unique = set(), []
    for gap in out:
        if gap["id"] not in seen:
            seen.add(gap["id"])
            unique.append(gap)
    return unique
