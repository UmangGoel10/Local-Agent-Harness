#!/bin/bash
# Overnight driver: every task on every setup, round by round. Within a round each task runs on all three setups
# before the next task starts (setup order rotates per task), so wherever the night ends, coverage is balanced.
# Runs that already have a result.json are skipped. Stop gracefully:  touch eval/runs/STOP
set -u
cd "$(dirname "$0")/../.."
ROUNDS=${ROUNDS:-3}

# Fold the harness pilot's Hermes runs into the main hermes-q9b label (exp_a.sh starts us after the pilot).
if [ -d eval/runs/pilot-hermes-q9b ]; then
  python3 - <<'EOF'
import json, shutil
from pathlib import Path
runs = Path("eval/runs")
src, dst = runs / "pilot-hermes-q9b", runs / "hermes-q9b"
dst.mkdir(exist_ok=True)
for task_dir in src.iterdir():
    for rep_dir in task_dir.iterdir():
        target = dst / task_dir.name / rep_dir.name
        if not target.exists():
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(str(rep_dir), str(target))
            r = json.loads((target / "result.json").read_text())
            r["label"] = "hermes-q9b"
            r["run_id"] = r["run_id"].replace("pilot-hermes-q9b", "hermes-q9b")
            (target / "result.json").write_text(json.dumps(r, indent=1))
            with (runs / "hermes-q9b.jsonl").open("a") as f:
                f.write(json.dumps(r) + "\n")
shutil.rmtree(src)
(runs / "pilot-hermes-q9b.jsonl").unlink(missing_ok=True)
print("pilot Hermes runs folded into hermes-q9b")
EOF
fi

TASKS=$(python3 -c "import json;print(' '.join(t['id'] for t in json.load(open('eval/tasks/tasks.json'))['tasks']))")
[ -x eval/tools/exp_b.sh ] && [ ! -f eval/runs/exp_b.done ] && { eval/tools/exp_b.sh >> eval/runs/exp_b.log 2>&1; touch eval/runs/exp_b.done; }
[ -x eval/tools/exp_c.sh ] && [ ! -f eval/runs/exp_c.done ] && { eval/tools/exp_c.sh >> eval/runs/exp_c.log 2>&1; touch eval/runs/exp_c.done; }
YARN=$(cat eval/runs/yarn_choice.txt 2>/dev/null)
Q9=$(cat eval/runs/q9_choice.txt 2>/dev/null); Q9=${Q9:-qwen3.5:9b}
# Qwen2.5-Coder on OpenCode goes through the tool-call repair proxy (see eval/tools/toolfix_proxy.py)
SETUPS=("opencode ollamafix/qwen2.5-coder:14b oc-q14b" "opencode $Q9 oc-q9b" "hermes $Q9 hermes-q9b")
[ -n "$YARN" ] && SETUPS+=("hermes $YARN hermes-q14b-yarn" "opencode ollamafix/$YARN oc-q14b-yarn")
# 03:00 addition: same as oc-q14b plus the continue-nudge (resume up to 3x when a coding task ended with no file changed)
SETUPS+=("opencode ollamafix/qwen2.5-coder:14b oc-q14b-nudge --nudges 3")
# 09:05 additions: can a 14B be made to explore? (a) guide Qwen2.5-Coder with a strict explore-first prompt + repo file list
SETUPS+=("opencode ollamafix/qwen2.5-coder:14b oc-q14b-guided --oc-agent explorer --repo-map")
# (b) a 14B trained for agentic tool use, on stock OpenCode like the 9B (only once the model is installed)
ollama list | grep -q "^qwen3:14b-32k " && SETUPS+=("opencode qwen3:14b-32k oc-qwen3-14b")
# 09:20: Qwen3 14B with YaRN x2 (64K): OpenCode, and Hermes (which refuses windows under 64K)
ollama list | grep -q "^qwen3:14b-yarn2 " && SETUPS+=("opencode qwen3:14b-yarn2 oc-qwen3-14b-yarn" "hermes qwen3:14b-yarn2 hermes-qwen3-14b-yarn")
ensure_proxy() {
  lsof -nP -iTCP:11435 -sTCP:LISTEN >/dev/null 2>&1 && return
  echo "[$(date +%H:%M)] tool-call repair proxy was down, restarting"
  nohup python3 eval/tools/toolfix_proxy.py --port 11435 --log eval/runs/toolfix.log >> eval/runs/toolfix_proxy.out 2>&1 &
  sleep 2
}
N=${#SETUPS[@]}
echo "setups: ${SETUPS[*]}"
for r in $(seq 1 "$ROUNDS"); do
  echo "=== round $r ($(date +%H:%M))"
  i=0
  for t in $TASKS; do
    for k in $(seq 0 $((N - 1))); do
      [ -f eval/runs/STOP ] && { echo "STOP file found"; echo "NIGHT DONE $(date +%H:%M)"; exit 0; }
      set -- ${SETUPS[$(( (i + k) % N ))]}
      ensure_proxy
      python3 eval/tools/run_eval.py --harness "$1" --model "$2" --label "$3" --rep "$r" --tasks "$t" "${@:4}"
    done
    i=$((i + 1))
  done
done
echo "NIGHT DONE $(date +%H:%M)"
