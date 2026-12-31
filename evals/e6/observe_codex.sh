#!/bin/sh
# One content-observation answer from Codex, for `prepare.py observe --host-command '["sh","evals/e6/observe_codex.sh"]'`.
# The prompt comes on stdin and the answer goes to stdout. The user's Codex settings, plugins and MCP servers are not
# loaded; the model and effort come from the environment, so every material gets the same ones. Events (token counts)
# and stderr of each call are kept in a folder of their own under E6_OBSERVE_LOG, outside the repository.
set -eu
: "${EVAL_CODEX_BIN:?path of the Codex CLI}" "${E6_MODEL:?model}" "${E6_EFFORT:?reasoning effort}" "${E6_OBSERVE_LOG:?folder outside the repository}"
mkdir -p "$E6_OBSERVE_LOG"
call=$(mktemp -d "$E6_OBSERVE_LOG/call-XXXXXX")
mkdir "$call/empty"
"$EVAL_CODEX_BIN" exec --json --ephemeral --ignore-user-config --skip-git-repo-check --sandbox read-only \
    --no-subagents --no-read-memories --web-search disabled --model "$E6_MODEL" --effort "$E6_EFFORT" \
    --cd "$call/empty" --output-last-message "$call/answer.txt" - >"$call/events.jsonl" 2>"$call/stderr.txt"
cat "$call/answer.txt"
