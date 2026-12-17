#!/bin/bash
# Harness v2 on Hermes: the eval-guardrail plugin (finish gate, judge gate, repeat breaker, shell rules, Prisma
# regeneration), context hints, sandboxes on a path without spaces. Same gate settings as run_v2.sh (OpenCode).
#   eval/tools/run_v2_hermes.sh <model> <label> <rep> <task,task,...> [extra run_eval args]
set -eu
cd "$(dirname "$0")/../.."
V2=(--hermes-plugin --seatbelt --context-hints --finish-gate 2 --judge-gate 1 --nudges 1 --continues 2 --gate-reserve 150
    --sandbox-root /Users/umanggoel/agent-eval/sandboxes)
python3 eval/tools/run_eval.py --harness hermes --model "$1" --label "$2" --rep "$3" --tasks "$4" "${V2[@]}" "${@:5}"
