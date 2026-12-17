"""Set a model's judge send-back threshold in eval/plugins/policy.json from its calibration file.

  python3 eval/tools/set_judge_threshold.py <model>      (reads eval/runs/judge-calibration-<model>.jsonl)

Rule (the one used for qwen3.5:9b): the threshold is the lowest P(done) the judge gave any fully passing run, rounded
down to 0.01, so no recorded fully passing run would have been sent back. The gate is turned on only when the judge
separates fully passing diffs from the rest (AUC >= 0.65) and the threshold is above 0.02; otherwise the model is
removed from the table and its judge gate stays off.
"""
from __future__ import annotations

import json
import math
import sys
from pathlib import Path

EVAL = Path(__file__).resolve().parents[1]
MIN_AUC, MIN_TH = 0.65, 0.02


def auc(pos, neg):
    if not pos or not neg:
        return float("nan")
    return sum((p > n) + 0.5 * (p == n) for p in pos for n in neg) / (len(pos) * len(neg))


def main(model: str) -> int:
    cal = EVAL / "runs" / f"judge-calibration-{model.replace(':', '_')}.jsonl"
    rows = [json.loads(l) for l in cal.read_text().splitlines() if l.strip()]
    rows = [r for r in rows if not r.get("empty_diff")]
    full = [r["p_overall"] for r in rows if r["hidden_rate"] >= 0.999]
    rest = [r["p_overall"] for r in rows if r["hidden_rate"] < 0.999]
    a = auc(full, rest)
    th = math.floor(min(full) * 100) / 100 if full else 0.0
    sent_back = sum(1 for p in rest if p < th)
    ok = not math.isnan(a) and a >= MIN_AUC and th > MIN_TH
    pol_path = EVAL / "plugins" / "policy.json"
    pol = json.loads(pol_path.read_text())
    table = pol.setdefault("judge", {}).setdefault("thresholds", {})
    if ok:
        table[model] = th
    else:
        table.pop(model, None)
    pol_path.write_text(json.dumps(pol, indent=2, ensure_ascii=False) + "\n")
    print(f"judge {model}: {len(rows)} diffs ({len(full)} fully passing), AUC {a:.3f}, lowest P(done) of a fully passing "
          f"run {th:.2f} -> {'gate ON, threshold ' + format(th, '.2f') + f' (would send back {sent_back}/{len(rest)} unfinished runs)' if ok else 'gate OFF (judge does not separate finished from unfinished well enough)'}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1]))
