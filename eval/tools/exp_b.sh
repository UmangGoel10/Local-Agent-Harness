#!/bin/bash
# Experiment block B (run by night.sh before round 1), slimmed at 01:30 because a 36K-token prompt on the 14B YaRN
# variant takes ~16 minutes (12% CPU spill at 64K, 38 tokens/s): exp A was stopped after YaRN x2 passed recall 2/2.
#  - short-context perplexity (2K windows, flight-book source): base 14B and the three long-context variants
#  - tool calls for YaRN x2 (exp A stopped before its probe); recall (1 trial), GPU fit and tool calls for Q3_K_M YaRN x2
#  - choice among variants with full recall + 6/6 tool calls: lowest perplexity, unless one within 5% of it fits 100% on
#    the GPU while the lowest does not. YaRN x4 gets perplexity only (no recall run), so it is not a candidate.
set -u
cd "$(dirname "$0")/../.."
S=eval/runs/exp_a
Q3=qwen2.5-coder:14b-q3-yarn2
Y2=qwen2.5-coder:14b-yarn2
PROBE=/private/tmp/claude-501/-Users-umanggoel-claude-test-Local-Agent-Harness/aeb6e217-1713-4f98-9724-1d7375750c7a/scratchpad/toolprobe.py
echo "=== exp B start $(date +%H:%M)"
stop_all() { ollama ps | awk 'NR>1{print $1}' | while read m; do ollama stop "$m" >/dev/null 2>&1; done; }
[ -s "$S/corpus.txt" ] || find eval/fixture/flight-book/app eval/fixture/flight-book/components eval/fixture/flight-book/lib -name '*.ts*' -exec cat {} + > "$S/corpus.txt"

for m in qwen2.5-coder:14b "$Y2" qwen2.5-coder:14b-yarn "$Q3"; do
  stop_all
  blob=$(ollama show "$m" --modelfile 2>/dev/null | grep -m1 '^FROM ' | cut -c6-)
  ppl=$(llama-perplexity -m "$blob" -f "$S/corpus.txt" -c 2048 -ngl 99 -fa on -ctk q8_0 -ctv q8_0 2>&1 | grep -oE 'Final estimate: PPL = [0-9.]+ \+/- [0-9.]+' | tail -1)
  echo "PPL short-context (2K) $m: ${ppl:-failed}"
done

stop_all
python3 "$PROBE" "$Y2" 2>&1 | tail -1 | sed "s/^/[$Y2] tool probe: /"
stop_all
python3 eval/tools/yarn_check.py "$Q3" 36000 1 2>&1 | sed "s/^/[$Q3] /"
python3 "$PROBE" "$Q3" 2>&1 | tail -1 | sed "s/^/[$Q3] tool probe: /"
stop_all

python3 - <<'EOF'
import re, pathlib
log = pathlib.Path("eval/runs/exp_a.log").read_text() + "\n" + pathlib.Path("eval/runs/exp_b.log").read_text()
rows = []
for m in ("qwen2.5-coder:14b-yarn2", "qwen2.5-coder:14b-q3-yarn2"):
    e = re.escape(m)
    rec = re.search(rf"\[{e}\] recall (\d+)/(\d+)", log)
    probe = re.search(rf"\[{e}\] tool probe: (\d+)/6", log)
    loaded = re.search(rf"\[{e}\] loaded: (.*)", log)
    ppl = re.search(rf"PPL short-context \(2K\) {e}: Final estimate: PPL = ([0-9.]+)", log)
    ok = bool(rec and rec.group(1) == rec.group(2) and probe and probe.group(1) == "6")
    rows.append({"model": m, "ok": ok, "recall": rec.groups() if rec else None, "probe": probe.group(1) if probe else None,
                 "gpu_full": bool(loaded and "100% GPU" in loaded.group(1)), "loaded": loaded.group(1)[:70] if loaded else None,
                 "ppl": float(ppl.group(1)) if ppl else None})
    print(rows[-1])
for m in ("qwen2.5-coder:14b", "qwen2.5-coder:14b-yarn"):
    x = re.search(rf"PPL short-context \(2K\) {re.escape(m)}: Final estimate: PPL = ([0-9.]+)", log)
    print(f"{m} ppl (reference):", x.group(1) if x else None)
ok = [r for r in rows if r["ok"]]
choice = ""
if ok:
    with_ppl = [r for r in ok if r["ppl"] is not None]
    best = min(with_ppl, key=lambda r: r["ppl"]) if with_ppl else ok[0]
    if not best["gpu_full"]:
        alt = [r for r in with_ppl if r["gpu_full"] and best["ppl"] and r["ppl"] <= best["ppl"] * 1.05]
        if alt:
            best = min(alt, key=lambda r: r["ppl"])
    choice = best["model"]
pathlib.Path("eval/runs/yarn_choice.txt").write_text(choice)
print("YARN CHOICE (final):", choice or "none (14B long-context setups skipped)")
EOF
echo "=== exp B done $(date +%H:%M)"
