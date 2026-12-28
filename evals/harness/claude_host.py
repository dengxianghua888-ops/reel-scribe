#!/usr/bin/env python3
"""Start one `claude -p` run for E2 or E5. Takes the same arguments as codex_host.py, so a local manifest changes
agent by naming this script in host.command and "claude-json" in host.usage.

From the local manifest (host.env, or arms[].env where arms differ):
  EVAL_CLAUDE_BIN, CLAUDE_CONFIG_DIR     the program, and a configuration directory used for nothing else
  EVAL_CLAUDE_MODEL, EVAL_CLAUDE_EFFORT  full model name and effort; flags, because settings may be ignored
  EVAL_LIBRARY                           the library built by scripts/build_codex_plugin.py; a checkout is refused,
                                         because the agent could read the judges and the expected results in evals/

The run gets the library's entry Skill and MCP server, five built-in tools, and nothing it could learn from another
run. Nobody can answer a question, so a call no rule allows is refused at once. Shell commands run in a sandbox that
writes only to the work directory and has no network; without a working sandbox the run does not start.
"""

import json
import os
from pathlib import Path

from codex_host import _for_arm, compose, library_settings, parser

SERVER = "editing-skill-library"
NEEDED = (
    "EVAL_CLAUDE_BIN",
    "CLAUDE_CONFIG_DIR",
    "EVAL_CLAUDE_MODEL",
    "EVAL_CLAUDE_EFFORT",
    "EVAL_LIBRARY",
    "EDITING_SKILL_TOOL_EXPOSURE",
)
SERVED = (
    "EDITING_SKILL_TOOL_EXPOSURE",
    "EDITING_MCP_GROUPS",
    "EDITING_HARNESS_CONFIG",
    "EDITING_SKILL_HIDE_TOOLS",
    "EDITING_FFMPEG",
    "EDITING_FFPROBE",
)
ISOLATED = {
    "CLAUDE_CODE_DISABLE_AUTO_MEMORY": "1",
    "CLAUDE_CODE_DISABLE_CLAUDE_MDS": "1",
    "CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC": "1",
    "ENABLE_TOOL_SEARCH": "false",
}  # else the tiers differ in how many of their tools are listed at the start
# The sandbox puts a socket with a 33-byte name in TMPDIR, and macOS allows 103 bytes for the whole path (Linux 107).
# Past that every shell command fails, yet the run still ends with exit code 0.
TMPDIR_LIMIT = 70


def check_withheld(library, skills):
    for skill in skills:
        found = sorted(Path(library).rglob(f"{skill}/SKILL.md"))
        if found:
            raise SystemExit(f"CARD_STILL_INSTALLED: {found[0]}; this arm needs its own library without that file")


def main(argv=None):
    a = parser(__doc__).parse_args(argv)
    env = dict(os.environ)
    missing = [name for name in NEEDED if not env.get(name)]
    if missing:
        raise SystemExit("HOST_ENV_MISSING: " + ", ".join(missing))
    if len(os.fsencode(env.get("TMPDIR", ""))) > TMPDIR_LIMIT:
        raise SystemExit(f"TMPDIR_TOO_LONG: {env['TMPDIR']} is over {TMPDIR_LIMIT} bytes; use a shorter --out folder")
    library = Path(env["EVAL_LIBRARY"]).resolve()
    if (library / "evals").exists():
        raise SystemExit(f"LIBRARY_HOLDS_ANSWERS: {library} is a checkout; build it with scripts/build_codex_plugin.py")
    check_withheld(library, _for_arm(a.withhold, a.arm))
    attached = [Path(f).read_text(encoding="utf-8") for f in _for_arm(a.attach, a.arm)]
    prompt = compose(a.prompt_file.read_text(encoding="utf-8"), attached)
    env.update(library_settings(a))
    served = {k: env[k] for k in SERVED if env.get(k)}
    if env["EDITING_SKILL_TOOL_EXPOSURE"] == "atomic":
        (a.workdir / "ops").mkdir()
        served["EDITING_SKILL_WORK_ROOT"] = str(a.workdir / "ops")
    else:
        served["EDITING_SKILL_WORKSPACE"] = str(a.workdir)
    server = {"command": "python3", "args": [str(library / "scripts" / "mcp_server.py")], "env": served}
    settings = {
        "permissions": {
            "allow": [f"mcp__{SERVER}", "Read", f"Edit(/{a.workdir}/**)", f"Skill({library.name}:{SERVER})"]
        },
        "sandbox": {
            "enabled": True,
            "failIfUnavailable": True,
            "autoAllowBashIfSandboxed": True,
            "allowUnsandboxedCommands": False,
            "network": {"strictAllowlist": True},
        },
    }
    env.update(ISOLATED)
    os.chdir(a.workdir)
    os.execve(
        env["EVAL_CLAUDE_BIN"],
        [
            env["EVAL_CLAUDE_BIN"],
            "-p",
            "--output-format",
            "stream-json",
            "--verbose",
            "--no-session-persistence",
            "--model",
            env["EVAL_CLAUDE_MODEL"],
            "--effort",
            env["EVAL_CLAUDE_EFFORT"],
            "--tools",
            "Bash,Read,Edit,Write,Skill",
            "--permission-mode",
            "dontAsk",
            "--setting-sources",
            "user",
            "--settings",
            json.dumps(settings),
            "--plugin-dir",
            str(library),
            "--strict-mcp-config",
            "--mcp-config",
            json.dumps({"mcpServers": {SERVER: server}}),
            "--",
            prompt,
        ],
        env,
    )


if __name__ == "__main__":
    main()
