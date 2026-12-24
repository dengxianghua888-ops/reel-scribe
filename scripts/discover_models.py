#!/usr/bin/env python3
"""Confirm catalog model IDs against each provider's model-list endpoint.

Runs only for providers whose credential variable is set; others are reported as skipped.
Never prints or stores credential values. ``--write`` upgrades confirmed entries to
``api-listed``; IDs listed by a provider but absent from the catalog are reported, not added.
"""

import argparse
import datetime as dt
import json
import sys
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from harness import api_keys  # noqa: E402
from harness.models import catalog  # noqa: E402


def list_ids(provider, base_url, secret, timeout=30):
    headers = dict(provider.get("extra_headers", {}))
    if secret is not None:
        if "anthropic-messages" in provider["protocols"] and provider["id"] == "anthropic":
            headers["x-api-key"] = secret.reveal()
        else:
            headers["authorization"] = "Bearer " + secret.reveal()
    req = urllib.request.Request(base_url.rstrip("/") + provider["list_models_path"], headers=headers)
    with urllib.request.urlopen(req, timeout=timeout) as response:
        payload = json.loads(response.read().decode("utf-8"))
    return [row["id"] for row in payload.get("data", []) if isinstance(row, dict) and "id" in row]


def discover(doc, *, environ=None, fetch=list_ids, region=None, today=None, providers=None):
    today = today or dt.date.today().isoformat()
    report = []
    for prov in doc["providers"]:
        if providers and prov["id"] not in providers:
            continue
        env = prov.get("credential_env")
        if prov["id"] == "local":
            report.append({"provider": "local", "status": "skipped-local"})
            continue
        secret = api_keys.lookup(env, environ) if env else None
        if secret is None:
            report.append({"provider": prov["id"], "status": "skipped-no-credential", "credential_env": env})
            continue
        base = prov["base_urls"].get(region) if region else next(iter(prov["base_urls"].values()))
        try:
            ids = fetch(prov, base, secret)
        except Exception as exc:  # report and continue with other providers
            report.append({"provider": prov["id"], "status": "error", "error": type(exc).__name__})
            continue
        doc, row = catalog.mark_api_listed(doc, prov["id"], ids, today)
        row["status"] = "listed"
        report.append(row)
    return doc, report


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--catalog", default=str(catalog.CATALOG_PATH))
    parser.add_argument("--provider", action="append")
    parser.add_argument("--region")
    parser.add_argument("--write", action="store_true")
    args = parser.parse_args(argv)
    doc = catalog.load(args.catalog)
    doc, report = discover(doc, region=args.region, providers=args.provider)
    if args.write:
        Path(args.catalog).write_text(json.dumps(doc, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
