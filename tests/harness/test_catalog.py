"""The model catalog validates, resolves aliases, tracks retirement and is upgraded only by real listings."""

import copy

import pytest

from harness.models import catalog


@pytest.fixture(scope="module")
def doc():
    return catalog.load()


def test_checked_in_catalog_validates(doc):
    assert catalog.validate(doc)
    providers = {p["id"] for p in doc["providers"]}
    assert {"anthropic", "openai", "deepseek", "dashscope", "google", "local"} <= providers
    assert all(
        p.get("credential_env") is None or p["credential_env"].endswith(("_API_KEY", "_TOKEN"))
        for p in doc["providers"]
    )


def test_alias_resolves_and_status_dates(doc):
    assert catalog.resolve(doc, "deepseek/deepseek-v4-flash")["id"] == "deepseek/deepseek-flash"
    old = catalog.index(doc)["openai/gpt-5"]
    assert catalog.status_on(old, "2026-12-10")["lifecycle"] != "retired"
    assert catalog.status_on(old, "2026-12-11")["lifecycle"] == "retired"
    deprecated = catalog.index(doc)["anthropic/claude-opus-4-5-20251101"]
    warn = catalog.status_on(deprecated, "2027-01-01")["warning"]
    assert warn.startswith("RETIRES_ON:2027-01-22:REPLACE_WITH:anthropic/")


def test_selectable_excludes_retired_aliases_and_untrusted(doc):
    rows = catalog.selectable(doc, "2026-12-14")
    ids = {r["id"] for r in rows}
    assert "openai/gpt-5" not in ids and "deepseek/deepseek-v4-flash" not in ids
    assert all(r["verification"] in doc["trusted_for_matrix"] for r in rows)
    assert {"deepseek/deepseek-v4-pro", "openai/gpt-6.2-sol"} <= ids
    t1 = catalog.selectable(doc, "2026-12-14", tiers={"T1"})
    assert t1 and all(r["prior_tier"] == "T1" for r in t1)


def test_mark_api_listed_upgrades_and_reports_unknown(doc):
    doc = copy.deepcopy(doc)
    catalog.index(doc)["deepseek/deepseek-v4-pro"]["verification"] = "official-snippet"
    updated, report = catalog.mark_api_listed(doc, "deepseek", ["deepseek-v4-pro", "deepseek-v9-secret"], "2026-12-14")
    assert "deepseek/deepseek-v4-pro" in report["confirmed"]
    assert report["listed_not_in_catalog"] == ["deepseek-v9-secret"]
    assert catalog.index(updated)["deepseek/deepseek-v4-pro"]["verification"] == "api-listed"
    assert catalog.index(doc)["deepseek/deepseek-v4-pro"]["verification"] != "api-listed"


@pytest.mark.parametrize(
    "mutate, code",
    [
        (lambda d: d["providers"][0]["base_urls"].update(global_="http://example.com"), "URL"),
        (lambda d: d["providers"][0].update(credential_env="SECRET"), "CREDENTIAL"),
        (lambda d: d["providers"][0]["extra_headers"].update(authorization="Bearer x"), "HEADER"),
        (lambda d: d["models"][0].update(prior_tier="T9"), "TIER"),
        (lambda d: d["models"][0].update(id="wrong/id"), "ID"),
    ],
)
def test_validate_rejects_unsafe_or_inconsistent_entries(doc, mutate, code):
    bad = copy.deepcopy(doc)
    mutate(bad)
    with pytest.raises(catalog.CatalogError, match=code):
        catalog.validate(bad)
