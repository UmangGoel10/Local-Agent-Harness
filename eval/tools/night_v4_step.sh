#!/bin/bash
# night_v4 (3 setups; Qwen2.5-Coder 14B dropped by the user at 00:58 on 2026-12-02), one task at a time with a review stop after each task (the user's rule: after every job, every failure of
# every model is explained, fixed when the cause is the harness, and re-run before moving on).
#   nohup eval/tools/night_v4_step.sh > eval/runs/night_v4_step.log 2>&1 &
# After the 4 setups finish a task it prints "PAUSE <task> round <r>" and waits for eval/runs/GO (written by the
# reviewer after the review and any re-runs). If no GO arrives within PAUSE_MAX minutes (default 90) it goes on, so a
# dead reviewer does not waste the night. touch eval/runs/STOP ends it after the current run.
# Runs that already have a result.json are skipped (run_eval), so the script resumes where night_v4.sh stopped.
set -u
cd "$(dirname "$0")/../.."
G="$(pwd)"
S="$G/eval/runs/logs"
mkdir -p "$S"
P="${PREFIX:-n2}"
HOURS="${HOURS:-11}"
PAUSE_MAX="${PAUSE_MAX:-90}"
DEADLINE=$(( $(date +%s) + HOURS * 3600 ))

# wait for an earlier night_v4.sh to finish its current run and exit
while pgrep -f "eval/tools/night_v4.sh" >/dev/null; do sleep 10; done
rm -f eval/runs/STOP eval/runs/GO
caffeinate -ims -w $$ &   # the Mac must not sleep during the batch (issue I5)

TASKS=(t01-admin-role t02-middleware-fail-closed t03-patch-mass-assignment t04-create-flight-validation
       t05-prisma-singleton t06-booking-feature t07-flight-detail-api t08-proxy-migration t09-ui-flight-status
       t10-write-tests t11-qa-auth-flow t12-qa-security-review)
[ -n "${ONLY_TASKS:-}" ] && IFS=, read -r -a TASKS <<< "$ONLY_TASKS"

if ! pgrep -f "ollama serve" >/dev/null; then
  OLLAMA_FLASH_ATTENTION=1 OLLAMA_KV_CACHE_TYPE=q4_0 OLLAMA_NUM_PARALLEL=1 OLLAMA_MAX_LOADED_MODELS=1 \
    OLLAMA_KEEP_ALIVE=30m nohup ollama serve >> "$S/ollama-night-v4.log" 2>&1 &
  sleep 5
fi
/opt/homebrew/opt/postgresql@17/bin/pg_isready -h localhost -p 55432 >/dev/null || \
  /opt/homebrew/opt/postgresql@17/bin/pg_ctl -D eval/pgdata -l eval/tools/postgres.log \
    -o "-p 55432 -k /tmp -c listen_addresses=localhost -c shared_buffers=64MB -c max_connections=200 -c fsync=off -c synchronous_commit=off -c full_page_writes=off" start
pgrep -f toolfix_proxy.py >/dev/null || { nohup python3 eval/tools/toolfix_proxy.py > "$S/toolfix-night-v4.log" 2>&1 & sleep 1; }

run() {  # harness model label rep task
  [ -e eval/runs/STOP ] && return 1
  [ "$(date +%s)" -ge "$DEADLINE" ] && { echo "[$(date +%H:%M:%S)] deadline reached"; return 1; }
  [ -e "eval/runs/$3/$5/r$4/result.json" ] && return 0
  echo "[$(date +%H:%M:%S)] start $3 $5"
  if [ "$1" = oc ]; then eval/tools/run_v2.sh "$2" "$3" "$4" "$5"; else eval/tools/run_v2_hermes.sh "$2" "$3" "$4" "$5"; fi
  return 0
}

review_stop() {  # task round
  echo "[$(date +%H:%M:%S)] PAUSE $1 round $2 (waiting for eval/runs/GO, at most $PAUSE_MAX min)"
  local t0; t0=$(date +%s)
  while [ ! -e eval/runs/GO ] && [ ! -e eval/runs/STOP ] && [ $(( $(date +%s) - t0 )) -lt $(( PAUSE_MAX * 60 )) ]; do sleep 10; done
  [ -e eval/runs/GO ] && echo "[$(date +%H:%M:%S)] GO $1 round $2" || echo "[$(date +%H:%M:%S)] no GO after $PAUSE_MAX min, continuing"
  rm -f eval/runs/GO
}

for t in "${TASKS[@]}"; do
  run oc qwen3.5:9b                  "$P-oc-q9b"       1 "$t" || break
  run h  qwen3.5:9b                  "$P-h-q9b"        1 "$t" || break
  run oc qwen3:14b-32k               "$P-oc-qwen3-14b" 1 "$t" || break
  echo "[$(date +%H:%M)] task $t round 1 done"
  review_stop "$t" 1
done
rep=2
while [ ! -e eval/runs/STOP ] && [ "$(date +%s)" -lt "$DEADLINE" ] && [ "$rep" -le 3 ]; do
  for t in "${TASKS[@]}"; do
    run oc qwen3.5:9b "$P-oc-q9b" "$rep" "$t" || break 2
    run h  qwen3.5:9b "$P-h-q9b"  "$rep" "$t" || break 2
    echo "[$(date +%H:%M)] task $t round $rep (9B pair) done"
    review_stop "$t" "$rep"
  done
  rep=$((rep + 1))
done
python3 eval/tools/report_v2.py "$P-" > "eval/runs/${P}_report.txt" 2>&1
python3 eval/tools/compare_v4.py "$P" > /dev/null 2>&1
[ "${KEEP_SERVERS:-0}" = 1 ] || { pkill -f toolfix_proxy.py; pkill -f "ollama serve"; }
echo NIGHT_V4_DONE
