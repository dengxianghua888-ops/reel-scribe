"""What may leave the machine, per provider and data class, and the record of what did (gap G2).

A data class goes out only when the provider's catalog policy or the user's config opens it and the
user has not closed it. ``local_only`` admits only providers served from this machine. The caller
names the classes of every message it sends; the ledger keeps classes and counts, never content.
"""

import threading
from urllib.parse import urlparse

from harness.models import catalog

LOCAL_HOSTS = ("127.0.0.1", "localhost", "::1")


class EgressDenied(ValueError):
    pass


def is_local(provider):
    return all(urlparse(url).hostname in LOCAL_HOSTS for url in provider["base_urls"].values())


def denied_classes(provider, classes, config):
    """The classes that may not go to this provider (empty: allowed)."""
    unknown = set(classes) - set(catalog.DATA_CLASSES)
    if unknown:
        raise EgressDenied("DATA_CLASS_UNKNOWN:" + ",".join(sorted(unknown)))
    if is_local(provider):
        return []
    if config["local_only"]:
        return sorted(classes)
    pid = provider["id"]
    return sorted(
        c
        for c in classes
        if pid in config["deny"].get(c, ()) or not (provider["data_policy"][c] or pid in config["allow"].get(c, ()))
    )


def require(provider, classes, config):
    denied = denied_classes(provider, classes, config)
    if denied:
        why = "local-only" if config["local_only"] else "data-policy"
        raise EgressDenied(f"EGRESS_DENIED:{provider['id']}:{','.join(denied)}:{why}")


class Ledger:
    """Counts of calls per provider and data class, for the report's ``egress`` rows."""

    def __init__(self):
        self._rows, self._lock = {}, threading.Lock()

    def sent(self, provider, classes):
        with self._lock:
            row = self._rows.setdefault(
                provider["id"], {"provider": provider["id"], "local": is_local(provider), "calls": 0, "classes": {}}
            )
            row["calls"] += 1
            for name in classes:
                row["classes"][name] = row["classes"].get(name, 0) + 1

    def rows(self):
        with self._lock:
            return [dict(r, classes=dict(sorted(r["classes"].items()))) for _, r in sorted(self._rows.items())]
