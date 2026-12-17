"""Does YaRN really extend qwen2.5-coder:14b past its native 32K? Needle-in-a-haystack across >32K tokens.

  python3 eval/tools/yarn_check.py qwen2.5-coder:14b-yarn 36000
Plants one fact near the start of ~N tokens of varied TypeScript and asks for it at the end, three times with
different needles/depths. Prints recall, prompt size, speeds and where the model ran (GPU/CPU split).
"""
import json
import random
import subprocess
import sys
import urllib.request

model, target = sys.argv[1], int(sys.argv[2])
trials = int(sys.argv[3]) if len(sys.argv) > 3 else 3
extra_opts = json.loads(sys.argv[4]) if len(sys.argv) > 4 else {}
rng = random.Random(7)
NAMES = ["invoice", "seat", "fare", "route", "airport", "crew", "gate", "ticket", "baggage", "loyalty", "refund", "meal"]


def chunk(i):
    a, b = rng.choice(NAMES), rng.choice(NAMES)
    n1, n2 = rng.randint(10, 9999), rng.randint(2, 97)
    return (f"export function compute{a.title()}{b.title()}{i}(input: {{ {a}Id: string; amount: number }}): number {{\n"
            f"  const base = input.amount * {n2} / 100;\n  if (input.{a}Id.startsWith('{b[:2].upper()}')) return base + {n1};\n"
            f"  return Math.round(base * {rng.randint(2, 9)}) - {rng.randint(1, 500)};\n}}\n\n")


def post(body):
    req = urllib.request.Request("http://127.0.0.1:11434/api/chat", data=json.dumps(body).encode(), headers={"Content-Type": "application/json"})
    return json.load(urllib.request.urlopen(req, timeout=1800))


results = []
for trial, depth in enumerate((0.08, 0.3, 0.55)[:trials]):
    port = rng.randint(20000, 65000)
    needle = f"// IMPORTANT: the billing worker listens on port {port} (BILLING_WORKER_PORT).\nexport const BILLING_WORKER_PORT = {port};\n\n"
    parts, approx = [], 0
    while approx < target:
        parts.append(chunk(len(parts)))
        approx += len(parts[-1]) / 3.2  # chars per token for code, rough
    parts.insert(int(len(parts) * depth), needle)
    doc = "".join(parts)
    q = "What port does the billing worker listen on? Answer with only the number."
    r = post({"model": model, "messages": [{"role": "user", "content": f"Here is a TypeScript file:\n\n{doc}\n\n{q}"}],
              "stream": False, "options": {"temperature": 0, "num_predict": 20, **extra_opts}})
    ans = r["message"]["content"].strip()
    pt, pd = r["prompt_eval_count"], r["prompt_eval_duration"] / 1e9
    ok = str(port) in ans
    results.append(ok)
    print(f"trial {trial + 1}: needle at {int(depth * 100)}% of {pt} prompt tokens -> {'FOUND' if ok else 'MISSED'} (answer {ans[:40]!r}), "
          f"read {pt / pd:.0f} t/s", flush=True)
ps = subprocess.run(["ollama", "ps"], capture_output=True, text=True).stdout.splitlines()
print("loaded:", " | ".join(ps[1:]) if len(ps) > 1 else "?")
print(f"recall {sum(results)}/{len(results)} beyond the native 32K window")
