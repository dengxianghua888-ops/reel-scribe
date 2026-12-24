"""Discovery skips missing keys, the secret scan catches key shapes, generated files are fresh."""

import importlib.util
import json
import subprocess
import sys
from pathlib import Path

from harness.models import catalog

ROOT = Path(__file__).resolve().parents[2]


def _load(name):
    spec = importlib.util.spec_from_file_location(name, ROOT / "scripts" / (name + ".py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_discover_skips_without_credentials_and_reports_errors_by_type():
    disc = _load("discover_models")
    doc = catalog.load()
    calls = []

    def fetch(provider, base, secret):
        calls.append((provider["id"], secret.name))
        if provider["id"] == "openai":
            raise TimeoutError("network detail that must not leak")
        return ["deepseek-v4-pro", "deepseek-flash"]

    env = {"DEEPSEEK_API_KEY": "x", "OPENAI_API_KEY": "y"}
    updated, report = disc.discover(doc, environ=env, fetch=fetch, today="2026-12-14")
    status = {r["provider"]: r["status"] for r in report}
    assert (
        status["deepseek"] == "listed"
        and status["openai"] == "error"
        and status["anthropic"] == "skipped-no-credential"
    )
    assert status["local"] == "skipped-local"
    assert {c[0] for c in calls} == {"deepseek", "openai"}
    assert "network detail" not in str(report)
    assert catalog.index(updated)["deepseek/deepseek-v4-pro"]["verification"] == "api-listed"


def test_secret_scan_flags_key_shapes_and_env_files(tmp_path):
    scan = _load("check_no_secrets")
    fake = "sk-" + "a1B2" * 10
    (tmp_path / "leak.py").write_text("KEY = '" + fake + "'\n", encoding="utf-8")
    (tmp_path / "ok.py").write_text("KEY = '" + fake + "'  # secret-scan: allow\n", encoding="utf-8")
    (tmp_path / ".env.local").write_text("X=1\n", encoding="utf-8")
    (tmp_path / ".env.example").write_text("DEEPSEEK_API_KEY=\n", encoding="utf-8")
    findings, allowed = scan.scan(sorted(tmp_path.iterdir()), root=tmp_path)
    kinds = {(f["path"], f["kind"]) for f in findings}
    assert ("leak.py", "openai-or-deepseek-style") in kinds and (".env.local", "env-file-committed") in kinds
    assert not any(f["path"] in ("ok.py", ".env.example") for f in findings)
    assert allowed and allowed[0]["path"] == "ok.py"


def test_env_example_has_names_only():
    lines = [l for l in (ROOT / ".env.example").read_text(encoding="utf-8").splitlines() if l and not l.startswith("#")]
    assert lines and all(l.endswith("=") for l in lines)


def test_generated_files_are_fresh_and_valid():
    for args in (
        ["scripts/build_capability_index.py", "--check"],
        ["scripts/generate_route_cases.py", "--check"],
        ["scripts/validate_evals.py"],
    ):
        out = subprocess.run([sys.executable, *args], cwd=ROOT, capture_output=True, text=True)
        assert out.returncode == 0, out.stdout + out.stderr


def test_route_cli_prints_valid_task_spec():
    out = subprocess.run(
        [sys.executable, "scripts/route.py", "把第二段音量调大 3dB", "--material", "talking", "--spec"],
        cwd=ROOT,
        capture_output=True,
        text=True,
    )
    assert out.returncode == 0, out.stderr
    spec = json.loads(out.stdout)
    assert spec["schema"] == "task-spec/1" and spec["complexity"] == "fast"
