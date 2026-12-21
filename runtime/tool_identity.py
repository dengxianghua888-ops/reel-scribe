"""Bounded tool executable-chain observation, never a general shell parser.

Only native binaries or exact two-line /bin/sh exec wrappers are recognized.
Identity does not certify shared libraries, plugins, model files or provenance.

Hashing cost (engineering plan 3.4): a run hashes every file of the chain in full when it starts and
when it ends. In between, ``trust_unchanged=True`` compares each file's
``(device, inode, size, mtime_ns, ctime_ns)`` with the state seen at its last full hash and hashes
again only when one of them differs. Threat model: a process with the same permissions that replaces a
file without changing any of those five values is not detected between the start and end checks;
the end-of-run full hash still catches any replacement whose bytes differ at that moment.
"""

import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import threading

_STATE_LOCK = threading.Lock()
_STATE_DIGESTS = {}  # resolved path -> (stat key, sha256) from the last full hash
_VERSIONS = {}  # resolved binary sha256 -> (returncode, first stdout line)
FULL_HASHES = [0]  # full-file hashes in this process, for tests and telemetry
VERSION_PROBES = [0]  # "-version" subprocesses started in this process


def _stat_key(path):
    st = os.stat(path)
    return (st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns, st.st_ctime_ns)


def digest(path, trust_unchanged=False):
    """SHA-256 of a file. With ``trust_unchanged`` an unchanged file state reuses the last full hash."""
    key = _stat_key(path)
    name = str(path)
    if trust_unchanged:
        with _STATE_LOCK:
            seen = _STATE_DIGESTS.get(name)
        if seen is not None and seen[0] == key:
            return seen[1]
    h = hashlib.sha256()
    with Path(path).open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            h.update(chunk)
    value = h.hexdigest()
    with _STATE_LOCK:
        FULL_HASHES[0] += 1
        # Remember the state only when it did not move while the bytes were read.
        if _stat_key(path) == key:
            _STATE_DIGESTS[name] = (key, value)
        else:
            _STATE_DIGESTS.pop(name, None)
    return value


def native_kind(header):
    if header[:4] == b"\x7fELF":
        return "elf"
    if header[:4] in [
        bytes.fromhex(x)
        for x in ["feedface", "feedfacf", "cefaedfe", "cffaedfe", "cafebabe", "bebafeca", "cafebabf", "bfbafeca"]
    ]:
        return "mach-o"
    return None


def inspect_tool(path, max_wrappers=8, run_version=True, trust_unchanged=False):
    """Return explicit observations; unsupported chains never get executed.

    Version is invoked on the resolved binary only, with argv=[binary,-version].
    Normal caller execution routing remains the originally configured path.
    """
    report = {
        "schema": "tool-executable-chain/1",
        "requested_path": str(path),
        "status": "UNRESOLVED",
        "chain": [],
        "version": None,
        "version_probe": "NOT_RUN",
        "scope": "executable chain only; not dynamic dependencies or authenticity",
    }
    try:
        if type(max_wrappers) is not int or not 0 <= max_wrappers <= 32:
            raise ValueError("INVALID_WRAPPER_LIMIT")
        current, seen, wrappers = Path(path), set(), 0
        if not current.is_absolute():
            raise ValueError("ABSOLUTE_TOOL_PATH_REQUIRED")
        while True:
            resolved = current.resolve(strict=True)
            if resolved in seen:
                raise ValueError("TOOL_WRAPPER_CYCLE")
            seen.add(resolved)
            if not resolved.is_file():
                raise ValueError("TOOL_NOT_FILE")
            row = {"requested_path": str(current), "path": str(resolved), "sha256": digest(resolved, trust_unchanged)}
            report["chain"].append(row)
            with resolved.open("rb") as stream:
                header = stream.read(65537)
            kind = native_kind(header)
            if kind:
                row["kind"] = kind
                if not os.access(resolved, os.X_OK):
                    raise ValueError("TOOL_NOT_EXECUTABLE")
                report["resolved_binary"] = {"path": str(resolved), "sha256": row["sha256"], "kind": kind}
                break
            row["kind"] = "script-or-unrecognized-file"
            if len(header) > 65536:
                raise ValueError("TOOL_SCRIPT_TOO_LARGE")
            try:
                script = header.decode("utf-8")
            except UnicodeDecodeError:
                raise ValueError("UNSUPPORTED_TOOL_FILE")
            # No $, backticks or backslashes in target: quoted shell expansion
            # cannot be mistaken for a literal filesystem target.
            match = re.fullmatch(r'#!/bin/sh\nexec "(/[^"\n\r$`\\]*)" "\$@"\n?', script)
            if not match:
                raise ValueError("UNRESOLVED_COMPLEX_WRAPPER")
            if wrappers >= max_wrappers:
                raise ValueError("TOOL_WRAPPER_DEPTH_EXCEEDED")
            if not os.access(resolved, os.X_OK):
                raise ValueError("TOOL_NOT_EXECUTABLE")
            interpreter = Path("/bin/sh").resolve(strict=True)
            row.update(
                kind="literal-exec-wrapper",
                target=match.group(1),
                interpreter={"path": str(interpreter), "sha256": digest(interpreter, trust_unchanged)},
            )
            current = Path(match.group(1))
            wrappers += 1
        if run_version:
            # The version text is a function of the binary's bytes: a successful probe is reused for
            # the same verified SHA-256 within this process instead of starting the binary again.
            binary_sha = report["resolved_binary"]["sha256"]
            with _STATE_LOCK:
                known = _VERSIONS.get(binary_sha)
            if known is None:
                completed = subprocess.run(
                    [report["resolved_binary"]["path"], "-version"],
                    capture_output=True,
                    text=True,
                    encoding='utf-8',
                    errors='replace',
                    timeout=15,
                )
                lines = completed.stdout.splitlines()
                known = (completed.returncode, lines[0] if lines else None)
                with _STATE_LOCK:
                    VERSION_PROBES[0] += 1
                    if completed.returncode == 0 and lines:
                        _VERSIONS[binary_sha] = known
            # Constant on every call, so two identity reports of the same bytes stay equal.
            report["version_probe_scope"] = "once per binary sha256 per process"
            report["version_probe"] = "SUCCEEDED" if known[0] == 0 and known[1] is not None else "FAILED"
            report["version_returncode"] = known[0]
            if report["version_probe"] == "SUCCEEDED":
                report["version"] = known[1]
        for row in report["chain"]:
            if (
                str(Path(row["requested_path"]).resolve(strict=True)) != row["path"]
                or digest(row["path"], trust_unchanged) != row["sha256"]
            ):
                raise ValueError("TOOL_CHAIN_CHANGED_DURING_OBSERVATION")
            if (
                "interpreter" in row
                and digest(row["interpreter"]["path"], trust_unchanged) != row["interpreter"]["sha256"]
            ):
                raise ValueError("TOOL_INTERPRETER_CHANGED_DURING_OBSERVATION")
        report["status"] = "RESOLVED_EXECUTABLE_CHAIN"
        report["identity_sha256"] = hashlib.sha256(
            json.dumps(report["chain"], sort_keys=True, separators=(",", ":")).encode()
        ).hexdigest()
    except (OSError, RuntimeError, ValueError, subprocess.TimeoutExpired) as exc:
        report["status"] = "UNRESOLVED"
        report["error"] = str(exc)
        report.pop("identity_sha256", None)
    return report
