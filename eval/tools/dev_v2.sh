#!/bin/bash
# Harness v2 dev batch: the tasks v1 agents failed, finalist models, one round. Stops early if eval/runs/STOP exists.
set -u
cd "$(dirname "$0")/../.."
run() { [ -e eval/runs/STOP ] && exit 0; eval/tools/run_v2.sh "$@"; }
run qwen3.5:9b v2-q9b 1 t01-admin-role,t03-patch-mass-assignment,t05-prisma-singleton,t06-booking-feature
ollama stop qwen3.5:9b 2>/dev/null
run qwen3:14b-32k v2-qwen3-14b 1 t01-admin-role,t03-patch-mass-assignment,t05-prisma-singleton
echo DEV_BATCH_DONE
