#!/usr/bin/env python3
"""Fail when tracked files contain credential-like strings or committed .env files.

Scans ``git ls-files`` (or given paths). Patterns cover common provider key formats and private
keys. A line may opt out only with the marker ``secret-scan: allow`` and only for test fixtures
that are clearly fake; such lines are listed in the output.
"""

import json
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PATTERNS = {
    "openai-or-deepseek-style": re.compile(r"\bsk-(?:proj-|ant-)?[A-Za-z0-9_\-]{32,}"),
    "google-api-key": re.compile(r"\bAIza[0-9A-Za-z_\-]{35}\b"),
    "github-token": re.compile(r"\b(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{36}\b|\bgithub_pat_[A-Za-z0-9_]{60,}"),
    "slack-token": re.compile(r"\bxox[baprs]-[A-Za-z0-9-]{10,}"),
    "aws-access-key": re.compile(r"\bAKIA[0-9A-Z]{16}\b"),
    "private-key": re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH |DSA |)PRIVATE KEY-----"),
    "bearer-literal": re.compile(r"(?i)authorization['\"]?\s*[:=]\s*['\"]bearer\s+[A-Za-z0-9._\-]{24,}"),
}
ALLOW = "secret-scan: allow"
SKIP_SUFFIXES = {
    ".png",
    ".jpg",
    ".jpeg",
    ".webp",
    ".gif",
    ".mp4",
    ".mov",
    ".wav",
    ".mp3",
    ".ttc",
    ".ttf",
    ".otf",
    ".zip",
    ".gz",
    ".pdf",
    ".cube",
    ".exr",
    ".npy",
    ".bin",
}


def tracked(root):
    out = subprocess.run(["git", "ls-files", "-z"], cwd=root, capture_output=True, check=True).stdout
    return [root / p for p in out.decode("utf-8").split("\0") if p]


def scan(paths, root=ROOT):
    findings, allowed = [], []
    for path in paths:
        rel = path.relative_to(root).as_posix() if path.is_absolute() else path.as_posix()
        name = Path(rel).name
        if name == ".env" or (name.startswith(".env.") and name != ".env.example"):
            findings.append({"path": rel, "line": 0, "kind": "env-file-committed"})
            continue
        if path.suffix.lower() in SKIP_SUFFIXES or not path.is_file():
            continue
        try:
            text = path.read_text(encoding="utf-8")
        except (UnicodeDecodeError, OSError):
            continue
        for number, line in enumerate(text.splitlines(), 1):
            for kind, pattern in PATTERNS.items():
                if pattern.search(line):
                    row = {"path": rel, "line": number, "kind": kind}
                    (allowed if ALLOW in line else findings).append(row)
    return findings, allowed


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    paths = [Path(p).resolve() for p in argv] if argv else tracked(ROOT)
    findings, allowed = scan(paths)
    print(json.dumps({"findings": findings, "allowed": allowed, "scanned": len(paths)}, indent=1))
    return 1 if findings else 0


if __name__ == "__main__":
    sys.exit(main())
