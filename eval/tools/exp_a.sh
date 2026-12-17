#!/bin/bash
# Experiment block A (no eval runs in parallel): make the 14B usable beyond 32K with YaRN.
# Waits for the harness pilot, measures both YaRN variants, writes eval/runs/yarn_choice.txt, then starts night.sh.
set -u
cd "$(dirname "$0")/../.."
S=eval/runs/exp_a
mkdir -p "$S"
while [ -f eval/runs/pilot.log ] && ! grep -q 'PILOT DONE' eval/runs/pilot.log; do sleep 20; done
echo "=== exp A start $(date +%H:%M)"

blob() { python3 - "$1" <<'EOF'
import json, sys, pathlib
name, tag = sys.argv[1].split(":")
m = pathlib.Path.home() / f".ollama/models/manifests/registry.ollama.ai/library/{name}/{tag}"
d = [l["digest"] for l in json.load(open(m))["layers"] if l["mediaType"].endswith(".model")][0]
print(pathlib.Path.home() / ".ollama/models/blobs" / d.replace(":", "-"))
EOF
}

# 1) short-context damage: perplexity on flight-book source, 2K windows (llama.cpp reads YaRN from GGUF metadata)
find eval/fixture/flight-book/app eval/fixture/flight-book/components eval/fixture/flight-book/lib -name '*.ts*' -exec cat {} + > "$S/corpus.txt"
for m in qwen2.5-coder:14b qwen2.5-coder:14b-yarn2 qwen2.5-coder:14b-yarn; do
  ollama stop qwen2.5-coder:14b >/dev/null 2>&1; ollama stop qwen3.5:9b >/dev/null 2>&1
  ollama stop qwen2.5-coder:14b-yarn >/dev/null 2>&1; ollama stop qwen2.5-coder:14b-yarn2 >/dev/null 2>&1
  ppl=$(llama-perplexity -m "$(blob $m)" -f "$S/corpus.txt" -c 2048 -ngl 99 -fa on -ctk q8_0 -ctv q8_0 2>&1 | grep -oE 'Final estimate: PPL = [0-9.]+ \+/- [0-9.]+' | tail -1)
  echo "PPL short-context (2K) $m: ${ppl:-failed}"
done

# 2) recall beyond 32K + memory fit at 64K + tool calls, per YaRN variant
for m in qwen2.5-coder:14b-yarn2 qwen2.5-coder:14b-yarn; do
  echo "--- $m"
  python3 eval/tools/yarn_check.py "$m" 36000 2 2>&1 | sed "s/^/[$m] /"
  python3 eval/tools/yarn_check.py "$m" 36000 1 '{"num_batch": 256}' 2>&1 | grep -E 'loaded|trial' | sed "s/^/[$m num_batch=256] /"
  python3 /private/tmp/claude-501/-Users-umanggoel-claude-test-Local-Agent-Harness/aeb6e217-1713-4f98-9724-1d7375750c7a/scratchpad/toolprobe.py "$m" 2>&1 | tail -1 | sed "s/^/[$m] tool probe: /"
  ollama stop "$m" >/dev/null 2>&1
done

# 3) choose: lowest short-context PPL among variants with full recall and 6/6 tool calls
python3 - <<'EOF'
import re, pathlib
log = pathlib.Path("eval/runs/exp_a.log").read_text()
best = None
for m in ("qwen2.5-coder:14b-yarn2", "qwen2.5-coder:14b-yarn"):
    rec = re.search(rf"\[{re.escape(m)}\] recall (\d+)/(\d+)", log)
    probe = re.search(rf"\[{re.escape(m)}\] tool probe: (\d+)/6", log)
    ppl = re.search(rf"PPL short-context \(2K\) {re.escape(m)}: Final estimate: PPL = ([0-9.]+)", log)
    ok = rec and rec.group(1) == rec.group(2) and probe and probe.group(1) == "6"
    print(f"{m}: recall={rec.groups() if rec else None} probe={probe.group(1) if probe else None} ppl={ppl.group(1) if ppl else None} ok={bool(ok)}")
    if ok and (best is None or (ppl and float(ppl.group(1)) < best[1])):
        best = (m, float(ppl.group(1)) if ppl else 1e9)
choice = best[0] if best else ""
pathlib.Path("eval/runs/yarn_choice.txt").write_text(choice)
print("YARN CHOICE:", choice or "none (14B-YaRN setup will be skipped)")
EOF
echo "=== exp A done $(date +%H:%M)"
nohup eval/tools/night.sh > eval/runs/night.log 2>&1 &
echo "night.sh started"
