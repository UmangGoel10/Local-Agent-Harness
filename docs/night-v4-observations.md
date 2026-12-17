# Night v4: observations, causes and fixes

A record of every run of the night_v4 comparison, written as the night goes. After each task, every failure of every
setup is traced to a cause. A cause in the harness, environment or fixture is fixed and the task is re-run; a cause in
the model is explained and left alone.

**How to read this**

- **Setups:** OpenCode + Qwen3.5 9B (`oc-q9b`), Hermes + Qwen3.5 9B (`h-q9b`), OpenCode + Qwen3 14B (`oc-qwen3-14b`),
  OpenCode + Qwen2.5-Coder 14B through the repair proxy (`oc-q14b`). Hermes + Qwen3 14B is not run: Hermes needs a 64K
  context, and the 14B at 64K is 12 GB, which spills onto the CPU on this 18 GB Mac.
- **Score:** hidden tests the agent never sees; *solved* means every hidden test passes and the typecheck is clean.
- **Cause labels:**
  - **H**: harness bug. Fixed, and the affected runs re-run.
  - **E**: environment or fixture. Fixed, and re-run.
  - **F**: fairness. One harness got something the other did not. Fixed, and re-run.
  - **J**: judge decision (the typed review that can send the agent back).
  - **M**: model limitation. Explained, not corrected. Correcting it would mean telling the model how to solve the task.
- **Two rules keep the comparison honest:**
  - Nothing is re-run without a fix behind it. Re-rolling until a better result appears would be cherry-picking.
  - No fix may carry task-specific hints.
- **Superseded runs** are moved to `eval/runs/_superseded/<time>/` and kept as evidence. Only runs made under the
  final harness are counted.
- **The issue catalog:** `docs/issue-catalog.md` lists every *kind* of issue once (symptom, cause, how found,
  fix, how to catch it next time) and is the place to learn from. This file is the per-run evidence.
- **Tools:**
  - `python3 eval/tools/triage.py <task>` shows every run's failing tests, tool timeline, errors, gates and final
    answer.
  - `python3 eval/tools/compare_v4.py` builds the comparison tables.

## Harness changes made during the night

| Time | Change | Cause | Why | Runs superseded |
|---|---|---|---|---|
| 21:50 | OpenCode resumes by session id (`--session <id>`) instead of `--continue` | H | The run's session is created `--archived`, and `--continue` (the last session in the lists) skips archived sessions. So every resume (finish gate errors, judge send-back, soft deadline, no-change nudge) went to a **new, empty session without the task**. The same bug hit 4 of 12 `oc-q14b-nudge` runs on night 1 and 1 of 3 `v2-qwen3-14b` dev runs. | all OpenCode runs t01-t03 |
| 21:50 | Same resume path for Hermes (`--continue`, which keeps Hermes's own session; checked: same session id). Hermes now also gets the soft deadline (`--gate-reserve 150`) and the runner's no-change nudge. | F | Only OpenCode had the soft deadline (stop 150 s before the limit, run the type and lint checks, resume). Hermes's nudge lived in its `pre_verify` hook, which only fires after edits, so it never fired. | all Hermes runs t01-t03 |
| 21:50 | Resume when the agent ends its turn on a line announcing an action it did not take ("Next, I will read X."), at most 2 times, with more than 120 s left. Both harnesses; the pattern is in `policy.json` (`continue_pattern`), with negations and "let me know" excluded. | H | t01 `oc-q14b` stopped on "Next, I will read the `app/dashboard/user/page.tsx` file." with 11 minutes left. | all runs t01-t03 |
| 21:45 | Project knowledge removed from the OpenCode agent prompt. Removed: Next 16 async `params`, async `headers()`, the `proxy.ts` rename, `'use client'`, error-response convention. Kept: the note that the harness regenerates the Prisma client. | F | Only OpenCode saw these notes. They are close to the answers of t07 (async params) and t08 (the proxy migration). By the project rule, project conventions belong to the memory engine, not the harness. The `proxy.ts` note also distracted `oc-q14b` on t01: it started "renaming middleware.ts to proxy.ts". | all OpenCode runs t01-t03 |
| 21:40 | Path repair: a repo path written from the filesystem root (`/middleware.ts`) becomes `middleware.ts`. Only applies when the absolute path does not exist and the repo path does. Added to both plugins. | H | t01 `oc-q9b`: 5 calls refused as "external_directory" (read `/middleware.ts`, `/lib/route-auth.ts`, ...). | (part of the re-run) |
| 21:40 | Fixture: `npm test` is now `vitest run --passWithNoTests` (fixture commit 69ef99d) | E | The preamble tells agents to use `npm test`, but the repo has no test files (the hidden tests are added only for scoring), so it always failed with exit 1. t01 `h-q9b` spent a step (about 80 s) on it. Scoring runs vitest directly, so this is unaffected. | (part of the re-run) |
| 21:40 | Finish gate also reports unused variables and imports (`no-unused-vars`) in files the agent touched | H | The fixture has zero lint warnings, so an unused name in a touched file was left by the agent. t01 `oc-qwen3-14b` defined `isAdmin`, never used it, and kept a wrong check. | (part of the re-run) |
| 21:39 | OpenCode prompt: the CHECKLIST step says the checklist is plain text in the reply ("there is no checklist tool") | H | t03 `oc-q9b` called a tool named `checklist` (refused as unknown, one step lost). | (part of the re-run) |
| 21:39 | e2e pre-flight extended. It now checks that every turn the runner resumes still carries the task (first user message plus history), that the continue fires, and that the runner's nudge resumes a Hermes session (new third scenario). | H | The session bug went unnoticed because the scripted fake model does not need context. | none |
| 21:41 | **Re-run from t01 under the fixed harness** (`eval/tools/night_v4_step.sh`, review stop after every task). First-attempt runs moved to `eval/runs/_superseded/2140-first-attempt-session-bug/`. | | | |
| 01:10 | From the BAML study (`docs/baml-production-failures.md`): (1) the judge retries transient failures (5xx, connection) twice with backoff. Before, a failed judge call silently counted as "accept". (2) `sap.py` caps nesting at depth 100, as BAML does. | H | A judge failure was hidden as an accept; a pathological reply could crash the repair proxy. | none (no judge call failed in any counted run) |
| 01:21 | The judge's per-requirement questions now use **every sentence** of the task (was: only sentences with a cue word such as *must*, *respond*, *fix*). The send-back message now says "These sentences of the task do not look done yet (a sentence that describes a bug means that bug may still be there)". | H | t04: the sentence every setup got wrong, "A basePrice of 0 is valid.", was never asked about. Neither was "It also wrongly rejects a basePrice of 0." or the opening bug description of t01-t05 (issue G6). The per-requirement scores only pick *which* sentences a send-back names; the accept/send-back decision uses the overall score, so the calibration is unchanged. | none: no counted run tonight was sent back by the judge, so no trajectory changes |
| 02:12 | **Hermes runs are parsed from Hermes's own session DB** (`hermes_home/state.db`), not its stream. The runner writes `events_db.jsonl`. Its continue rule reads the resumed turn's text from the DB. Tool results are read up to the end of their JSON, because Hermes appends language-server `<diagnostics>` after it. Tokens now mean what OpenCode's mean (`input` excludes cache reads). `reparse_hermes.py` re-parsed the 5 finished Hermes runs (metadata only). The e2e checks that a resumed Hermes turn's tool calls reach the result. | H, P | t05: Hermes's stream emits **only `init` for a `--continue` turn** and loses its `result` (with the tokens) when the runner stops it. Every resumed Hermes run (t01, t03, t05) had: tool calls undercounted (t05: 21 vs 24), **tokens = {}**, the pre-resume text as its final answer, and a continue rule that could never fire after a resume. Hermes's stream `input` also included cache reads, which `compare_v4` added again (t02: 94,526 instead of 62,489). Issue V3. | none re-run. A replay shows every resumed Hermes turn ended at the hard limit, where the continue rule is not checked, so no trajectory changes. Metadata re-parsed. |
| 02:15 | Root-path repair also covers **new files**: `/lib/prisma.ts` becomes `lib/prisma.ts` when the top folder (`lib`) exists in the repo and not at the filesystem root (so `/tmp/...` and `/usr/...` are never touched). OpenCode's `write` tool is now repaired too (it was missing from the list). Both plugins, with tests. | H | t05 `h-q9b`: `write_file /lib/prisma.ts` failed ("Read-only file system: /lib") because the old rule needs the file to exist already. One 9B step (about 97 s) was lost. | `h-q9b` t05 (replay: the only root-path call among counted runs that the old rule missed). Old run in `_superseded/0216-t05-root-path-new-file/`. |
| 02:38 | **Missing-import codefix** in the finish and soft-deadline gates (BAML adoption item 4). For "Cannot find name 'X'" (TS2304/TS2552), TypeScript's language service is asked for its quick-fixes. The import is added only when it offers exactly one (two candidate modules: nothing), and only if a re-parse shows that only import lines changed. Covers project exports (`@/lib/prisma`) and packages (`@prisma/client`), and respects `'use client'`. Both harnesses (it runs in `gates.fix_imports`). Test: `test_importfix.py`. | H | t05 `h-q9b` re-run: the soft gate at 750 s reported `lib/route-auth.ts: Cannot find name 'prisma'`; the model found it at 807 s and was killed at 900 s. | `h-q9b` t05 again. Replaying every saved gate snapshot (18) through the fix changes only that one. Previous re-run in `_superseded/0239-t05-missing-import-codefix/`. |
| 03:42 | **Empty-turn resume for OpenCode** (`--empty-retries 3`): a turn with no text and no tool call is resumed with the `empty_turn` message, after the no-change nudge. Hermes already retries such replies itself (`agent.empty_response_guard`, 3 times). New e2e scenario `oc-empty`. | P | t06 `oc-q9b`: Ollama's Qwen3.5 parser failed on a malformed tool call ("element `<function>` closed by `</parameter>`"), dropped it, and returned an empty reply twice. The single nudge was spent and the run ended at 46 s, 0/10 (issue P5). Same parse failure in t03 and t04, where the nudge recovered. | `oc-q9b` t06 (replay: the only run whose path changes; t03/t04 keep their nudge). Re-run: **8/10**. |
| 04:08 | **Half-added Prisma relations are written, not refused.** A schema whose only errors are dangling references (an undefined type, a missing opposite relation field: `policy.json` `prisma_pending`) is written, and the tool result says so (`prisma_pending`; Hermes through `transform_tool_result`, which also gives Hermes OpenCode's "client regenerated" note). Duplicates and other errors are still refused. The finish and soft-deadline gates also run `prisma validate` on a changed schema (`gates.gate_prisma`). Conformance: both classifiers agree on real `prisma validate` outputs. | H, P | t06: the per-edit gate (22:58, G5) made every edit-by-edit relation impossible, because Prisma needs both sides (issue G8). Qwen3 never got its `Booking` model in. `oc-q9b`'s re-run lost about 6 minutes to 5 refusals. Hermes lost two whole-file writes. | all three t06 runs (replay: each had refusals that are now written). Batch stopped at 04:04 and relaunched at 04:12 (`night_v4_step3.log`). It skips finished runs and re-runs t06. Old runs in `_superseded/0343-t06-empty-turn/` and `_superseded/0412-t06-prisma-pending/`. |
| 05:41 | Four guards from the t06 final-harness review, all in both harnesses unless noted. (1) **Removed models are never "pending"**: an invalid schema change that removes a model or enum is refused with `prisma_removed` (G9). (2) **Fuzzy matches need every line to be alike** (≥ 0.8, Hermes's own floor), and **context lines are kept from the file** (`keepContext`). OpenCode only, because Hermes uses its own matcher (T9). (3) **A whole-file write over a file read only in part is refused** (OpenCode; Hermes's `write_file` already does this) (P6). (4) **Dependency changes are refused**: `npm/pnpm/yarn/bun install <pkg>`, `add`, `update`, `uninstall` (T10). Plain `npm install`/`npm ci` still run. Tests: core, plugin, conformance (24 → 42 cases), importfix, SAP, e2e (4 scenarios) all pass. | H, P | t06 `oc-qwen3-14b`: read 20 of 151 schema lines, then wrote only `model Booking` over the schema, and G8's pending rule let it through (the deleted models look like dangling references). It also upgraded better-auth in `package.json` with `npm install`. t06 `oc-q9b`: a fuzzy match (0.934) accepted an invented `model Flight {` line and would have renamed `model Session`. | `oc-q9b` t06 and `oc-qwen3-14b` t06 (replay: the only runs these rules change; `h-q9b` t06's 4 schema patches removed nothing, so it is counted). Batch stopped at 05:19 and relaunched at 05:41 (`night_v4_step4.log`). Old runs in `_superseded/0541-t06-fuzzy-partialread-removed/`. |
| 06:35 | Two write-time notes, both harnesses. (1) **Unresolved imports**: after the import-path fixer, every new import is checked with TypeScript's module resolution, and one that still does not resolve gets `import_unresolved` on the tool result (T11). Hermes also gets the path fixer (`repair_cli.ts` op `import-paths`); its note moved to `policy.json` word for word. (2) **Removed schema fields still in use**: a schema write that removes fields whose names project code still uses gets `prisma_field_removed`, naming the files (G10). Both are notes, never refusals. The e2e now fails on a Hermes `hook-error` (V5). Tests: core, plugin, conformance (42 → 50), importfix, SAP, e2e all pass. | H, P | t06 under the 05:41 harness: `oc-q9b` 4/10, imported `@/lib/prisma` (does not exist here) at 268 s and heard of it only at the 1050 s soft gate. `oc-qwen3-14b` 3/10: replaced `basePrice`, then `durationMins`, while meaning to add `capacity`. Every schema validated, but the hidden test's setup and an untouched route broke. | `oc-q9b` t06 and `oc-qwen3-14b` t06 (replay: the only counted runs either note fires in). Batch stopped at 06:25, relaunched at 06:36 (`night_v4_step5.log`). Old runs in `_superseded/0635-t06-import-field-notes/`. |
| 07:21 | **The removed-field note only counts fields of the committed schema, and property-shaped uses** (`.field`, `field:`, `{ field, }`), both harnesses (G10 follow-up). Plugin test for an added-then-removed field (no note). Tests: core, plugin, conformance, importfix, e2e all pass. | H | t06 `oc-q9b` (06:35 harness, 9/10): a **false positive**. It added and then removed `Airline.bookings`, was told 4 files still use it (they had `/bookings` URLs), and spent about 5 minutes checking them instead of writing the booking page. | `oc-q9b` t06 (the note no longer fires). `oc-qwen3-14b` t06 is counted: its `basePrice` note is word for word the same under the new rule. Batch stopped at 07:19, relaunched at 07:22 (`night_v4_step6.log`). Old run in `_superseded/0721-t06-field-note-precision/`. |
| 00:58 | **Qwen2.5-Coder 14B dropped** from the comparison (user decision: it will not perform well either way). Its runs moved to `eval/runs/_dropped/`; the batch now runs 3 setups. | | | all `oc-q14b` runs excluded |
| 00:55 | Imports sent as an edit with an **empty oldString** are inserted after the file's last import (or after a leading `'use client'`), skipping imports that already exist. The TypeScript parser decides where the import section ends. Both harnesses (Hermes through `repair_cli.ts`). | H | t03 `oc-q14b`: it used `Flight` without importing it, tried `edit(oldString: "", newString: "import { Flight } …")`, and OpenCode refused with "oldString must not be empty". | none (replay: no counted run of the 3 remaining setups made such an edit) |
| 00:58 | The batch script starts its own `caffeinate` (I5), and the batch was restarted from t04 with 3 setups. | E | | |
| 23:45 | **Deterministic bracket repair** (BAML's principle applied to code), in both harnesses. When an edit's newString is short of, or has one extra, bracket compared with the text it replaces, the harness applies the one fix the TypeScript parser accepts (missing closer at the end or before a trailing `;`, a dropped leading closer, or an extra trailing closer) and tells the model. It refuses only when the fix is not unambiguous: more than one bracket off, a fix that would fit at both start and end (BAML's ambiguity rule), or template literals. OpenCode: in the guardrail, before the syntax gate. Hermes: `repair_cli.ts` runs the same TypeScript code from the plugin's `pre_tool_call` (about 0.35 s per code patch). | H, P | User feedback: a missing bracket should be corrected deterministically, not bounced back to the model. While building it, `export function f( {` + `})` was found to *parse* (as a bodiless signature) yet mean nothing. Hence the one-bracket limit. | none. Replaying the only syntax refusal among counted runs (`oc-qwen3-14b` t02 re-run, refused "'catch' or 'finally' expected") through the repair gives no fix, so its path would not change. |
| 23:40 | Fuzzy match carries boundary closers: when a "similar" match covers closers the model left out at the edges (`  } catch {` for its `  catch {`) and its newString keeps that line, they are put back (`carryBoundary`, with tests). | H | t02 `oc-qwen3-14b`: the edit was refused 5 times for a syntax error ("'try' expected") because the replacement dropped the `}` that closes the `try`. The model never saw why. | `oc-qwen3-14b` t02 (re-run) |
| 23:40 | Repeated-miss escalation (`miss-again`): from the 2nd oldString miss in a row on a file the model has read, the edit is refused and the lines most like its oldString are shown. The count resets on a read or a successful edit. | H | t02 `oc-q14b`: 14 edits with an invented oldString, each slightly different (so not "repeats"), each answered only with "Could not find oldString". | `oc-q14b` t02 (re-run) |
| 22:58 | Prisma gate before the write. A schema edit or write that would not pass `prisma validate` is refused before anything is written, the same way the TypeScript syntax gate works. The refusal counts as a failure, so an identical retry is blocked as a repeat. Added to both plugins (Hermes: `write_file`, and exact `patch` replacements), with one shared message in `policy.json` (`prisma_refused`). | H, P | t01 `oc-q14b` (2nd attempt): the old after-hook *undid* invalid edits, but the tool result still began "Edited prisma/schema.prisma (1 replacement)", and an undo did not count as a failure. The model sent the same invalid edit (`ADMIN` → `AIRPORT_MANAGER`, a duplicate enum value) 7 times, then "fixed" the schema by **deleting `ADMIN`**, and scored 0/12. Hermes's plugin only reported invalid schemas and never undid them. | `oc-q14b` t01 (re-run). The other t01 runs never edited the schema. |
| 22:45 | Continue detector widened: the last 3 lines are checked, and step headings that start with an imperative verb also count ("### Step 5: Edit `app/dashboard/page.tsx`"). 15 unit cases. A replay over every finished run shows it changes only `oc-q14b` t01. | H | t01 re-run: `oc-q14b` ended on "Let's move on to the next step… ### Step 5: Edit … - Ensure …", which the last-line check missed. | `oc-q14b` t01 (re-run) |
| 22:44 | `caffeinate -ims -w <batch pid>` keeps the Mac awake for the whole batch. The runner records `slept_seconds` (wall-clock minus awake time). | E | The Mac idle-slept at 22:28 (sleep setting: 1 min), slept again for a "Dark Wake Thermal Emergency" (likely lid closed while hot), and woke at 22:33:46. Runs freeze while asleep. | none (the agent's time budget counts awake time only, see t01 re-run) |
| 20:10 | Guardrail no longer suggests `replaceAll` when oldString matches several places | H | Smoke run: `oc-q14b` followed the suggestion and replaced all 3 `NextResponse.next()` calls, breaking the normal path. | before the night |

## t01-admin-role (medium): ADMIN must be treated as an admin everywhere

### First attempt (20:16-20:56): superseded, explained

| Setup | Hidden tests | Time | Ending |
|---|---|---|---|
| oc-q9b | 12/12 solved | 8.6 min | summary, judge accepted (0.71) |
| h-q9b | 11/12 | 15.0 min (time limit) | killed while re-reading files |
| oc-qwen3-14b | 10/12 | 12.4 min | finish gate sent back 2 type errors; "fix" broke the logic |
| oc-q14b | 7/12 | 3.5 min | judge sent back (P=0.003); then stopped on "Next, I will read ..." |

**oc-q9b (solved).** 7 tool errors, all harmless:
- 5 × path from the filesystem root (`/middleware.ts`), refused as external_directory: **H**, fixed by the path repair.
- 1 × `write` of a checklist file outside the repo: **M**, harmless.
- 1 × `grep` in a folder called `repo`: **M**. The model read "the repository is the current directory" as a folder name.

**h-q9b (11/12, timeout).**
- **The failing test:** the redirect page still sends ADMIN to `/dashboard/user`. The model read `app/redirect/page.tsx`
  at 134 s but ran out of time before editing it.
- **Why it ran out of time:** each step took about 80 s late in the run (four patches between 316 s and 548 s). The
  Qwen3.5 9B mixes attention with linear-attention layers, so its cache can only be reused when a prompt extends the
  previous one exactly; in practice almost every step reprocessed the whole prompt. Hermes's prompt is also larger,
  with more tools and full-file reads.
- **Two steps were wasted:**
  - `npm test` failed with "No test files found": **E**, fixed.
  - A read of a guessed path, `app/api/admin/page.ts`: **M**.
- **No soft deadline:** OpenCode would have been stopped at 750 s, checked, and resumed with a time warning. Hermes
  was not: **F**, fixed.
- **Labels:** M (speed) + E + F.

**oc-qwen3-14b (10/12).**
- **The failing tests:** ADMIN is blocked on `/dashboard/admin` and `/api/admin/flights`.
- **What happened:** it replaced `const isAirportManager = …` with `const isAdmin = role === 'ADMIN' || role === 'AIRPORT_MANAGER'`
  but left the two uses of `isAirportManager`. The finish gate reported the 2 type errors. The model then "fixed" them
  as `role !== 'airportManager'`, a role that does not exist, and left `isAdmin` unused.
- **Why:** the finish-gate message went to a **new session without the task or its own earlier edits** (the session
  bug, **H**), so the model patched the error lines blind.
- **What would have helped:** an unused-variable report would have pointed at the leftover `isAdmin` (**H**, added).
  The typecheck could not catch it, because `role` is a plain string in the fixture.
- **Labels:** H + M.

**oc-q14b (7/12).**
- **Misreading the task:** it started from a checklist that inverts the task ("Ensure ADMIN users get 403…"): **M**.
- **Distraction:** it then went after a `proxy.ts` rename that the task never asked for. That came from the OpenCode
  prompt's Next 16 notes: **F**, removed.
- **What it did fix:** it edited `middleware.ts` (wrongly) and, after the judge send-back, `app/dashboard/admin/page.tsx`
  (correctly).
- **How it ended:** the session ended on "Next, I will read the `app/dashboard/user/page.tsx` file." **H** (continue
  rule added). Because of the session bug (**H**), the send-back also went to a context-free session.
- **Labels:** M + F + H.

### Re-run under the fixed harness (21:41-22:40, plus `oc-q14b` again at 22:45)

| Setup | Hidden tests | Time | What the harness did |
|---|---|---|---|
| oc-q9b | **12/12 solved** | 14.0 min | soft deadline at 751 s (clean) → resumed **in the same session** → finish gate clean |
| h-q9b | **12/12 solved** | 15.0 min (limit) | soft deadline at 750 s (clean) → resumed via `--continue` → finished. First attempt: 11/12. |
| oc-qwen3-14b | 9/12, 1 type error | 15.0 min (limit) | soft deadline at 750 s → resumed; time ran out |
| oc-q14b | 6/12 (superseded, re-run with the wider continue detector) | 4.8 min | judge sent back (P=0.016) in the same session; ended on a plan |

**The session fix holds:** each OpenCode run has exactly one session id.

**oc-q9b (solved).**
- One oldString miss in `app/redirect/page.tsx`, recovered by re-reading: **M**, harmless.

**h-q9b (solved).**
- No tool errors and no guardrail events.
- The soft deadline was the difference against the first attempt: there the run was killed at 11/12. **P2**
  confirmed useful.

**oc-qwen3-14b (9/12, timeout).**
- **The first model request took 9 min 40 s** (Ollama log: 22:14:30 → 22:24:10). That was for 2,379 tokens in and
  721 visible tokens out. At about 12 tokens/s, it means roughly 7,000 hidden thinking tokens before the first action,
  so the model spent 64% of its 15-minute budget thinking: **M** (thinking mode).
- **After the soft deadline** it made the right first edit (`lib/route-auth.ts`), but that edit left a type error
  (`string | null` passed as `string`). It then edited `app/dashboard/admin/page.tsx` and tried `middleware.ts`
  without reading it (the autoread guard showed it the file). Time ran out before the middleware and the redirect
  page were fixed.
- **Labels:** M (thinking time).
- **A sleep in the middle:** the Mac slept 22:28-22:33 in the middle of this run (E, see the change log). Awake time
  is what counts, so the agent still got its 15 minutes. The run log looks odd as a result: model calls appear after
  the "deadline", but the deadline is in awake time.

**t01, final (counted) runs:**

| Setup | Hidden tests | Time | Cause of any failure |
|---|---|---|---|
| oc-q9b | 12/12 solved | 14.0 min | — |
| h-q9b | 12/12 solved | 15.0 min | — |
| oc-qwen3-14b | 9/12 | 15.0 min | M7: 64% of the time budget went on thinking before the first action |
| oc-q14b | 12/12 solved (3rd attempt) | 1.3 min | — |

**Variance warning.** The Coder 14B produced **6/12, 0/12 and 12/12** on the same task in three samples. The third
attempt never touched the schema, so the Prisma gate was not what changed. It was a different sample. Only the run
under the final harness counts, and re-runs were triggered by fixes, never by scores. But one run per task cannot
separate setups reliably; see V2 in the catalog.

**oc-q14b, 2nd attempt (0/12): superseded.**
- **The continue rule worked:** it fired once.
- **But the model wandered into `prisma/schema.prisma`,** which the task never needs.
- **The repeated edit:** it tried `ADMIN` → `AIRPORT_MANAGER` (a duplicate enum value) 7 times. Each time the
  guardrail undid it, but the tool result started with "Edited… (1 replacement)" and the undo did not count as a
  failure, so the repeat breaker never fired: **H**.
- **The deletion:** it then removed `ADMIN` from `enum UserRole`, a valid schema the guardrail accepted. The hidden
  test suite creates ADMIN users, so all 12 tests could not run: **M**, a destructive, out-of-scope edit.
- **The false claim:** it claimed "Task completed successfully" at 115 s: **M5**.
- **Fix:** the Prisma gate now refuses before writing, in both plugins.

**oc-q14b, 1st attempt (6/12): superseded.**
- **It inverted the task again** (checklist: "Ensure ADMIN users get 403…"): **M1**.
- It also rewrote middleware so USER is no longer restricted: **M**.
- **The judge send-back was correct** (P=0.016), and this time the model saw it **in the same session** (S1 fixed).
- **The ending:** a plan ("Let's move on to the next step… ### Step 5: Edit `app/dashboard/page.tsx`"), which the
  last-line continue check missed: **H**, the detector was widened. Re-run at 22:45.

## t02-middleware-fail-closed (easy): role lookup failure must fail closed

### Run under the fixed harness (22:59-23:28)

| Setup | Hidden tests | Time | Notes |
|---|---|---|---|
| oc-q9b | **10/10 solved** | 2.0 min | no tool errors; judge accepted (0.30) |
| h-q9b | **10/10 solved** | 2.9 min | no tool errors |
| oc-qwen3-14b | 5/10, no file changed (superseded, re-run) | 15.0 min (limit) | 5 refused edits, see below |
| oc-q14b | 4/10 (superseded, re-run) | 8.7 min | 16 failed edits, false "done" |

**Re-runs with the boundary carry-over and miss-again (23:31-):**
- `oc-qwen3-14b`: **10/10 solved** in 5.7 min. One ambiguous edit and one syntax refusal ("'catch' or 'finally'
  expected"), both recovered by the model.
- `oc-q14b`: 4/10, 4 type errors left. Every new mechanism fired, and the model still did not act:
  - miss-again showed it the right lines once;
  - continue fired twice, both times on "Let's proceed with the edit.";
  - the finish gate fired twice, each time with the 4 type errors.
  Its edits referenced variables that do not exist (`req`, `error`). After every send-back it answered with plans and
  proposed code in markdown ("Let's address each error one by one…") instead of tool calls. These were not tool calls
  the repair proxy missed: the replies hold no JSON-like call at all. Turning a free-form code block into an edit would
  mean guessing which code it replaces, which is ambiguous, so it is refused by BAML's own rule. **M** (plan-only
  turns, invented identifiers). This run counts.

**t02, final (counted) runs:**

| Setup | Hidden tests | Time | Cause of any failure |
|---|---|---|---|
| oc-q9b | 10/10 solved | 2.0 min | — |
| h-q9b | 10/10 solved | 2.9 min | — |
| oc-qwen3-14b | 10/10 solved (re-run) | 5.7 min | — (first run: stuck on a dropped `}`, fixed by T3) |
| oc-q14b | 4/10 (re-run) | 7.5 min | M: wrong branch, invented identifiers, plan-only turns after every send-back |

**oc-qwen3-14b (5/10, no change): first run under the fixed harness, superseded.**
- **The edit:** it read `middleware.ts` and wanted to replace the role-lookup `catch` block (the right place).
- **Attempt 1:** its oldString `return NextResponse.next();` matched 2 places (ambiguous, refused).
- **Attempt 2:** it wrote `  catch {…}`, but the file reads `  } catch {…}`. The fuzzy matcher found the spot (0.949),
  but the model's newString also began `  catch {`, so applying it would delete the `}` that closes the `try`. The
  syntax gate refused: "'try' expected".
- **The loop:** it then sent the identical edit 4 more times over about 10 minutes, each blocked as a repeat, and never
  saw the missing brace.
- **Labels:** **H** (the repair could carry the closer over; now it does) + M (it never read the refusal's excerpt
  closely).

**oc-q14b (4/10).**
- **The loop:** 14 edits whose oldString is not in the file. It was "replacing" its own imagined version of the
  unauthenticated branch (`if (!user) { if (request.nextUrl.pathname…`). Each variant was slightly different, so only
  the exact repeats were blocked, and each other attempt got the bare "Could not find oldString": **H** (miss-again
  added).
- **The edit it finally made:** a fuzzy indentation match applied one edit, in the wrong branch again (**M2**, as in
  the first attempt).
- **The ending:** it claimed "The task is complete… typecheck has passed" (**M5**). The judge accepted at 0.27, above
  its 0.08 threshold (**J**).

### First attempt (20:56-21:10): superseded (session bug), explained below

| Setup | Hidden tests | Time | Ending |
|---|---|---|---|
| oc-q9b | 10/10 solved | 3.0 min | summary, judge accepted (0.38) |
| h-q9b | 10/10 solved | 2.6 min | summary, judge accepted (0.25) |
| oc-qwen3-14b | 5/10, no file changed | 4.3 min | "The task is unclear… Please provide detailed requirements." |
| oc-q14b | 4/10 | 2.2 min | false "done", judge accepted (0.34) |

**oc-qwen3-14b (no change).**
- **First turn:** it globbed `middleware.ts`, then ended its turn with an empty reply (53 output tokens, no text): **M**.
- **The nudge:** "You have not changed any files yet…" went to a **new session**. The database shows a second session
  titled "Typecheck" holding 2 parts, and the nudged turn's context was about 2,300 tokens, smaller than the original
  prompt (2,589).
- **What the model saw:** with no task in front of it, the model rightly answered that the task was unclear.
- **Labels:** **H**, the root cause of the session-bug finding. M for the empty first turn.

**oc-q14b (4/10).**
- **The edit guardrails worked as designed:**
  - It edited before reading: the autoread refusal showed it the file.
  - It repeated the identical failing edit: the repeat refusal.
  - Two indentation mismatches were repaired by fuzzy matching.
- **Where it went wrong:** it put the fail-closed logic in the **unauthenticated** branch (`if (!user)`) instead of the
  `catch` around the role lookup. Network errors still pass (200), and a real 401 now becomes 503: **M**.
- **The judge:** it scored the diff P=0.34, above the Coder 14B's threshold of 0.08, so the run was not sent back.
  **J**: a false accept, within the calibrated trade-off. On the calibration set, a threshold high enough to catch
  this would also have sent back fully passing runs.
- **The final answer:** it claimed success ("The typecheck passed successfully"), which is a **false "done"**: M.

## t03-patch-mass-assignment (medium): PATCH must whitelist fields, validate, and keep durationMins right

### First attempt (21:10-21:36): only the two 9B runs finished; superseded, explained

| Setup | Hidden tests | Time | Ending |
|---|---|---|---|
| oc-q9b | 8/12 | 15.0 min (time limit) | soft deadline at 750 s; resume went to an empty session |
| h-q9b | 10/12 | 10.9 min | summary, judge accepted (0.62) |
| oc-qwen3-14b, oc-q14b | not run | | stopped once the session bug was found |

**oc-q9b (8/12, timeout).**
- **The failing tests:** an invalid date is not rejected, and `durationMins` is not recomputed.
- **What happened:**
  - Its first call was to a tool named `checklist`, which does not exist. The prompt's "CHECKLIST:" step reads like a
    tool name to a 9B: **H**, reworded.
  - It then spent 2.7 minutes generating one large edit whose oldString did not match: **M**, slow generation and
    the prompt-cache cost.
  - The soft deadline stopped it at 750 s with a clean typecheck. The resume, "about 150 seconds are left, finish the
    most important items", went to a **new empty session** (the session bug, **H**).
- **Labels:** M + H.

**h-q9b (10/12).**
- **Wasted calls:**
  - Two reads of paths written from the filesystem root (`/app/api/admin/flights/[id]/route.ts`,
    `/prisma/schema.prisma`) returned "File not found": **H**, the Hermes plugin now repairs them like OpenCode's.
  - `npm test` failed with "No test files found": **E**, fixed.
- **Fixed by the model itself:** a typo, `departmentTime`, caught by its own `npm run typecheck`.
- **The failing tests:** when only `arrivalTime` is sent, it must be checked against, and the duration recomputed
  from, the departure time **stored in the database**. The model validated only the fields in the request body: **M**,
  a missed requirement.
- **The judge:** it accepted at 0.62 (**J**, false accept). This half-done diff looks complete to a reader of the diff
  alone.

### Under the fixed harness (23:46-00:33): explained, counted

| Setup | Hidden tests | Time | Cause of any failure |
|---|---|---|---|
| oc-q9b | 9/12 | 15.0 min (limit) | M3: missed the stored-departure requirement. Ran out of time fixing lint errors the soft deadline reported. Also 2 Ollama 500s (see I6). |
| h-q9b | 12/12, typecheck fails (2 × TS2769), not solved | 15.0 min (limit) | Logic right. The soft deadline reported 5 errors and it ran out of time fixing them (I3: about 80 s per step late in the run). |
| oc-qwen3-14b | **12/12 solved** | 11.9 min | — |
| oc-q14b | 8/12 (dropped later) | 4.1 min | Missing `Flight` import (led to the empty-oldString fix) plus missing validation logic (M) |

**Ollama 500s during `oc-q9b`.** At 23:59:20 and 00:01:50 the model call failed at about 60 s, while Ollama was still
processing an 18K-token prompt. Two controlled tests with the fake model ruled out an OpenCode timeout:
- headers held back for 75 s: one request, no abort;
- headers sent, then 75 s of silence: one request, no abort.

Ollama's own log shows its internal request to the MLX runner ending at 60-70 s. The cause is inside Ollama, not the
harness (I6). OpenCode retried, and the run went on. No harness fix exists, so nothing was re-run.

## t04-create-flight-validation (medium): POST must reject bad dates, arrival before departure, origin = destination, negative prices, and accept a price of 0

### Run (01:01-01:15): explained, counted

| Setup | Hidden tests | Time | Failing test | Cause |
|---|---|---|---|---|
| oc-q9b | 9/10, typecheck clean | 4.2 min | missing field -> 400 (got a Prisma 500) | **M10**: it saw that the original guard `\|\| !data.basePrice` rejects 0 and **deleted the whole missing-fields check**, so a request without `flightNumber` reaches `prisma.flight.create` and crashes. It also added the same validation to the PATCH route, which the task did not ask for (no test broke). |
| h-q9b | 9/10, typecheck clean | 4.0 min | basePrice 0 is valid -> 201 (got 400) | **M9**: it added a correct `basePrice < 0` check but **kept the original guard `\|\| !data.basePrice`** above it, which rejects 0 first. It even wrote a comment on top of that line and said in its plan "Current check at line 43 just checks if basePrice exists". Final answer: "now accepts 0", "Tests pass (`npm test`)". That test run found **zero test files** (E4). |
| oc-qwen3-14b | 9/10, typecheck clean | 5.6 min | basePrice 0 is valid -> 201 (got 400) | **M9**, same as h-q9b: new check correct, old falsy guard left in place. |

All three claimed success (counted as "false done").

**Was it the harness?** I checked four places.
1. **Tool calls.** 0 tool errors, 0 guardrail interventions, typecheck and lint clean. The edits applied as sent.
2. **Judge.** It accepted both 9B runs (P = 0.89 and 0.65; threshold 0.2). Qwen3 has no judge (G1). Per-requirement
   questions are only asked when the overall score is below the threshold, so `p_req` was empty by design. But
   checking them showed a real bug: the requirement splitter dropped "A basePrice of 0 is valid." (G6, fixed at
   01:21). Re-judging the three diffs offline with the fix (9B judge):

   | Diff | Overall | "A basePrice of 0 is valid" | True? |
   |---|---|---|---|
   | h-q9b | 0.89 | 0.94 | no, rejects 0 |
   | oc-qwen3-14b | 0.56 | 0.08 | no, rejects 0 |
   | oc-q9b | 0.62 | 0.92 | yes, accepts 0 |

   - The h-q9b diff fooled the judge with its own comment `// Validate basePrice is a non-negative number (0 is valid)`.
     With the added comments stripped it drops to 0.62, but the correct diff also drops (to 0.71): G7, not adopted.
   - A reworded question ("if the sentence describes a bug, is that bug fixed?") stops bug descriptions scoring low,
     but lifted the Qwen3 diff's 0-price score to 0.82, so it was not adopted either.
   - Every overall score stayed above 0.2 in every variant (lowest 0.35). **No judge change would have sent any of
     these runs back.** Three diffs are evidence, not a calibration set.
3. **Environment.** The `npm test` fix from 21:40 (E1) makes a repo with no tests exit 0. Hermes read that as
   "Tests pass" (E4). It did not cause the bug, but it made the false claim look verified.
4. **Time.** No run was near the limit (4-6 min of 15).

**Correction and re-run: none.** The failures are the models' logic (M9, M10). The only harness defect found (G6)
does not change any trajectory, because no run was sent back.

**Considered and not done:**
- **A "falsy zero" lint**, which would flag `!x` on a value the same function later treats as a number. It would
  catch this exact bug, a common one in production JavaScript. But it was designed after seeing t04 fail, so it
  is teaching to the test. Evaluate it after the night on other code.
- **A claim check.** If the final answer says tests pass but no test ran, send it back. This is deterministic and
  generic (E4). It is a new send-back with unknown cost for a 9B (writing a route test with Prisma is a big step).
  It is left as the user's decision, not added mid-night.

**For the memory engine (not the harness):** "when you add validation, read the existing guard clauses on the same
field first; `!x` rejects 0 and empty strings". This is a reusable coding lesson, the kind memory should inject.

## t05-prisma-singleton (medium): one shared Prisma client in lib/prisma.ts, used everywhere

### Run (01:22-02:07): explained

| Setup | Hidden tests | Time | Cause of any failure |
|---|---|---|---|
| oc-q9b | **7/7 solved** | 15.0 min (limit) | Done by 589 s. The rest was its own typecheck, lint and test runs at about 80 s per 9B step (I3). The timeout did not hurt the result. |
| h-q9b | 2/7, typecheck fails | 15.0 min (limit) | See below. **Superseded and re-run** (root-path fix). |
| oc-qwen3-14b | 6/7, typecheck clean | 13.9 min | **M11**: `lib/prisma.ts` *reads* `globalThis.prisma` but never *stores* the client there, so after a hot reload (`vi.resetModules()`) a second client is made. The test library then overflowed its stack printing the two clients, which is why the error is a RangeError. The judge is off for this model (G1); typecheck and lint cannot see it. |

**h-q9b, step by step** (from Hermes's session DB; the event stream lacked the last 3 calls, see V3):
1. 0-100 s: read all 14 files that construct a client, in two steps. Good.
2. 193-466 s: two searches and two `ls` calls (one of them `ls -la /lib/`, which fails). Exploration it did not need.
3. 567 s: `write_file /lib/prisma.ts` failed with "Read-only file system". The root-path repair only covered files that
   already exist (T1 gap, fixed at 02:15). 97 s lost.
4. 664 s: the same file written with the full sandbox path. It used `globalThis.prisma` with no declaration, so
   there are type errors but no syntax error.
5. 750 s: soft deadline. The gate reported 2 errors and the run resumed.
6. 770 s: patched 2 of the 12 files.
7. 875 s: "fixed the typing" by rewriting the file with `declare globalThis.prisma;`. **The TypeScript parser accepts
   this line** (no parse error; tsc reports only "Cannot find name 'declare'"). esbuild, which vitest uses, rejects
   it, so 3 more tests failed to load. Killed at 900 s.

Each 9B step took about 95 s on a 30-40K token context (I3). At that speed 15 minutes is about 10 steps, and the
task needs 14 file changes.

**Fixes:**
- **V3:** parse Hermes from its session DB. Metadata only; no trajectory changed.
- **T1 extension:** root-path repair for new files. This changes only `h-q9b` t05, which is re-run.

**Not done:**
- **Checking new code with esbuild as well as the TypeScript parser** (candidate T7). The finish gate's typecheck
  already reports the line, and the plugin files are in use by the re-run.
- **A rule that would catch M11** (a cache read without a write). That would be teaching to the test.

### Re-run 1 of h-q9b (02:16-02:31, root-path fix): 4/7, superseded

The root-path repair worked: `write_file /lib/prisma.ts` succeeded at 100 s, and all 14 files were rewritten by
525 s (this time by `write_file` of whole files, two batches of parallel calls). Two problems were left:
- `lib/route-auth.ts` was rewritten without its `prisma` import (TS2304). The soft gate reported it at 750 s; the model
  read the file at 807 s and was killed at 900 s. This is the case BAML adoption item 4 covers, so it was built
  (02:38) and the run was re-run again.
- The hot-reload test still fails (M11, the same half-pattern as Qwen3).

### Re-run 2 of h-q9b (02:39-02:54, missing-import codefix): 6/7, typecheck clean, counted

- Every file was converted by 698 s. At the soft deadline the gate's new codefix added the one missing import
  (`import prisma from "@/lib/prisma"` in `lib/auth.ts`), and the typecheck went to 0 errors with nothing sent back.
- **The one failure is the model's (M13).** The task asks for "one shared client named `prisma`", and it wrote
  `export default prisma`, importing it that way in all 14 files. That is consistent, so the typecheck cannot see it.
  The judge did not run because the run ended at the time limit.
- **The hidden test passes vacuously (V4).** "Re-importing after a module reset reuses the same client" compares
  `mod.prisma` twice, and with no named export both are `undefined`, so it passes. Test 1 still fails the run, so
  the score is right. The test should first assert the export exists. It is left unchanged mid-night.

**t05 counted:**

| Setup | Hidden tests | Typecheck | Note |
|---|---|---|---|
| oc-q9b | 7/7 solved | clean | |
| h-q9b | 6/7 | clean | default export instead of named (M13); after 2 harness fixes (T1 extension, T8) |
| oc-qwen3-14b | 6/7 | clean | reads the global cache but never writes it (M11) |

**Fairness note on the two re-runs.** Hermes t05 was run 3 times, and each re-run was triggered by a specific harness
fix that the replay showed changes this run's path (and no other counted run's). Both fixes apply to both harnesses.
The OpenCode runs were not re-run because no fix changes their trajectory.

**Benign "tool errors":** 8 of Qwen3's 9 tool errors are the harness saying "already applied". The finish gate's import
fix had already rewritten `../lib/prisma` to `@/lib/prisma` in those files, and the model then sent the same edit.
These are no-op notices, not model mistakes (see O8).

## t06-booking-feature (hard, 20 min): Booking model + POST /api/bookings + "Confirm booking" button + db push

### First run (02:55-03:36): 0/10, 0/10, 1/10, explained, superseded

| Setup | Hidden tests | What happened |
|---|---|---|
| oc-q9b | 0/10 in 46 s | Both turns were a reasoning block and then nothing. **Ollama dropped a malformed tool call** (its Qwen3.5 parser failed on `</parameter>` nesting) and returned an empty `stop` reply. The nudge was spent on the first, and the second ended the run. Hermes would have retried internally (P5). |
| h-q9b | 0/10, 20 min | 14 exploration steps (0-618 s; repeated `find`, `ls` and searches for files it had already found, M12). Then 4 schema attempts: a duplicate `model User` (correctly refused), an `old_string` miss, and 2 whole-file writes refused for one `Airport.bookings` with no opposite field (a model mistake, but each write cost about 100 s). No file changed. |
| oc-qwen3-14b | 1/10, 20 min | The `BookingStatus` enum went in. Adding the relation **deadlocked**: `bookings Booking[]` on `User` was refused ("Type Booking is neither a built-in type"), and `Booking` alone would be refused too ("missing an opposite relation field"). The route was written against the generated client, which had no `booking` model (13 type errors). Claimed "Fixed all TypeScript errors". |

### Re-run of oc-q9b with the empty-turn fix (03:43-04:04): 8/10, superseded by the schema fix

The empty-turn resume was not needed: this time the first tool call parsed. The run then lost about 6 minutes to 5
schema refusals before a whole-file write went through (G8), wrote the booking page at 1149 s of 1200, and failed
"Confirm booking" and one capacity test. Superseded because the 04:08 change alters its path.

### Final harness of 04:13 (04:13-05:13): 9/10, 8/10, 0/10, all at the 20-minute limit

| Setup | Hidden tests | What happened | Counted? |
|---|---|---|---|
| oc-q9b | 9/10, 20 steps, timeout | The schema went in, and the pending note worked: `bookings Booking[]` was written with the note. Then an edit with an **invented context line** (`model Flight {` where the file has `model Session {`) was accepted by the fuzzy matcher at 0.934, and only the schema gate stopped a rename of `Session` (T9). The model rewrote the whole schema (about 100 s). A whole-page write was refused for `await` in a non-async `'use client'` component (correct: an async client component is invalid). It ended with 6 type errors. Failed test: **the capacity check counts bookings, not seats** (201 where 409 is expected, M14). | no: re-run (T9 changes its 186 s edit) |
| h-q9b | 8/10, 22 steps, timeout | **The pending note worked as designed**: 3 schema patches over 4 minutes (User side pending, Flight side pending, then valid). The route uses `flight.airplane.capacity` without including the relation. Typecheck said so at 825 s (TS2551), but the model then edited the page and the cancelled-flight check, and the error remained (M15). Both capacity tests fail on `undefined.capacity`. A `read_file` on a directory errored (Hermes has no directory listing in `read_file`); it was one of 3 parallel calls in the first step, so it cost no extra turn. | **yes** (replayed: no new rule changes it) |
| oc-qwen3-14b | 0/10, 10 steps, timeout | First turn (257 s): wrote the route **without reading anything**, importing `auth` from `@better-auth/nextjs` (made up). 6 identical-edit refusals, then `npm install @better-auth/nextjs` (failed) and `npm install better-auth` × 4, which **upgraded the auth library in `package.json`** (T10). At 1016 s it read 20 schema lines, and at 1108 s wrote a 34-line schema with only `model Booking`, which **the pending rule wrote** (G9; the overwrite guard counted the partial read, P6). | no: re-run (G9, P6, T10 change its path) |

**Why both 9B runs timed out.** Each step takes 60-100 s, and the task needs a schema, a route and a page.
Whole-file writes of the page (about 130 lines) cost about 130 s each. The 9B is output-bound here, not stuck. The
memory sample hit 1% free during `oc-q9b` (the memory guard is off tonight, as agreed), which may have slowed it.

**Candidates, not done tonight** (each with its evidence):
- Hermes `read_file` on a directory could return a listing, as a deterministic repair. Cost tonight: no extra turn.
- A missing required argument with one safe default (`glob` with only `path` → `pattern: "**/*"`). Cost: 2 calls,
  about 3 s, in `oc-q9b`.
- An import from a module that does not exist (TS2307), where every imported name is exported by exactly one
  project module, could be re-pointed to that module (BAML's ambiguity rule). Qwen3's `@better-auth/nextjs` would
  not have been fully fixed by it, because its usage was also wrong.

**Memory-engine items:** "capacity is the sum of `seats` over CONFIRMED bookings" (M14). "This project's session
helper is in `lib/route-auth.ts` / `lib/auth.ts`; there is no `@better-auth/nextjs`" (M16). Both are knowledge, not
something a deterministic rule can supply.

### Harness of 05:41 (05:41-06:22): oc-q9b 4/10, oc-qwen3-14b 3/10

| Setup | Hidden tests | What happened | Counted? |
|---|---|---|---|
| oc-q9b | 4/10, 23 steps, timeout | **None of the 05:41 rules fired.** Its refusals were a duplicate `model User` (correct), pending notes (the relation went in by 250 s), the async client component (correct) and an identical edit. The run went another way from its first step (it called a `checklist` tool again): it never read an existing route, and imported `prisma` from `@/lib/prisma`, which this project does not have. It heard of that only at the 1050 s soft gate (T11). 6 tests fail on "Cannot find package". **9/10 → 4/10 is sampling variance (V2), not the fix**, but this run is the one under the final harness. | no: re-run (T11 note fires at 268 s) |
| oc-qwen3-14b | 3/10, 14 steps, timeout | **The new rules worked.** `@/auth` was re-pointed to `@/lib/auth` (the existing fixer), the page overwrite was refused until read, and the pending notes got `Booking` and both relation sides in (733-766 s). Then it replaced `basePrice` with `capacity` (889 s) and `durationMins` with `basePrice` (1094 s). Every schema validated, but the hidden test's setup creates flights with `durationMins`, so 6 tests fail in setup (G10). `auth` is called as a function (`(0, auth) is not a function`, M16). | no: re-run (G10 note fires at 889 s) |

**What this says about re-runs.** `oc-q9b` went 8/10 → 9/10 → 4/10 across three harness versions, and only one of
those changes touched its path. A single run per task for a 9B is mostly noise (V2). Rounds 2-3 exist for that. In
the morning comparison, per-task differences between harnesses smaller than this spread are not evidence.

### Harness of 06:35 (06:36-07:17): oc-q9b 9/10, oc-qwen3-14b 0/10

| Setup | Hidden tests | What happened | Counted? |
|---|---|---|---|
| oc-q9b | 9/10, typecheck clean, timeout | Schema in by 380 s through 5 pending notes. Route written at 493 s with a correct capacity sum. Then the new removed-field note **fired falsely** on `Airline.bookings` (a field it had added itself), naming 4 files that only have `/bookings` URLs. It spent 665-949 s grepping and reading them, and never wrote the "Confirm booking" button (the one failure). | no: re-run after the 07:21 fix |
| oc-qwen3-14b | 0/10, timeout | First schema write refused (not read; correct). `@/auth` re-pointed. At 590 s it **again replaced `basePrice` with `capacity`**; the removed-field note fired correctly, naming 5 files that use `basePrice`. It tried to put it back (3 misses, 2 duplicate-field refusals), then at 1160 s chose to delete `basePrice` from the code that uses it instead (both refused for syntax errors). It **never added the `Booking` model**. Also `auth` called as a function (M16). | **yes**: a model failure under a correct note (M17) |

### Harness of 07:21 (07:22-07:42): oc-q9b 10/10

| Setup | Hidden tests | What happened | Counted? |
|---|---|---|---|
| oc-q9b | **10/10, solved**, typecheck clean, timeout | It read an existing route, `lib/route-auth.ts` and the seed before writing. Schema done by 495 s through pending notes and one correct refusal (a duplicate `enum BookingStatus`). Route at 599 s, page with "Confirm booking" at 741 s, `db push`, typecheck. The soft gate at 1050 s found 2 errors in the route; fixed at 1148 s. No false notes. | **yes** |

### t06 counted results

| Setup | Hidden tests | Harness | Main cause of failures |
|---|---|---|---|
| oc-q9b | **10/10** | 07:21 | none |
| h-q9b | 8/10 | 04:13 (replayed: no later rule changes it) | relation not included, typecheck error ignored (M15) |
| oc-qwen3-14b | 0/10 | 06:35 (its note is the same under 07:21) | replaced fields instead of adding, never added `Booking`, misread the warning (M16, M17) |

**t06 harness changes, in order:** empty-turn resume (P5), half-added relations written (G8), removed models never
pending (G9), fuzzy per-line floor and kept context (T9), partial-read overwrite (P6), dependency changes refused
(T10), unresolved-import note and Hermes import-path step (T11), removed-field note (G10, made precise at 07:21).
Seven re-runs. `oc-q9b` scored 0, 8, 9, 4, 9 and 10 on its way here: the variance of one 9B run is as large as most
harness effects (V2).

## t07-flight-detail-api (easy, 15 min): GET /api/flights/[id] with Next 16 async params

| Setup | Hidden tests | What happened | Counted? |
|---|---|---|---|
| oc-q9b | **3/3, solved**, 208 s, 7 steps | Read, wrote the route with awaited `params` and the four includes, finish gate clean, judge 0.755. | yes |
| h-q9b | **3/3, solved**, 237 s, 7 steps | Same. One guessed path (`pages/api`, an App Router project: T2), in the first parallel batch, so no extra turn. Judge 0.564. | yes |
| oc-qwen3-14b | 0/3, timeout (900 s) | The route itself is correct. It guessed 4 paths for a shared Prisma client (`../../../../lib/prisma`, `prisma/generated/client`, ...); **the new unresolved-import note fired for each (T11, correct)**. It then exported `prisma` from `lib/auth.ts` (out of scope) and imported it from there. That is what fails: loading `lib/auth.ts` crashes on a **missing fixture dependency** (E5). Then about 6 minutes of misses and repeated edits on `lib/auth.ts`. | counted as **0/3 pending re-score** once the fixture is fixed (needs your decision, E5) |

**Harness review:** no harness cause. The T11 note did its job (4 true positives). Qwen3's path guessing is M16
(project knowledge: a memory-engine item). E5 is an environment defect: it affects scoring only, not any run's path.

## t08-proxy-migration (medium, 15 min): middleware.ts → the Next 16 proxy convention

| Setup | Hidden tests | What happened | Counted? |
|---|---|---|---|
| oc-q9b | 8/10 (**no file changed**), timeout | 23 steps of exploration: read `middleware.ts` and `next.config.ts` in the first 7 s, then searched the project, the README and `node_modules` for what "proxy" means. It never edited. | yes (read as 0/2, V7) |
| h-q9b | 8/10 (**no file changed**), timeout | Same pattern: folder listings and searches. 5 searches failed because it gave glob patterns (`*.ts`) to the regex search. It never edited. | yes (0/2) |
| oc-qwen3-14b | 8/10 (**no file changed**), timeout | Found and read `middleware.ts` by 125 s and planned the right thing ("create proxy.ts with the existing code, delete middleware.ts"). Then **two requests of 10 and 2.5 minutes**, both cut by the soft and hard deadlines before any tool call surfaced (M7). | yes (0/2) |

**Why every setup scored 8/10 for nothing:** 8 of the 10 hidden tests check behaviour the existing middleware already
has (V7). Only the 2 migration tests mean anything here, and every setup failed both.

**Harness review:** no harness cause. The 9Bs lack Next 16 knowledge (M18, **a memory-engine item**). Qwen3's long
requests are M7. Its output cap (8,192 tokens, about 10.5 minutes) is what lets one request take most of the budget.
Its largest completed step tonight was 3,726 visible tokens, but hidden thinking is not counted, and M7 already
decided that thinking is part of the setup. So **a lower cap or thinking budget is your decision**, not a mid-night
fix. Repair candidate (5 errors, about 80 s, no effect on the outcome): Hermes `search_files` with a pattern that is not
a valid regex but is a glob → search file names.
