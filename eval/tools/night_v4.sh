#!/bin/bash
# Overnight fair comparison under harness v2 (identical deterministic layer on both harnesses).
# Not started automatically: run it yourself, e.g.  nohup eval/tools/night_v4.sh > eval/runs/night_v4.log 2>&1 &
# Stop at any time with:  touch eval/runs/STOP   (finishes the current run, then exits; Ollama is stopped at the end)
#
# Setups (all 12 tasks, interleaved by task so every setup sees the same conditions through the night):
#   n2-oc-q9b         OpenCode v2 + qwen3.5:9b
#   n2-oc-qwen3-14b   OpenCode v2 + qwen3:14b-32k (thinking)
#   n2-h-q9b          Hermes v2  + qwen3.5:9b
#   n2-oc-q14b        OpenCode v2 + qwen2.5-coder:14b through the SAP repair proxy (reference)
# Not run: Hermes + Qwen3 14B. Hermes enforces a 64K-context floor; the 14B at 64K is 12 GB and spills onto the CPU on
# this 18 GB Mac (smoke s4: 1% free memory, run starved and timed out).
# Round 1: all 4 setups on all 12 tasks (~48 runs). Then extra rounds of the 9B pair only (the harness comparison,
# OpenCode vs Hermes on the same model) until HOURS have passed since the start (default 11).
# Smoke test first (same code path, a few tasks, servers left up for inspection):
#   ONLY_TASKS=t02-middleware-fail-closed PREFIX=s4 KEEP_SERVERS=1 eval/tools/night_v4.sh
set -u
cd "$(dirname "$0")/../.."
G="$(pwd)"
HOURS="${HOURS:-11}"
DEADLINE=$(( $(date +%s) + HOURS * 3600 ))   # no new run starts after this
P="${PREFIX:-n2}"   # label prefix of every run (the report collects "$P-*")
S="$G/eval/runs/logs"
mkdir -p "$S"
rm -f eval/runs/STOP

# pre-flight: the whole harness end to end against a scripted fake model (needs port 11434 free, so before Ollama)
if ! pgrep -f "ollama serve" >/dev/null; then
  python3 eval/tools/e2e_offline.py > "$S/preflight.log" 2>&1 || { echo "pre-flight FAILED, not starting the night:"; cat "$S/preflight.log"; exit 1; }
  echo "pre-flight passed"
else
  echo "Ollama already running: pre-flight skipped"
fi
TASKS=(t01-admin-role t02-middleware-fail-closed t03-patch-mass-assignment t04-create-flight-validation
       t05-prisma-singleton t06-booking-feature t07-flight-detail-api t08-proxy-migration t09-ui-flight-status
       t10-write-tests t11-qa-auth-flow t12-qa-security-review)
[ -n "${ONLY_TASKS:-}" ] && IFS=, read -r -a TASKS <<< "$ONLY_TASKS"

# inference: same settings as the v1 night (flash attention, q4_0 KV cache, one model at a time)
if ! pgrep -f "ollama serve" >/dev/null; then
  OLLAMA_FLASH_ATTENTION=1 OLLAMA_KV_CACHE_TYPE=q4_0 OLLAMA_NUM_PARALLEL=1 OLLAMA_MAX_LOADED_MODELS=1 \
    OLLAMA_KEEP_ALIVE=30m nohup ollama serve >> "$S/ollama-night-v4.log" 2>&1 &
  sleep 5
fi
# Postgres for per-run databases
/opt/homebrew/opt/postgresql@17/bin/pg_isready -h localhost -p 55432 >/dev/null || \
  /opt/homebrew/opt/postgresql@17/bin/pg_ctl -D eval/pgdata -l eval/tools/postgres.log \
    -o "-p 55432 -k /tmp -c listen_addresses=localhost -c shared_buffers=64MB -c max_connections=200 -c fsync=off -c synchronous_commit=off -c full_page_writes=off" start
# SAP tool-call repair proxy for the Coder 14B
pgrep -f toolfix_proxy.py >/dev/null || { nohup python3 eval/tools/toolfix_proxy.py > "$S/toolfix-night-v4.log" 2>&1 & sleep 1; }

run() {  # harness model label rep task
  [ -e eval/runs/STOP ] && return 1
  [ "$(date +%s)" -ge "$DEADLINE" ] && { echo "[$(date +%H:%M:%S)] deadline reached"; return 1; }
  echo "[$(date +%H:%M:%S)] start $3 $5"
  if [ "$1" = oc ]; then eval/tools/run_v2.sh "$2" "$3" "$4" "$5"; else eval/tools/run_v2_hermes.sh "$2" "$3" "$4" "$5"; fi
  return 0
}

for t in "${TASKS[@]}"; do
  # same-model runs back to back: fewer model loads (only one model fits in memory)
  run oc qwen3.5:9b                  "$P-oc-q9b"       1 "$t" || break
  run h  qwen3.5:9b                  "$P-h-q9b"        1 "$t" || break
  run oc qwen3:14b-32k               "$P-oc-qwen3-14b" 1 "$t" || break
  run oc ollamafix/qwen2.5-coder:14b "$P-oc-q14b"      1 "$t" || break
  echo "[$(date +%H:%M)] task $t round 1 done"
done
rep=2
while [ ! -e eval/runs/STOP ] && [ "$(date +%s)" -lt "$DEADLINE" ] && [ "$rep" -le 3 ]; do
  for t in "${TASKS[@]}"; do
    run oc qwen3.5:9b "$P-oc-q9b" "$rep" "$t" || break 2
    run h  qwen3.5:9b "$P-h-q9b"  "$rep" "$t" || break 2
    echo "[$(date +%H:%M)] task $t round $rep (9B pair) done"
  done
  rep=$((rep + 1))
done
python3 eval/tools/report_v2.py "$P-" > "eval/runs/${P}_report.txt" 2>&1
[ "${KEEP_SERVERS:-0}" = 1 ] || { pkill -f toolfix_proxy.py; pkill -f "ollama serve"; }
echo NIGHT_V4_DONE
