#!/usr/bin/env python3
"""Start one `codex exec` run for an experiment that compares tool tiers or scene cards (E2, E5).

  codex_host.py --arm A --workdir W --prompt-file P [--slim-entry] [--attach ARM=FILE]... [--withhold ARM=SKILL]...

--attach    puts a file (scene card, tool map) in front of the request, for one arm or for every arm ("*")
--slim-entry
            switches the library to its slim entry, which its server then sends as MCP instructions
--withhold  refuses to start while the plugin installed in CODEX_HOME still holds that skill's file. Hiding
            guide_search is not enough: list_skills names the file and the sandbox may read the whole disk.

EVAL_CODEX_BIN and CODEX_HOME come from the local manifest. The atomic tier gets a work root for run_operation;
the other tiers get the work directory as their workspace. This process becomes Codex (exec), so the batch
runner's process group and time limit apply to it unchanged.
"""

import argparse
import json
import os
import tomllib
from pathlib import Path

CHOSEN = "用户已经选定下面这个场景。先读完随附的场景卡和说明，再完成最后的委托。"


def _for_arm(pairs, arm):
    split = [pair.partition("=") for pair in pairs]
    if any(not sep or not value for _, sep, value in split):
        raise SystemExit("ARM_VALUE_PAIR_REQUIRED: write --attach ARM=FILE, or *=FILE for every arm")
    return [value for name, _, value in split if name in ("*", arm)]


def compose(request, attached):
    """The request alone, or the attached files and then the request."""
    if not attached:
        return request
    return "\n\n".join(
        [
            CHOSEN,
            *(f"--- 附件 {n} ---\n{text.strip()}" for n, text in enumerate(attached, 1)),
            "--- 委托 ---\n" + request,
        ]
    )


def library_settings(a):
    """The library's settings for this run, kept beside the prompt: outside the folder the agent works in."""
    if not a.slim_entry:
        return {}
    path = a.prompt_file.resolve().parent / "library-settings.json"
    path.write_text(json.dumps({"schema": "harness-config/1", "slim_entry": True}), encoding="utf-8")
    return {"EDITING_HARNESS_CONFIG": str(path)}


def check_withheld(codex_home, skills):
    for skill in skills:
        found = sorted(Path(codex_home).glob(f"plugins/cache/*/*/*/*/{skill}/SKILL.md"))
        if found:
            raise SystemExit(f"CARD_STILL_INSTALLED: {found[0]}; this arm needs its own CODEX_HOME without that file")


def sandbox(codex_home):
    """`--sandbox` overrides a permission profile set in the configuration and lets the agent read the whole disk,
    the judge and its answers included (seen in R0.7 with CLI 0.180). So it is given only when there is none."""
    config = Path(codex_home) / "config.toml"
    settings = tomllib.loads(config.read_text(encoding="utf-8")) if config.is_file() else {}
    return [] if settings.get("default_permissions") else ["--sandbox", "workspace-write"]


def parser(description):
    p = argparse.ArgumentParser(description=description, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--arm", required=True)
    p.add_argument("--workdir", type=Path, required=True)
    p.add_argument("--prompt-file", type=Path, required=True)
    p.add_argument("--slim-entry", action="store_true")
    p.add_argument("--attach", action="append", default=[])
    p.add_argument("--withhold", action="append", default=[])
    return p


def main(argv=None):
    a = parser(__doc__).parse_args(argv)
    env = dict(os.environ)
    missing = [name for name in ("EVAL_CODEX_BIN", "CODEX_HOME", "EDITING_SKILL_TOOL_EXPOSURE") if not env.get(name)]
    if missing:
        raise SystemExit("HOST_ENV_MISSING: " + ", ".join(missing))
    check_withheld(env["CODEX_HOME"], _for_arm(a.withhold, a.arm))
    attached = [Path(f).read_text(encoding="utf-8") for f in _for_arm(a.attach, a.arm)]
    prompt = compose(a.prompt_file.read_text(encoding="utf-8"), attached)
    env.update(library_settings(a))
    if env["EDITING_SKILL_TOOL_EXPOSURE"] == "atomic":
        (a.workdir / "ops").mkdir()
        env["EDITING_SKILL_WORK_ROOT"] = str(a.workdir / "ops")
    else:
        env["EDITING_SKILL_WORKSPACE"] = str(a.workdir)
    os.chdir(a.workdir)
    os.execve(
        env["EVAL_CODEX_BIN"],
        [
            env["EVAL_CODEX_BIN"],
            "exec",
            "--json",
            "--ephemeral",
            "--skip-git-repo-check",
            *sandbox(env["CODEX_HOME"]),
            prompt,
        ],
        env,
    )


if __name__ == "__main__":
    main()
