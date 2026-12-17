# Night v4 results (2026-12-01 21:40 → 2026-12-02 09:11)

Stopped by request at 09:11, after t09's first run. Raw report: `eval/runs/n2_comparison.md` (`compare_v4.py n2`).
Why each result happened: `docs/night-v4-observations.md`. Every issue, with cause and fix: `docs/issue-catalog.md`.

## What ran

| | Done | Not done |
|---|---|---|
| Coding tasks | t01-t08, all three setups | t09 (only OpenCode + 9B ran: 6/6, solved), t10 |
| QA tasks | none | t11, t12 (graded blind against a rubric) |
| Repeats | round 1 | rounds 2-3 for the 9B pair |

t06 alone took about 4.5 hours: seven re-runs while six harness problems were found and fixed. So the comparison
below rests on **8 tasks × 1 run**.

## Headline (t01-t08, adjusted)

Two raw scores are corrected here (both explained below): **t08 counts as 0/2** for every setup, because its other 8
tests pass on an unchanged repo (V7). **Qwen3's t07 is pending a re-score**: its route is correct, but the fixture
cannot load `lib/auth.ts` (E5).

| Setup | Solved (of 8) | Mean hidden-test pass | Typecheck clean | Timeouts | False "done" | Tool errors / call | Median prompt tokens |
|---|---|---|---|---|---|---|---|
| **OpenCode + Qwen3.5 9B** | **5** | **83%** | 8/8 | 4 | 1 | 5% | 243,346 |
| Hermes + Qwen3.5 9B | 3 | 82% | 6/8 | 5 | 1 | 11% | 116,979 |
| OpenCode + Qwen3 14B | 2 (3 if t07 re-scores) | 56% (69% if t07 re-scores) | 6/8 | 4 | 2 | 19% | 41,078 |

"Solved" means every hidden test passes and the typecheck is clean. "False done" means the final answer claims success
when the work is not solved.

## Per task

| Task | OpenCode + 9B | Hermes + 9B | OpenCode + Qwen3 14B | Main reason for failures |
|---|---|---|---|---|
| t01 admin role (medium) | 12/12 ✓ | 12/12 ✓ | 9/12 | Qwen3: most of its time went to thinking (M7); type errors left |
| t02 middleware fail-closed (easy) | 10/10 ✓ | 10/10 ✓ | 10/10 ✓ | |
| t03 PATCH mass assignment (medium) | 9/12 | 12/12, typecheck fails | 12/12 ✓ | 9B: needs the stored departure time (M3) |
| t04 create-flight validation (easy) | 9/10 | 9/10 | 9/10 | All three: `basePrice: 0` still rejected (M9, M10), and all claimed done |
| t05 Prisma singleton (medium) | 7/7 ✓ | 6/7 | 6/7 | Hermes: default export (M13); Qwen3: half the pattern (M11) |
| t06 booking feature (hard) | 10/10 ✓ | 8/10, typecheck fails | 0/10 | Hermes: relation not included (M15); Qwen3: replaced fields instead of adding, no `Booking` model (M16, M17) |
| t07 flight detail API (easy) | 3/3 ✓ | 3/3 ✓ | 0/3, pending re-score | Qwen3: environment (E5) |
| t08 proxy migration (medium) | 0/2 (raw 8/10) | 0/2 (raw 8/10) | 0/2 (raw 8/10) | No setup changed a file: Next 16 knowledge gap (M18), Qwen3 thinking (M7) |

## Harness: OpenCode vs Hermes (same model, Qwen3.5 9B)

- **Score:** 8 paired tasks. OpenCode better on 2 (t05, t06), Hermes better on 1 (t03), 5 ties. Mean pass difference +1
  point. Solved 5 vs 3: Hermes missed t05 (6/7) and t06 (8/10, typecheck fails), which OpenCode solved. On t03 Hermes
  passed every test but left a type error, while OpenCode missed 3 tests. Sign test p = 1.00: **no reliable
  difference** from one run per task.
- **Noise is as large as the effects.** OpenCode + 9B scored 0, 8, 9, 4, 9 and 10 across its six t06 attempts. A
  single-task difference between the harnesses is not evidence on its own.
- **Cost:** Hermes used about half the prompt tokens (median 117k vs 243k per run). It had twice the tool-error rate
  (11% vs 5%). The guardrail also repaired 8 of its root-style paths (`/lib/...`).
- **Speed:** about the same (median 14-15 minutes; both hit the limit on the hard tasks).
- **Fairness note:** both harnesses now get the same guards (shared `policy.json`, conformance-tested). Three gaps were
  closed tonight: empty replies (P5), partial-read overwrites (P6), import paths (T11). Counted runs come from
  different harness versions during the night. Every earlier run was replayed against each later rule, and re-run when a
  rule would have changed its path.

## Model on OpenCode: Qwen3.5 9B vs Qwen3 14B

The 9B is clearly ahead: solved 5 vs 2 (3), mean pass 83% vs 56% (69%). It was ahead or tied on every task except
t03. The 14B's failures were mostly model behaviour:
- long thinking before acting (t01: 9 m 40 s on the first request; t08: a 10-minute request, M7);
- replacing a line instead of adding after it (t06, twice, M16-M17);
- 19% of its tool calls failing (repeated identical edits, guessed `oldString`).

## What the harness fixed during the night (all in both harnesses unless noted)

| Fix | Issue | Measured effect |
|---|---|---|
| Resume an OpenCode turn that is empty (Ollama dropped a malformed tool call) | P5 | t06 OpenCode 9B: 0/10 → 8/10 |
| Write a half-added Prisma relation, with a note | G8 | relations became possible edit by edit (t06) |
| Removed models are never "pending" | G9 | stopped a 34-line file overwriting the 151-line schema |
| Fuzzy edits: every line must be alike; context lines kept from the file | T9 (OpenCode) | stopped a silent `Session` → `Flight` rename |
| Whole-file write over a partly read file refused | P6 (OpenCode; Hermes already did) | parity |
| Dependency installs/upgrades refused | T10 | stopped an auth-library upgrade and a made-up package |
| Unresolved-import note; Hermes gets the import-path fixer | T11 | 4 true notes in t07 |
| Removed-but-used schema field note | G10 | first version had a false positive (fixed 07:21) |
| Earlier in the night: judge reads every sentence (G6), Hermes parsed from its DB (V3), root-path repair for new files (T1), missing-import codefix (T8) | | see the catalog |

## Your decisions

1. **E5: install `@opentelemetry/api` in the fixture** (a required peer of better-auth that is missing; the install was
   blocked by the permission check). Then re-score Qwen3's t07 from its saved diff (`score_patch.py`). No re-run is
   needed.
2. **V4 and V7: fix the vacuous hidden tests** (t05 and t08 pass parts of their tests when the work is missing).
3. **M7: Qwen3's output cap / thinking budget.** At 8,192 tokens, one request can take about 10.5 minutes. Changing it
   is a different setup, not a fix.
4. **T10: keep the dependency rule?** It is one entry in `policy.json`.
5. Still open from earlier: E4 (claim check), T7 (esbuild check), G7 (judge and the model's own comments).

## For the memory engine (knowledge, not rules)

- Next 16: `middleware.ts` → `proxy.ts`, `export function proxy` (t08, every setup, M18).
- Booking capacity = sum of `seats` over CONFIRMED bookings (M14).
- Where this project keeps things: auth in `lib/auth.ts` / `lib/route-auth.ts`, no shared Prisma module before t05
  (M16, T11).
- The canonical Prisma singleton snippet (M11), and "a falsy check rejects 0" (M9).

## To finish the comparison

Run t09-t12 for all three setups, and rounds 2-3 for the 9B pair (`HOURS=… eval/tools/night_v4_step.sh`; it skips
finished runs). Then grade t11-t12 blind. With 3 runs per task, a harness difference of the size seen tonight could
start to be told apart from noise.
