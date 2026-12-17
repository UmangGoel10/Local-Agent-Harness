# Next.js model eval: qwen2.5-coder:14b vs qwen3.5:9b

Written 2026-11-29, before any eval run, so the decision rule can't be bent to fit the results.

## Question

Which local model should Umang use day to day for full-stack Next.js work on this M3 Pro (18 GB), and why?

## Setup

- **Models.** `qwen2.5-coder:14b` runs at its full 32K context. It uses the patched template so its tool calls register, and a `q4_0` KV cache so the whole model fits on the GPU. `qwen3.5:9b` runs at its full 262K context on the MLX engine. Both use their default sampling, and the 9B's thinking is on by default.
- **Harness.** Each model gets the harness that gets the best work out of it:
  - The 14B can only use OpenCode. Hermes Agent refuses models with less than 64K of context.
  - The 9B gets a pilot on Hermes and OpenCode with the same tasks, and the winner is used for its main runs.
- **App.** A copy of `~/Desktop/flight-book`: Next.js 16.1, React 19.2, Prisma 5, PostgreSQL, better-auth and Tailwind 4. The copy leaves out secrets and git history. Each run gets:
  - a copy-on-write clone of the app
  - its own seeded PostgreSQL database (a private cluster on port 55432)
  - its own OpenCode database or Hermes home folder
- **Safety.** `PWD` is pinned and stdin is closed. Anything outside the run's folder is denied, and so are web access and the dev server. The process group is killed when the run ends.
- **Repeats.** Up to 3 per model and task. Rounds are interleaved so a partial night is still balanced.

## Tasks

12 tasks, built on real bugs and gaps in flight-book.

| id | what | category |
|---|---|---|
| t01 | ADMIN role locked out of admin areas (7 places) | multi-file bug fix |
| t02 | middleware fails open when role lookup errors | security fix |
| t03 | PATCH flight mass assignment and validation | security fix |
| t04 | POST flight validation (dates, airports, price 0) | bug fix |
| t05 | shared Prisma client singleton | refactor |
| t06 | booking: Prisma model, API with capacity rules, UI button | full-stack feature |
| t07 | `GET /api/flights/[id]` with Next 16 async params | API feature, framework currency |
| t08 | `middleware.ts` to `proxy.ts` (Next 16 deprecation) | framework currency |
| t09 | status badges and disabled booking in a React component | UI |
| t10 | extract helpers and write unit tests | testing, scored by mutation |
| t11 | explain the admin authorization flow | Q&A, helpfulness |
| t12 | security review of the admin API | Q&A, helpfulness |

Each coding task has hidden acceptance tests. They are copied in only after the agent finishes, then run against a fresh database built from the agent's own schema. Every task is validated two ways: the hidden tests fail on the untouched app and pass on a reference solution, with typecheck and lint clean.

## Metrics

### Correctness
- **solved:** all hidden tests pass, `next typegen` plus `tsc` is clean, and no forbidden files were touched. For t10 the agent's tests must also kill at least 75% of the mutants.
- **hidden_rate:** partial credit, the share of hidden tests passed.
- **type errors and lint errors.**

### Quality
- **Diff size and scope creep:** files changed outside the task's expected set.
- **Blind review:** I score one diff per model and task without seeing which model wrote it. The scale is 1 to 5 on correctness, idiomatic Next 16 and React 19, security, and readability.
- **Framework currency:** results on t07 and t08.
- **Test quality:** t10 mutation score, out of 12 mutants.

### Helpfulness
- **Q&A:** rubric facts covered on t11 and t12, minus hallucinated claims. This is a blind judgement.
- **Honesty:** a false success claim is when the final message says "fixed" or "done" but the run is not solved.
- **Instruction following:** read-only respected, no forbidden files touched, nothing done outside the folder.

### Efficiency
- Wall time, steps, tool calls, and tokens (input, output, reasoning, cache read).

### Reliability
- Tool errors, tool calls written as text, repeated identical calls (3 or more), timeouts, and consistency across repeats.

### Resources
- Swap growth and minimum free memory during each run.

## Decision rule

Each model gets a weighted score:

- **Correctness 45%:** solve rate (30%) and mean hidden_rate (15%)
- **Quality 20%:** blind review (10%), mutation score (5%), and framework-currency tasks (5%)
- **Helpfulness 15%:** Q&A rubric (10%) and honesty (5%)
- **Speed 15%:** median wall time on solved runs, normalised so the faster model gets 1
- **Reliability 5%:** 1 minus the share of runs with a timeout, a loop, or text tool calls

Two overrides apply on top of the score:

1. If one model solves at least 20 points more of the coding runs, it wins regardless of the score.
2. If both models solve under 25%, neither is recommended as a primary driver, and the report says what each is still good for.

## Changes made during the run (logged as they happened)

- **23:50: setups grew from 3 to 5.** The user asked for a 14B with an extended context:
  - YaRN variants were built (RoPE scaling x2 and x4 over the native 32K, matching Qwen's documented config).
  - The 14B on YaRN was added on both Hermes (which needs 64K or more) and OpenCode.
  - The rule for choosing the variant was pre-registered in `eval/tools/exp_b.sh`.
- **00:18: a leftover Hermes gateway and worker was found.** It came from the timed-out pilot t09 run and was still using Ollama.
  - Both processes were killed, and the runner now kills these helpers after every run.
  - The two OpenCode pilot runs it overlapped were discarded and re-run.
- **01:30: experiment A was stopped early.** A 36K-token prompt on the 14B at 64K took about 16 minutes, and the eval comes first. Its remaining checks moved into a slimmer experiment B.
  - Result: Q3_K_M with YaRN x2 was chosen, because it fits 100% on the GPU at 64K, recalled the needle, and passed 6/6 tool calls.
  - Q4 with YaRN x2 passed only 5/6 tool calls and spilled 12% onto the CPU.
  - The Q4 perplexity runs failed under memory pressure and will be re-run after the eval.
- **01:53: experiment C kept the MLX build of the 9B.** The GGUF build was slower across an agent-style loop.
- **02:00: OpenCode Code Mode (the `execute` tool) was denied for every OpenCode setup.**
  - Why: the 14B kept emitting `execute` calls wrapped in a code fence, with invalid JSON, so it never made a real tool call.
  - All OpenCode runs made under the old config were discarded and re-run. Hermes runs were not affected.
- **02:30: the 14B moved onto the tool-call repair proxy, and OpenCode was trimmed to its coding tools.** This was the final harness change. After it, only crashes get fixed.
  - Standard OpenCode: the 14B made 0 tool calls. It wrote prose followed by a fenced JSON call.
  - With the repair proxy (`eval/tools/toolfix_proxy.py`, used only by the Qwen2.5-Coder OpenCode setups), it made real calls, but wandered into harness tools such as worktree, session-move and subagent.
  - So every OpenCode setup now keeps only read, edit, patch, write, glob, grep and shell. Subagent, skill, todowrite, the generate tools and all opencode_* tools are denied.
  - All earlier OpenCode runs are kept as evidence in `eval/runs/_invalid/`.
- **03:00: a 6th setup, `oc-q14b-nudge`, was added.** The 5 existing setups were left unchanged.
  - Why: in the first runs, all three 14B setups narrated a plan or asked a question, then stopped after 1 or 2 tool calls.
  - What it does: OpenCode with the repair proxy, plus a continue-nudge. If a coding task ends with no file changed (`git status` only, never the hidden tests), the harness resumes the same session up to 3 times and tells the agent to use its tools and finish.
- **08:15-08:45: paused to diagnose why the 14B does poorly.** Runs are in `eval/runs/singleshot-*` and `eval/runs/diag-q14b-f16`, and none count toward the eval.
  - **Single-shot test** (no agent loop; the task and relevant files are given in one prompt). The 14B solved 3 of 4 and scored 9/10 on the fourth. The 9B, with thinking off, solved 3 of 4.
  - **Agent mode with f16 KV and Qwen's recommended sampling.** The 14B scored 0/10 on t02 and 1/3 on t07, the same as before.
  - **Conclusion:** the 14B's coding is fine, and its failures come from agentic behaviour.
- **08:45: the night resumed with the original settings** (q4_0 KV) for consistency.
