"""Single-shot coding test: no agent loop, no tools. Separates coding ability from agentic behaviour.

The model gets the task plus the full contents of the relevant files in one prompt and must return complete new files.
Its files are applied to a fresh sandbox and scored with the same hidden tests and typecheck as the agent runs.

  python3 eval/tools/singleshot.py <label> <model> [task,...]
"""
import json
import re
import sys
import time
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from scoring import EVAL, TEMPLATE, drop_db, load_tasks, prepare_sandbox, score  # noqa: E402

FILES = {
    "t02-middleware-fail-closed": ["middleware.ts"],
    "t04-create-flight-validation": ["app/api/admin/flights/route.ts", "lib/route-auth.ts"],
    "t07-flight-detail-api": ["app/api/admin/flights/[id]/route.ts", "prisma/schema.prisma"],
    "t09-ui-flight-status": ["components/FlightResults.tsx", "app/flights/page.tsx"],
}
label, model = sys.argv[1], sys.argv[2]
want = sys.argv[3].split(",") if len(sys.argv) > 3 else list(FILES)
spec = load_tasks()
tasks = {t["id"]: t for t in spec["tasks"]}
out_jl = EVAL / "runs" / f"singleshot-{label}.jsonl"

for tid in want:
    task = tasks[tid]
    files = "\n\n".join(f"### {rel}\n```\n{(TEMPLATE / rel).read_text()}\n```" for rel in FILES[tid])
    prompt = (f"{spec['preamble'].split(' Useful commands')[0]}\n\nTask:\n{task['prompt']}\n\nRelevant files:\n\n{files}\n\n"
              "Reply with the complete new content of every file you create or change, each as:\n### <path>\n```\n<full file>\n```\n"
              "Do not omit any part of a file.")
    body = {"model": model, "messages": [{"role": "user", "content": prompt}], "stream": False,
            "options": {"temperature": 0, "num_ctx": 16384, "num_predict": 6000}}
    if "qwen3" in model:
        body["think"] = False  # otherwise the whole output budget goes to hidden thinking
    t0 = time.time()
    req = urllib.request.Request("http://127.0.0.1:11434/api/chat", data=json.dumps(body).encode(), headers={"Content-Type": "application/json"})
    r = json.load(urllib.request.urlopen(req, timeout=1800))
    wall = time.time() - t0
    text = r["message"]["content"]
    blocks = re.findall(r"###\s*`?([\w./\[\]-]+\.(?:ts|tsx|prisma))`?\s*\n```[a-zA-Z]*\n(.*?)```", text, re.S)
    run_dir = EVAL / "runs" / f"singleshot-{label}" / tid
    tag = f"ss_{label}_{tid[:3]}".replace("-", "_")
    repo = prepare_sandbox(run_dir, f"agent_{tag}")
    for rel, content in blocks:
        p = repo / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(content)
    (run_dir / "answer.txt").write_text(text)
    try:
        res = score(repo, task, run_dir, tag)
    finally:
        drop_db(f"agent_{tag}")
    row = {"label": label, "model": model, "task": tid, "files_returned": [b[0] for b in blocks], "wall_s": round(wall, 1),
           "out_tokens": r.get("eval_count"), "hidden": f"{res.get('hidden_passed')}/{res.get('hidden_total')}",
           "hidden_rate": res.get("hidden_rate"), "typecheck_ok": res.get("typecheck_ok"), "solved": res.get("solved")}
    with out_jl.open("a") as f:
        f.write(json.dumps(row) + "\n")
    print(f"[{label}] {tid}: hidden {row['hidden']} tsc={row['typecheck_ok']} solved={row['solved']} files={row['files_returned']} {row['wall_s']}s", flush=True)
