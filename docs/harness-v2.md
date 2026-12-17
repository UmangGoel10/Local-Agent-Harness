# Harness v2: deterministic guardrails for local models

**Why.** In the overnight eval (`eval-design.md`), most failures came from the harness, not the models:

- 22% of tool calls failed.
- 13 runs ended with type errors.
- Agents stopped early or missed places that needed changing.

v1 results stay as the baseline, so the gain from the harness alone can be measured.

**Principle.** Wherever a rule can decide, the harness decides. The model hears only what it must act on, said once and specifically. Instructions in the prompt are a last resort, because small models follow rules unreliably and code follows them every time. Each rule is borrowed from a production tool where one exists, and checked offline before any model runs.

## What runs where

| Step | Mechanism | Where | Inspired by |
|---|---|---|---|
| A call the model already made and saw fail | Refused, with the earlier error ("change the input") | plugin `execute.before` | loop breakers in Claude Code and SWE-agent |
| Same read/grep/glob three times in a row, nothing written | Refused ("use the result you have") | plugin | same |
| `read` with a glob pattern | Rerouted to `glob` | plugin | BAML union coercion (choose the tool whose schema fits) |
| `edit` with an empty oldString on a missing file | Rerouted to `write` | plugin | same |
| Missing path | Rerouted to the one tracked file it names. For edits, only a file that contains oldString. | plugin | own data |
| Edit text not matching exactly | Repaired when the match is unique and confident: line-number prefixes, indentation, blank lines, near-miss (Levenshtein ≥ 0.9 with a clear margin) | `guardrail-core.checkEdit` | Roo Code `apply_diff`, Hermes `patch` |
| Edit text matching several places | Refused, with the line of each match | plugin | OpenCode lacks this |
| oldString equals newString, or the edit is already applied | Refused, with the reason | plugin | |
| Edit that misses on a file never read this session | Refused, and the file is shown, so the read happens automatically | plugin | Claude Code read-before-edit, made constructive |
| Edit or write that would break TS/JS syntax | Refused before anything is written; the would-be lines are shown | plugin (TypeScript parser, ~ms) | SWE-agent lint-on-edit guardrail |
| `write` over an existing file never read (via read or `cat`) | Refused | plugin | Claude Code read-before-write |
| `schema.prisma` changed | `prisma validate`. If invalid, the file is restored and the change refused. If valid, `prisma generate` runs. | plugin `execute.after` | IDE / codemod style |
| `vitest` without `run` (watch mode would hang) | Rewritten to `vitest run` | plugin | |
| `prisma migrate` / `prisma studio` (no migrations; interactive) | Refused, pointing to `npx prisma db push` | plugin | |
| Agent stops having changed nothing | One resume ("use your tools now"), decided by `git status` | runner `--nudges 1` | |
| Agent stops | Finish gate: the harness runs scoring's own check (`next typegen` + `tsc`). If there are errors, it resumes the session with them grouped by file, each with its source line, the agent's files first (at most 2 times). | runner `--finish-gate` | Aider auto-lint/auto-test loop |
| Generated-validator errors (wrong route handler signature) | Mapped back to the route file they are about | runner | |
| Agent stops: lint | `eslint --fix` on the files it changed (fix-on-save); only what cannot be fixed is sent back, with the type errors | runner finish gate (`gates.py`) | IDE fix-on-save |
| Agent stops, typecheck clean | Judge gate: a typed yes/no review of the diff. Sent back once if P(done) < 0.2, naming the weakest requirements. | runner `--judge-gate 1` | JEV ("accept when confident, escalate when unsure") |
| Tool calls written as text (Coder 14B) | Schema-aligned parsing: lenient parse of every candidate, then names, keys and types coerced to the request's tool schemas, with the fewest repairs winning | `eval/tools/sap.py`, used by `toolfix_proxy.py` | BAML `jsonish` (parser and coercer) |
| Places to change | Context hints: grep for the task's terms, `file:line` list in the first message; a term found in more than 5 files gets one line naming the files | runner `--context-hints` | Aider repo map |
| Process | Checklist → find → read → edit → check → verify | explorer-v2 system prompt | |

Removed after review:

- **Typecheck appended to every edit result.** It cost 3–8 s per edit, and mid-change errors in files not yet edited are noise. It is now available only with `GUARDRAIL_TSC_ON_EDIT=1` and limited to the files the agent touched. Type errors are handled once, at the finish gate.

Fixture changes:

- `npm run typecheck` is now `next typegen && tsc --noEmit`, so the agent's own check equals scoring's.
- `tsconfig.tsbuildinfo` is no longer tracked, so diffs stay clean. The harness's own tsc writes its build info outside the repo.

## Measured before any model ran

**Replay of all v1 OpenCode runs** (`eval/plugins/replay.ts`): every recorded edit is re-run against a virtual copy of the repo.

| Failed edits in v1 | Count | v2 outcome |
|---|---|---|
| oldString not found | 63 | 16 repaired and applied. 39 were on files the model never read: those now get the file shown. 8 remain, mostly invented code. |
| oldString identical to newString | 15 | refused with the reason |
| several matches | 9 | refused with match lines |
| already applied | 2 | refused, "move on" |
| completed edits that broke syntax | 3 | would have been refused before writing |

The replay's virtual copy drifts from the real repo in some runs, so these counts are lower bounds. One unrescued case passes when checked against the real file.

**Schema-aligned parsing of tool calls written as text** (v1 Coder 14B and others): 14 replies still contained text tool calls. The old proxy recovered 3 of them; SAP recovers 12. The other 2 are an empty array and a valid call that is now also accepted.

**Tests:**

- `eval/plugins/guardrail-core.test.ts`: unit tests.
- `eval/plugins/guardrail.plugin.test.ts`: the real plugin against a stub OpenCode host on a throwaway fixture copy. All 12 rules fire as specified.
- `eval/tools/test_sap.py`: SAP tests.
- `eval/tools/test_proxy.py`: the proxy end to end against a fake upstream. A Qwen-XML `read_file` call written as text comes back as a streamed `read` tool call.

## Known limits

- **Next 16 notes give away t08.** The project notes in the explorer-v2 prompt describe the middleware → `proxy.ts` rename. Keep them, but report t08 separately when comparing v1 with v2.
- **Hermes parity.** I first wrote that Hermes had no hook API; that was wrong. Hermes 0.22 has `pre_tool_call` (block or modify a call), `post_tool_call` and `pre_verify` (keep the turn going after edits). `eval/plugins/hermes_guardrail/` uses them to give Hermes:
  - the same finish gate (the shared `eval/tools/gates.py`)
  - the judge gate
  - the repeat breaker and the shell rules
  - Prisma regeneration

  Hermes already has fuzzy `patch` matching and LSP diagnostics after edits, so the OpenCode-only edit rules are not ported. Run it with `eval/tools/run_v2_hermes.sh`: the runner installs the plugin and a minimal config into the run's own `HERMES_HOME`. That is why `--ignore-user-config` is dropped; no user settings leak in. It runs end to end in real Hermes against the scripted fake model (`eval/tools/e2e_offline.py`): the finish gate catches the planted error, its message reaches the model, and the judge runs. It has not yet run with a real model.
- **explorer-v2 replaces OpenCode's default system prompt,** which drops its environment block. The task message carries the repo context instead.
- **Replay counts are approximate** where shell commands changed files.

## Left to the memory / context engine (HydraDB or mem0), on purpose

These are memory problems; they are not built further here:

- **Project conventions** (the Next 16 / React 19 / Prisma notes). Today they are hard-coded in the system prompt. A memory engine would store and retrieve them per project.
- **Where things live in the repo.** The grep context hints stand in for a real code index.
- **Lessons across sessions,** such as "this repo's auth lives in `lib/route-auth.ts`" or "this model tends to invent code it has not read".
- **Earlier decisions and user preferences** for this project.

Per-session state (files read or written, calls that failed) is not memory in this sense. It is kept by the plugin in `guardrail.jsonl.state.json`, so a resumed session keeps it.

## JEV-style judge (`eval/tools/judge.py`)

JEV (TypeSafe AI) is a hosted API, so there is no repo to borrow from. The design is borrowed instead:

- typed questions with probabilities instead of free text: `noul` → P(yes), `choice` → P(label)
- a rule of "accept when confident, escalate when unsure"

It runs on the model that is already loaded: a single answer token with Ollama logprobs, thinking off, temperature 0. It is used only if it separates good diffs from bad ones offline (`eval/tools/calibrate_judge.py`).

**Calibration.** The judge (qwen3.5:9b) was run on every recorded v1 coding run. It saw only the task and the diff, never the hidden tests: 49 diffs, 10 of which pass all hidden tests.

| Question | AUC (fully passing vs not) |
|---|---|
| "Does this diff fully and correctly implement everything the task asks for?" | 0.73 |
| lowest per-requirement score | 0.70 |

The first 22 diffs gave AUC 0.90; the full set is the honest number. Correct but small diffs (t02 fixes) score low (0.20–0.35), so the judge is a moderate signal and is used conservatively.

**Gate rule (`--judge-gate 1`).** When the agent stops and the typecheck is clean, the gate sends it back once if P(done) < 0.2. At that threshold, v1 would have had 23 of 39 failing runs sent back and none of the 10 passing ones. The message names up to 3 requirements with the lowest scores, and asks the agent to finish them or say which file and line covers each, so a wrong send-back costs time, not code.

Every stop is saved as `stopN.patch`, and `eval/tools/score_patch.py` scores any of them offline. That gives the exact value of each gate: the result without the send-back versus the result with it.

## Dev batch, 2026-11-30 (one run each; the 9B on the tasks it failed in v1)

| Run | v2 hidden tests | v1 | What happened |
|---|---|---|---|
| 9B t01 | **12/12 solved** | 11/12 | 0 tool errors; read 7 files before editing; slower (726 s vs 144 s) |
| 9B t02 | **10/10 solved** | 9/10 | 142 s vs 182 s; about 60% fewer input tokens |
| 9B t03 | 8/12 | 7/12 | judge P=0.76, accepted (a miss) |
| 9B t05 | 5/7 | 4/7 | timed out, so no gate ran; 1 type error left |
| 9B t06 | 9/10 | 5/10 | timed out at 1200 s; one test short |
| Qwen3 14B t01 | 8/12 | 9/12 | judge sent it back (P=0.0, correct); it claimed "done" without opening the files |
| Qwen3 14B t03 | 0/12 | — | 4 correct syntax refusals: old text cut mid-statement; then timed out |
| Qwen3 14B t05 | 5/7 | — | `'lib/prisma'` instead of `'@/lib/prisma'` (13 type errors), `export` inside an `if`; timed out before any gate |

Every intervention was checked against the transcripts, and none was a false positive. The 9B improved on all 5 tasks, with 0 tool errors in 86 calls. The runner changes made during the batch (lint fix-on-save, the zero-change nudge) reached only the Qwen3 runs.

**Fixes made from this batch** (all verified offline; they have not yet run with a model):

1. **Soft deadline** (`--gate-reserve 150`). 4 of 8 runs timed out, and so did 5 of 10 for the 9B in v1; a timed-out run never reached a gate. The runner now stops the agent 150 s before the limit, runs the finish gate, and resumes the session with the errors and the time left, or with only the time left. Tested with a fake agent: stopped, given its type error and "about 39 seconds left", fixed it, finished in time.
2. **Mid-statement edits.** When an edit's old text stops or starts inside a statement and the leftover lines are re-implemented in the new text, the replaced region is extended to them, and the model is told so. Otherwise the refusal names the exact old lines the statement spans. On Qwen3's t03 attempts, 3 of 4 would now be applied correctly; the 4th (the update call dropped) is still refused, rightly.
3. **Import paths.** `'lib/x'` and wrong-depth relative paths become `'@/lib/x'` when that project file exists and the name is not a package. This happens at edit time (plugin) and at the finish gate for TS2307 (`gates.fix_imports`), and would have removed all 13 of Qwen3's t05 errors.
4. **Grammar errors the parser misses** (`export` inside a block, and others in TS1000–1999). These are now part of the syntax gate, via a one-file program with no lib and no module resolution. That takes 4 ms per file, with 0 false positives on the 33 fixture files and 6 reference files.
5. **Judge send-backs name unvisited files:** hinted files the agent never opened or changed. For Qwen3's t01, these are exactly the files of the 4 failing tests. The message also says "read the file; do not answer from memory". The judge only sends back if at least 120 s remain.

## Review by Codex, 2026-11-30 evening: what was acted on

Test for each point: does it matter for an MVP that gives good-quality results?

| Point | Decision | What was done |
|---|---|---|
| Cleanup uses global `pkill -f` | **Fixed (real bug).** The patterns matched any OpenCode/Hermes process, including the user's own; Hermes's gateway has a command line identical to a user's gateway. | `ProcTree` in the runner records every descendant of the agent processes this run started, by parentage while they live and by start time, and kills exactly those, plus anything whose working directory is in the sandbox. No global patterns. Verified with decoy processes that copy the old patterns: they survive, while the run's Hermes gateway, OpenCode server and a planted `nohup sleep` are killed. |
| No OS-level isolation | **Done in the cheap form.** The concrete risk was an agent reading the hidden tests or reference solutions (`eval/tasks`) or another run's diff with a shell `cat`, or writing outside the sandbox; one contamination had already happened in v1. | `--seatbelt` (on in both v2 launchers) runs the agent under a per-run macOS Seatbelt profile, the mechanism Codex CLI uses. Reading `eval/tasks` and other runs' folders is denied; writes are allowed only in the sandbox, the run folder and tool caches. Network stays open because Hermes fetches its LSP tools at run time. Also, after every run the fixture template is checked against its commit; a changed template flags the run and is restored. |
| Machine-specific paths | **Skipped.** No quality value for a one-laptop MVP. | Only the real bug was fixed: `night_v4.sh` logged to a session temp folder; it now logs to `eval/runs/logs`. |
| Split the runner into modules | **Skipped for now.** A refactor right before the overnight comparison adds risk and no quality. | The gates were already split out (`gates.py`). Revisit if the runner becomes the product. |
| Keep OpenCode and Hermes guardrails aligned | **Done.** The overnight run compares the two harnesses, so any drift would make it unfair. | `eval/plugins/policy.json` is the single source for the shell rules and every model-facing message; the OpenCode plugin, the Hermes plugin and the runner all read it. `eval/plugins/test_conformance.py` runs the same cases through all three and requires identical decisions and messages. |

**New test tools**

- `eval/tools/fake_llm.py`: a scripted stand-in for Ollama (chat with tools, judge logprobs, context-length endpoints).
- `eval/tools/e2e_offline.py`: real OpenCode and real Hermes through the real runner, plugins, gates, judge and Seatbelt. It checks the gate catches a planted error, all four escape attempts are denied, nothing from the run is left running, and decoys survive. It takes about a minute, and `night_v4.sh` runs it as a pre-flight before starting Ollama, so a broken harness never wastes a night.


## Smoke before the night_v4 run (2026-12-01 evening)

Rule now followed: before any long batch, run every setup on a short task, read the bottleneck report
(`eval/tools/smoke_report.py <prefix>`), fix, then launch. Smoke batch `s4` (t02, all setups) found:

| Finding | Evidence | Action |
|---|---|---|
| Memory: daytime apps + a 10-12 GB model leave 1-3% free; the laptop hung | s4 runs: min free 1-3%, swap peak 16.5 GB; night 1 (apps idle): 6-13% | Closed apps before the night. Memory guard added to the runner (`--mem-guard`, `--mem-start`; kills the agent and unloads the model when free memory stays low; run saved as `aborted.json` and re-run later). Off by default at the user's choice. |
| Hermes + Qwen3 14B does not fit | Hermes enforces `MINIMUM_CONTEXT_LENGTH = 64_000`; the 14B at 64K is 12 GB and loads 9%/91% CPU/GPU on this Mac (GPU limit 12 GiB); s4 run starved and timed out | Setup dropped from night_v4. The time goes to extra rounds of the 9B OpenCode-vs-Hermes pair. |
| Hermes's TypeScript language server never started | Hermes installs it with npm into a fresh `$HERMES_HOME` on the first edit; the edit check gave up after ~2 s | Shared install `~/agent-eval/lsp` (typescript-language-server 6.1.0 + TypeScript 6.0.3) put on PATH for Hermes runs. e2e now checks Hermes reports the planted type error through its language server. |
| Judge threshold calibrated only for the 9B | Qwen3 14B judged a solved t02 run P(done)=0.00 and sent it back: 171 s became 677 s | Per-model thresholds in `policy.json` (`judge.thresholds`), set by `eval/tools/set_judge_threshold.py` from a calibration on 58-59 recorded diffs. 9B 0.20 (AUC 0.73), Coder 14B 0.08 (AUC 0.71), Qwen3 14B gate off (a fully passing run scored 0.00). |
| The ambiguity refusal invited a blanket replace | Coder 14B followed "or set replaceAll" and changed all 3 `NextResponse.next()` calls, breaking the normal path | Message now asks for neighbouring lines and one edit per place; replaceAll is no longer suggested. |
| 9B prompt cache misses most steps | 8 of 9 steps re-processed the whole prompt; Qwen3.5 is a hybrid (linear attention) model, so only exact continuations hit the cache; experiment C showed GGUF is no better | Known cost, not changed. |
| Model swaps | interleaved order loaded a different model on every run | Same-model runs now run back to back. |

Not changed, to measure tonight: the judge's "unvisited files" note (useful on t05, noise on t02).
