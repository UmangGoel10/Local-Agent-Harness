"""Typed judgements from a local model, after TypeSafe AI's JEV ("System One") design: instead of free text, the model
answers a typed question and the harness reads the probability from the token distribution, then acts on thresholds
("accept when confident, escalate when unsure").

  noul(question)        -> P(yes)                       (JEV's yes/no primitive)
  choice(question, ls)  -> {label: P(label)}            (JEV's Choice primitive)

Both use Ollama's /api/chat with logprobs on a single answer token, thinking off, temperature 0, so the call is
cheap (one token generated) and deterministic. The same model that runs the agent is used, so no extra RAM.
Standard library only.
"""
from __future__ import annotations

import json
import math
import re
import time
import urllib.error
import urllib.request

OLLAMA = "http://127.0.0.1:11434"
SYSTEM = ("You are a strict senior code reviewer. Judge only from what you are shown. "
          "Answer with exactly one word as instructed, nothing else.")


def _chat(model: str, prompt: str, system: str = SYSTEM, top: int = 20, timeout: int = 600) -> list[dict]:
    body = {"model": model, "stream": False, "think": False, "logprobs": True, "top_logprobs": top,
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": prompt}],
            "options": {"temperature": 0, "num_predict": 1}, "keep_alive": "30m"}
    req = urllib.request.Request(f"{OLLAMA}/api/chat", json.dumps(body).encode(), {"Content-Type": "application/json"})
    # BAML-style retry on transient failures only (5xx, connection errors), with backoff: a judge call that fails is
    # otherwise treated as "accept" by its callers, which hides the failure
    for attempt in range(3):
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                data = json.load(r)
            break
        except urllib.error.HTTPError as e:
            if e.code < 500 or attempt == 2:
                raise
        except urllib.error.URLError:
            if attempt == 2:
                raise
        time.sleep((2, 6)[attempt])
    lp = data.get("logprobs") or []
    return lp[0].get("top_logprobs", []) if lp else []


def _mass(top: list[dict], words: list[str]) -> dict[str, float]:
    """Probability mass on each word, summed over its token variants (case, leading space)."""
    out = {w: 0.0 for w in words}
    for t in top:
        tok = t.get("token", "").strip().lower()
        for w in words:
            if tok and (tok == w.lower() or (len(tok) >= 1 and w.lower().startswith(tok) and len(tok) >= min(2, len(w)))):
                out[w] += math.exp(t.get("logprob", -99))
                break
    return out


def noul(model: str, question: str) -> float:
    """P(yes) for a yes/no question, normalised over yes+no. 0.5 when the model put no mass on either."""
    m = _mass(_chat(model, question + "\n\nAnswer with exactly one word: yes or no."), ["yes", "no"])
    tot = m["yes"] + m["no"]
    return m["yes"] / tot if tot > 0 else 0.5


def choice(model: str, question: str, labels: list[str]) -> dict[str, float]:
    """Probabilities over labels, answered as a letter (A, B, ...) so every label is one token."""
    letters = [chr(65 + i) for i in range(len(labels))]
    opts = "\n".join(f"{l}) {lab}" for l, lab in zip(letters, labels))
    top = _chat(model, f"{question}\n\nOptions:\n{opts}\n\nAnswer with exactly one letter.")
    m = {l: 0.0 for l in letters}
    for t in top:
        tok = t.get("token", "").strip().upper().rstrip(")")
        if tok in m:
            m[tok] += math.exp(t.get("logprob", -99))
    tot = sum(m.values())
    return {lab: (m[l] / tot if tot else 1 / len(labels)) for l, lab in zip(letters, labels)}


# ---------------------------------------------------------------- reviewing a diff against a task

def requirements(task_text: str) -> list[str]:
    """The task's requirement sentences, split deterministically (sentences and numbered parts). Every sentence counts:
    a task prompt is a short spec, and the sentences without an imperative are often the ones models miss (t04's
    "A basePrice of 0 is valid." and every bug description were dropped by the old cue-word filter, issue G6)."""
    text = re.sub(r"\s+", " ", task_text).strip()
    parts = re.split(r"(?<=[.!?])\s+(?=[A-Z0-9(])|\s(?=\d\)\s)", text)
    reqs = [p.strip() for p in parts if len(p.strip()) > 12]
    return reqs or [text]


def clip_diff(diff: str, max_chars: int = 12000) -> str:
    """Keep the diff readable within budget: whole hunks, files in order, lockfiles and build info dropped."""
    files = re.split(r"(?=^diff --git )", diff, flags=re.M)
    keep = [f for f in files if f.strip() and not re.search(r"^diff --git a/\S*(package-lock\.json|tsbuildinfo|next-env\.d\.ts)", f)]
    out, used = [], 0
    for f in keep:
        if used + len(f) > max_chars:
            out.append(f[: max(0, max_chars - used)] + "\n... (diff cut)")
            break
        out.append(f)
        used += len(f)
    return "".join(out)


def review(model: str, task_text: str, diff: str, per_requirement: bool = True, only_below: float | None = None) -> dict:
    """P(the diff fully implements the task) overall and per requirement sentence. With `only_below`, the
    per-requirement questions are asked only when the overall score is below it (they only name what to fix)."""
    d = clip_diff(diff)
    head = f"TASK given to a developer:\n{task_text}\n\nTHE DEVELOPER'S CHANGES (git diff):\n```diff\n{d}\n```\n\n"
    overall = noul(model, head + "Question: Does this diff fully and correctly implement everything the task asks for?")
    if only_below is not None and overall >= only_below:
        per_requirement = False
    per = [{"requirement": r, "p": noul(model, head + f"Requirement: {r}\n\nQuestion: Does the diff satisfy this requirement?")}
           for r in requirements(task_text)] if per_requirement else []
    return {"p_overall": overall, "p_min_req": min((x["p"] for x in per), default=overall), "per_requirement": per}
