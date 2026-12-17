#!/bin/bash
# Harness v2 runs: improved OpenCode config (guardrail plugin + explorer-v2 agent), context hints, finish gate,
# sandboxes on a path without spaces.
#   eval/tools/run_v2.sh <model> <label> <rep> <task,task,...> [extra run_eval args]
set -eu
cd "$(dirname "$0")/../.."
G="$(pwd)"
# OpenCode loads the plugin from a directory (server.ts); refresh it from the source of truth before every run
P=/Users/umanggoel/agent-eval/plugins/guardrail
mkdir -p "$P"
cp eval/plugins/guardrail-core.ts "$P/guardrail-core.ts"
cp eval/plugins/guardrail.ts "$P/server.ts"
cp eval/plugins/policy.json "$P/policy.json"   # shared rules/messages (also used by the Hermes plugin and the runner)
V2=(--oc-config "$G/config/opencode.improved.json" --oc-agent explorer-v2 --context-hints --finish-gate 2 --judge-gate 1 --nudges 1 --empty-retries 3 --continues 2 --gate-reserve 150 --seatbelt
    --sandbox-root /Users/umanggoel/agent-eval/sandboxes)
python3 eval/tools/run_eval.py --harness opencode --model "$1" --label "$2" --rep "$3" --tasks "$4" "${V2[@]}" "${@:5}"
