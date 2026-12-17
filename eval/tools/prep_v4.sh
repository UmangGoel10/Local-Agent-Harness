#!/bin/bash
# Evening prep before night_v4.sh (small jobs before the long one):
#   1. judge calibration (overall score only, the one the send-back uses) for each 14B judge, then its threshold
#   2. the smoke run the s4 batch did not finish: OpenCode + Qwen2.5-Coder 14B through the repair proxy
# Ordered so each model is loaded once. Free memory is logged every 10 s to eval/runs/logs/prep_mem.log.
set -u
cd "$(dirname "$0")/../.."
S=eval/runs/logs
mkdir -p "$S"
rm -f eval/runs/STOP

if ! pgrep -f "ollama serve" >/dev/null; then
  OLLAMA_FLASH_ATTENTION=1 OLLAMA_KV_CACHE_TYPE=q4_0 OLLAMA_NUM_PARALLEL=1 OLLAMA_MAX_LOADED_MODELS=1 \
    OLLAMA_KEEP_ALIVE=30m nohup ollama serve >> "$S/ollama-night-v4.log" 2>&1 &
  sleep 5
fi
/opt/homebrew/opt/postgresql@17/bin/pg_isready -h localhost -p 55432 >/dev/null || \
  /opt/homebrew/opt/postgresql@17/bin/pg_ctl -D eval/pgdata -l eval/tools/postgres.log \
    -o "-p 55432 -k /tmp -c listen_addresses=localhost -c shared_buffers=64MB -c max_connections=200 -c fsync=off -c synchronous_commit=off -c full_page_writes=off" start
pgrep -f toolfix_proxy.py >/dev/null || { nohup python3 eval/tools/toolfix_proxy.py > "$S/toolfix-night-v4.log" 2>&1 & sleep 1; }

( while true; do echo "$(date +%H:%M:%S) free=$(memory_pressure | sed -n 's/.*free percentage: //p') $(sysctl -n vm.swapusage | awk '{print "swap_used="$6}') model=$(ollama ps 2>/dev/null | awk 'NR==2{print $1}')"; sleep 10; done ) >> "$S/prep_mem.log" &
MEMLOG=$!
trap 'kill $MEMLOG 2>/dev/null' EXIT INT TERM

cal() {  # model
  echo "[$(date +%H:%M:%S)] calibrate $1"
  python3 eval/tools/calibrate_judge.py "$1" --overall-only > "$S/judge-cal-${1//:/_}.log" 2>&1
  tail -3 "$S/judge-cal-${1//:/_}.log"
  python3 eval/tools/set_judge_threshold.py "$1"
}
smoke() {  # launcher model label
  [ -e eval/runs/STOP ] && return
  echo "[$(date +%H:%M:%S)] start $3 t02-middleware-fail-closed"
  "eval/tools/$1" "$2" "$3" 1 t02-middleware-fail-closed
}

# Hermes + Qwen3 14B is not run: Hermes enforces a 64K-context floor, and the 14B at 64K is 12 GB, which spills
# onto the CPU on this 18 GB Mac (free memory 1%; the s4 smoke run starved and timed out).
cal qwen2.5-coder:14b
smoke run_v2.sh ollamafix/qwen2.5-coder:14b s4b-oc-q14b
cal qwen3:14b-32k
echo PREP_DONE
