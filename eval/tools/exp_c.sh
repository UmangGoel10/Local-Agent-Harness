#!/bin/bash
# Experiment block C (run by night.sh before round 1): prompt-cache reuse in an agent loop.
# Ollama's MLX runner only reuses its cache on an exact full-prefix match, so qwen3.5:9b (MLX) re-reads the whole prompt
# after most tool calls. Compare with a GGUF build of the same model on the llama.cpp runner; switch the 9B setups to it
# if it makes real tool calls and is clearly faster across turns. Writes eval/runs/q9_choice.txt.
set -u
cd "$(dirname "$0")/../.."
echo "=== exp C start $(date +%H:%M)"
echo "qwen3.5:9b" > eval/runs/q9_choice.txt
stop_all() { ollama ps | awk 'NR>1{print $1}' | while read m; do ollama stop "$m" >/dev/null 2>&1; done; }
PROBE=/private/tmp/claude-501/-Users-umanggoel-claude-test-Local-Agent-Harness/aeb6e217-1713-4f98-9724-1d7375750c7a/scratchpad/toolprobe.py

if ollama list | grep -q '^qwen3.5:9b-q4_K_M'; then
  printf 'FROM qwen3.5:9b-q4_K_M\nPARAMETER num_ctx 131072\n' > eval/tools/models/q9-gguf.Modelfile
  ollama create qwen3.5:9b-gguf -f eval/tools/models/q9-gguf.Modelfile 2>&1 | tail -1
fi

for m in qwen3.5:9b qwen3.5:9b-gguf "$(cat eval/runs/yarn_choice.txt 2>/dev/null)"; do
  [ -z "$m" ] && continue
  ollama list | grep -q "^$m " || { echo "[$m] not installed, skipped"; continue; }
  stop_all
  python3 eval/tools/cache_check.py "$m" 2>&1 | sed "s/^/[$m] /"
  python3 "$PROBE" "$m" 2>&1 | tail -1 | sed "s/^/[$m] tool probe: /"
  ollama ps | awk 'NR==2{print "['"$m"'] loaded:", $3, $4, $5, $6, "ctx", $7, "runner", $8}'
done
stop_all

python3 - <<'EOF'
import re, json, pathlib, subprocess
log = pathlib.Path("eval/runs/exp_c.log").read_text()
def turns(m):
    x = re.search(rf"\[{re.escape(m)}\] turns 2-4: re-evaluated (\d+) prompt tokens in ([0-9.]+)s", log)
    return (int(x.group(1)), float(x.group(2))) if x else None
def probe(m):
    x = re.search(rf"\[{re.escape(m)}\] tool probe: (\d+)/6", log)
    return int(x.group(1)) if x else 0
mlx, gguf = turns("qwen3.5:9b"), turns("qwen3.5:9b-gguf")
print("MLX  qwen3.5:9b      turns 2-4:", mlx, "probe", probe("qwen3.5:9b"))
print("GGUF qwen3.5:9b-gguf turns 2-4:", gguf, "probe", probe("qwen3.5:9b-gguf"))
if mlx and gguf and probe("qwen3.5:9b-gguf") == 6 and gguf[1] <= 0.7 * mlx[1]:
    pathlib.Path("eval/runs/q9_choice.txt").write_text("qwen3.5:9b-gguf")
    print("Q9 CHOICE: qwen3.5:9b-gguf (llama.cpp runner, partial prefix cache)")
    # keep round 1 on one engine: discard 9B results made with the MLX build
    for label in ("hermes-q9b", "oc-q9b"):
        for res in pathlib.Path("eval/runs", label).glob("*/r1/result.json"):
            task = res.parent.parent.name
            subprocess.run(["python3", "eval/tools/invalidate.py", label, task, "1", "9B engine switched to GGUF before round 1; pilot used MLX"])
    # fold-in source for pilot Hermes runs too
    for res in pathlib.Path("eval/runs/pilot-hermes-q9b").glob("*/r1/result.json"):
        subprocess.run(["python3", "eval/tools/invalidate.py", "pilot-hermes-q9b", res.parent.parent.name, "1", "9B engine switched to GGUF"])
else:
    print("Q9 CHOICE: qwen3.5:9b (MLX) kept")
EOF
echo "=== exp C done $(date +%H:%M)"
