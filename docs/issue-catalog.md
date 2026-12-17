# Issue catalog: what goes wrong when you run coding agents on local models, and why

Each issue appears once, however many runs it hit. Each entry has the same parts:
- **Symptom:** what you would see.
- **Cause:** the mechanism behind it.
- **Found by:** how it was found.
- **Fix:** what changed.
- **Catch it next time:** the test or check that would have flagged it sooner.
- **Seen in:** the runs it hit.

The per-run evidence is in `docs/night-v4-observations.md`, and the design in `docs/harness-v2.md`.

Entries are grouped by layer. Each ID starts with its layer letter:

| Letter | Layer |
|---|---|
| S | Session and resume |
| P | Parity between harnesses |
| T | Tool calls and paths |
| W | Wording the model sees (prompts and harness messages) |
| G | Gates and judge |
| E | Environment and fixture |
| I | Inference and the machine |
| M | Model behaviour |
| V | Verifying the harness itself |
| O | Operations |

## How much of BAML is in the harness (checked against the BAML source, `claude-test/baml`)

| BAML (engine/baml-lib/jsonish) | In this harness | Where |
|---|---|---|
| Lenient parse into several candidates (strict JSON, markdown blocks, multi-object, fixing parser) | yes | `sap.py` stage 1 (plus `<tool_call>` tags and Qwen's XML call format) |
| Fixing parser (unquoted keys, single quotes, trailing commas, comments, unclosed brackets and strings) | yes | `sap.py` `_Fixer` |
| Coercion to the schema type, with a flag per fix (ImpliedKey, SingleToArray, StringToBool/Float, ExtraKey…) | yes | `sap.py` `coerce_value` / `coerce_args` |
| String matching order: exact, then case/punctuation-insensitive, then alias/substring | yes, for tool names and keys | `sap.py` `match_name` |
| Fewest-flags candidate wins | yes (all flags weigh 1) | `sap.py` `extract_calls` |
| Per-flag weights (`score.rs`) | no | not worth it: only 2 of about 1,200 tool calls failed on format |
| Do not pick between equally good, different readings | yes for edits | `fuzzyOldString` (unique matches only), `repairBrackets` (start vs end) |
| Streaming partial values | no | not needed |

**Scope:** SAP runs only for the Coder 14B's text tool calls, through the repair proxy. The other models' native
tool calls are already well-formed (2 format errors in about 1,200 calls). The failures that matter now are in *code
edits*. BAML has no code module, so the harness applies its *principle* there instead: the file's text and grammar are
the "schema"; repair what is unambiguous, flag it, and refuse what is not. That covers fuzzy oldString alignment,
`extendToParse`, `carryBoundary` and `repairBrackets`.

## Seven lessons so far

1. **A resume can silently lose the conversation.** Check that a resumed turn still holds the task. Don't infer it
   from "the command succeeded" (S1).
2. **A test double hides context bugs.** A scripted fake model succeeds without reading anything, so end-to-end tests
   must check what the model was *sent*, not only what it did (V1).
3. **Error messages are prompts.** A suggestion inside a refusal ("or set replaceAll") is followed literally by weak
   models (W1).
4. **Parity has to be checked feature by feature.** Two harnesses with "the same" guardrails still differed:
   - in the prompt (P1),
   - in the soft deadline (P2),
   - in a hook that never fired (P3).
5. **Calibration doesn't transfer between models.** One model's confidence scale says nothing about another's (G1).
6. **On a small machine, memory is the first bottleneck, not speed.** Background apps decide whether a 10 GB model
   fits (I1).
7. **A local model's architecture changes the cost model.** Hybrid-attention models can't reuse a partly matching
   prompt cache (I3).

---

## S: Session and resume

### S1. OpenCode resume opened a new, empty session
- **Symptom:**
  - After a nudge, the model said "The task is unclear… please provide detailed requirements."
  - After a finish-gate send-back, the model "fixed" a type error into nonsense (`role !== 'airportManager'`).
  - Judge send-backs had no effect.
- **Cause:** runs start with `opencode run --archived` (keeps scripted sessions out of lists). Resumes used
  `--continue`, which picks the *last listed* session, and archived sessions are not listed. So OpenCode created a new
  session holding only the resume message.
- **Found by:** the resumed turn's token count (about 2,300) was smaller than the original prompt (2,589). The run's
  `opencode.db` had two sessions, the second titled "Typecheck".
- **Fix:** resume with `--session <id>`, the id read from the run's own event stream.
- **Catch it next time:** the e2e pre-flight now checks that every resumed turn has the task as its first user message
  and carries the history.
- **Seen in:**
  - night_v4 t01-t03 (all OpenCode send-backs)
  - night 1 `oc-q14b-nudge` (4/12 runs)
  - dev batch `v2-qwen3-14b` (1/3)
  - smoke s4

### S2. Hermes resume
- **Symptom:** none. This entry records a check.
- **Cause:** Hermes `--continue` resumes the most recent session in `$HERMES_HOME`. That folder is fresh per run, so it
  is the run's own session.
- **Found by:** a direct test. Two `hermes chat` calls, the second with `--continue`, returned the same `session_id`.
- **Fix:** none needed.
- **Catch it next time:** the e2e scenario `h-nudge` makes the runner's nudge resume Hermes and checks that the task
  is still there.
- **Seen in:** —

## P: Parity between harnesses

### P1. Project knowledge in one harness's prompt only
- **Symptom:** OpenCode's agent prompt had "Project notes" that Hermes never saw:
  - async `params`
  - async `headers()`
  - the `middleware.ts` → `proxy.ts` rename
  - `'use client'`

  These are close to the answers of t07 and t08. The Coder 14B also took the `proxy.ts` note as an instruction on an
  unrelated task.
- **Cause:** knowledge that belongs to the memory engine was put into one harness's system prompt.
- **Found by:** tracing where `proxy.ts` came from in a t01 run that never mentions it.
- **Fix:** notes removed. Only harness facts stay (for example, "the harness regenerates the Prisma client").
- **Catch it next time:** diff what each harness sends before the first model call (system prompt plus first message).
- **Seen in:** all OpenCode runs before 21:45; `oc-q14b` t01.

### P2. Soft deadline existed for OpenCode only
- **Symptom:** Hermes runs hit the hard limit mid-edit with no last chance. OpenCode got stopped 150 s early, checked,
  and resumed with a time warning.
- **Cause:** it was implemented with OpenCode's resume. Nobody checked whether Hermes could resume (it can).
- **Found by:** a Hermes t01 timeout at 11/12, compared with what OpenCode would have received.
- **Fix:** one `resume()` for both harnesses, and `--gate-reserve 150` on both launchers.
- **Catch it next time:** a parity table of every runner feature × harness, checked by a test.
- **Seen in:** `h-q9b` t01.

### P3. A Hermes feature lived in a hook that never fires
- **Symptom:** the "you changed no files" nudge never reached Hermes.
- **Cause:** the nudge sat in Hermes's `pre_verify` hook, which runs only after a turn that edited files. A turn with
  no edits never reaches it.
- **Found by:** reading Hermes's hook contract while adding the soft deadline.
- **Fix:** the runner owns the nudge for both harnesses (it resumes the session). The plugin's copy is off.
- **Catch it next time:** the e2e scenario `h-nudge`.
- **Seen in:** all Hermes runs before 21:41 (silently).

### P4. Hermes has a built-in continue, OpenCode does not
- **Symptom:** OpenCode agents stopped on "Next, I will read X." Hermes agents in the same spot were told
  "[System: Continue now. Execute the required tool calls…]" and carried on.
- **Cause:** a native Hermes feature.
- **Found by:** the e2e trace.
- **Fix:** the runner applies the same rule to OpenCode (W3).
- **Catch it next time:** compare the harnesses' built-in behaviours as well as the features added.
- **Seen in:** `oc-q14b` t01.

### P5. Hermes retries an empty reply itself; OpenCode ends the turn
- **Symptom:** t06 `oc-q9b` ended at 46 s with 0 tool calls and 19 minutes unused. Both of its turns had only a
  reasoning block ("Let me first read the relevant files…"), no text and no tool call.
- **Cause:** two layers.
  - **Ollama dropped the tool call.** Its Qwen3.5 parser failed ("XML syntax error on line 12: element `<function>`
    closed by `</parameter>`"), logged a warning and returned an empty reply with `finish_reason: stop`. The raw text
    is not returned, so no proxy can repair it.
  - **Only Hermes recovers.** Hermes's agent loop retries an empty completion up to 3 times
    (`agent.empty_response_guard`); OpenCode just ends the turn. The runner's one no-change nudge was used on the
    first empty turn, the second empty turn ended the run.
- **Found by:** t06 triage. `opencode.db` held reasoning parts only; Ollama's log had a parse failure at the same
  second. 4 such failures tonight, all OpenCode + 9B first turns (t03, t04: recovered by the nudge; t06: not).
- **Fix:** the runner resumes an OpenCode turn that has no text and no tool call (`--empty-retries 3`, Hermes's
  budget) with the `empty_turn` message, after the no-change nudge (so recovered runs are unchanged). e2e scenario
  `oc-empty`: nudge, then empty-turn resume, then a normal edit.
- **Catch it next time:** compare the harnesses' built-in recovery paths (empty reply, cut-off reply, parse failure)
  before comparing their scores. A gap there is scored as a model failure.
- **Seen in:** `oc-q9b` t06 (and recovered in t03, t04).

### P6. A write over a file read only in part: Hermes refuses, OpenCode allowed it
- **Symptom:** t06 `oc-qwen3-14b` read 20 of the schema's 151 lines (`limit: 20`), then wrote a 34-line file with only
  `model Booking` over it. Every other model and enum was gone (see G9 for why the schema gate let it through).
- **Cause:** OpenCode's read-before-write rule (ours) counted any read, partial or not. Hermes's own `write_file` is
  stricter: it refuses unless the task has seen the file's full current content, in one page or by paging to the last
  line (`file_tools_write_guards._stale_overwrite_blocker`). The two harnesses were not protecting the same thing.
- **Found by:** t06 review of the final harness. `diff.patch` showed the schema at 34 lines, and the read before the
  write had `limit: 20` and "[Output truncated. Continue reading with offset: 21]".
- **Fix:** the OpenCode plugin records which numbered lines each read showed (`mergeLines`, `coversAll` in
  `guardrail-core.ts`). A `write` over an existing file that was read only in part is refused, naming the lines read
  and the offset to continue from. A full read (or the model's own complete write) clears it. Replayed over every
  counted OpenCode run: only this one write is affected.
- **Catch it next time:** for every guard, check what the other harness does natively. The weaker of the two
  decides what both are measured on.
- **Seen in:** `oc-qwen3-14b` t06.

## T: Tool calls and paths

### T1. Paths written from the filesystem root
- **Symptom:**
  - OpenCode: `read /middleware.ts` was refused with "Permission denied: external_directory" (5 times in one run).
  - Hermes: `read_file /app/api/...` returned "File not found".
- **Cause:** the model treats the repo root as `/`. The path resolver turned `/middleware.ts` into `../../…`, outside
  the repo, and gave up.
- **Found by:** triage of the tool errors in t01 (OpenCode) and t03 (Hermes).
- **Fix:** `rootRelative()`. When the absolute path does not exist but the same path does exist inside the repo, use
  the repo path. Added to both plugins, with tests.
- **Catch it next time:** a guardrail unit test per path form: relative, `./`, absolute-in-repo, `/`-rooted,
  basename-only.
- **Seen in:** `oc-q9b` t01, `h-q9b` t03.
- **Extended (t05):** `write_file /lib/prisma.ts` failed with "Read-only file system: /lib". The rule needed the file
  to exist already, so a *new* file at a root path was never repaired. Now, for a path that exists nowhere, the repo
  path is used when the top folder (`lib`) exists in the repo and **not** at the filesystem root, so `/tmp/x` or
  `/usr/x` are never redirected. OpenCode's `write` tool had also been left out of the repair list. Lesson: test a
  path rule for *create* as well as *read* and *edit*.

### T3. A fuzzy match that silently drops a boundary token
- **Symptom:** a correct-looking edit was refused for a syntax error ("'try' expected"), then repeated identically until
  time ran out.
- **Cause:**
  - The model wrote oldString `  catch {` where the file has `  } catch {`.
  - The "similar" fuzzy match found the right lines, but the model's newString also started `  catch {`, so applying
    it removed the `}` that closes the `try`.
  - The refusal showed the broken result, but a weak model doesn't spot one missing brace.
- **Found by:** triage of the guardrail log: a `fuzzy similar 0.949`, followed by `syntax` and then 4 × `repeat`.
- **Fix:** `carryBoundary()`. Closers at the edges of the matched lines (`}`, `)`, `]` before the first line; `)`,
  `;`, `,`, `}` after the last) are copied into newString when its first or last line is the same line the model
  meant.
- **Catch it next time:** core tests for prefix, suffix and no-op cases, plus the exact t02 edit through `checkEdit`,
  which must now parse.
- **Seen in:** `oc-qwen3-14b` t02.

### T4. An invented oldString, varied a little each time
- **Symptom:** 14 failed edits in a row on one file. Each oldString was slightly different, so the repeat breaker (exact
  repeats only) never fired, and each attempt got the bare "Could not find oldString".
- **Cause:** the model "replaces" code it imagines rather than the file's text. Its view of the file drifted from what
  it had read.
- **Found by:** triage of the tool timeline.
- **Fix:** `miss-again`. From the 2nd miss in a row on a file it has read, the edit is refused and the model is shown
  the lines most like its oldString (the same excerpt the autoread guard shows). A read or a successful edit resets
  the count.
- **Catch it next time:** a plugin test (1st miss is the tool's error, the 2nd is escalated, a re-read resets).
- **Lesson:** loop breakers that need *identical* calls miss near-identical loops. Count by target (file), not only by
  call.
- **Seen in:** `oc-q14b` t02.

### T5. Missing or extra brackets in the model's new code
- **Symptom:** an edit was refused with "Change refused… would leave a syntax error … '}' expected", and the model
  went round again (or looped).
- **Cause:** weak models drop or add a single closer, especially at the end of a block.
- **Found by:** user feedback ("a missing bracket can be corrected deterministically, like BAML"), and the t02 loops.
- **Fix:** `repairBrackets()`:
  - It compares the bracket tokens of newString with the replaced text, using the TypeScript scanner so strings and
    comments don't count.
  - It tries the smallest fixes: a missing closer at the end, a missing closer before a trailing `;`, a dropped leading
    closer, or an extra trailing closer.
  - It keeps a fix only if the file then has no new syntax errors.
  - It refuses when more than one bracket is off, when a fix would fit both at the start and at the end (ambiguity),
    or in template literals.
- **Both harnesses:** for Hermes, the same code runs through `repair_cli.ts`.
- **Catch it next time:** 9 core cases, plugin cases for edit and write, and a Hermes direct test.
- **Lesson:** "it parses" is not "it is right". `export function f( {` plus `})` parses as a bodiless signature. Limit
  repairs to the unambiguous case, and let the parser veto everything.
- **Seen in:** user review; t02 runs.

### T6. Imports added with an empty oldString
- **Symptom:** "oldString must not be empty. Use write to create or overwrite a file." The model then never added the
  import, and the type error ("Cannot find name 'Flight'") stayed.
- **Cause:** exact-replace edit tools have no "insert" mode, and models reach for `oldString: ""` to add lines at the
  top.
- **Found by:** triage of `oc-q14b` t03.
- **Fix:** `importInsertion()`. When newString consists only of import declarations (checked by the TypeScript
  parser), anchor it after the file's last import, or after a leading directive such as `'use client'`, and skip
  imports already present. Both harnesses.
- **Not done yet:** an automatic "add missing import" quick-fix in the finish gate (the TypeScript language service's
  codefix for TS2304 when exactly one module exports the name). That would add the import even when the model doesn't
  try.
- **Seen in:** `oc-q14b` t03.

### T7. The TypeScript parser accepts code the runtime's parser rejects
- **Symptom:** h-q9b t05 wrote `declare globalThis.prisma;`. The syntax gate let it through, and vitest could not load
  the file ("Unexpected globalThis", esbuild).
- **Cause:** the gate uses the TypeScript parser, which recovers and reads the line as an expression statement (no parse
  error; tsc reports only "Cannot find name 'declare'"). esbuild (vitest) and SWC (Next) are strict parsers.
- **Found by:** t05 triage, checked directly: TypeScript 5.9.3 returns no parse errors; esbuild fails.
- **Fix:** **candidate, not adopted mid-night.** After the TypeScript parse passes, also run `esbuild.transformSync`
  on the new content (a few ms), and refuse when the old content passed and the new one fails. The finish gate's
  typecheck already reports the line, just later and less clearly.
- **Catch it next time:** check syntax with the parser that will actually run the code, not only the one the gate
  happens to have.
- **Seen in:** `h-q9b` t05.

### T8. A name used without its import
- **Symptom:** h-q9b t05 rewrote `lib/route-auth.ts` and dropped the `prisma` import. The typecheck reported
  "Cannot find name 'prisma'" (TS2304) at the soft deadline, and the 9B was killed before it could fix it.
- **Cause:** the model rewrites whole files from memory. An editor would offer "Add import from '@/lib/prisma'", but
  the agent has no quick-fixes.
- **Found by:** t05 re-run triage.
- **Fix:** the finish and soft-deadline gates ask TypeScript's language service for its codefixes and apply the import
  only when there is exactly one candidate. Then a re-parse must show that nothing but import lines changed.
  `eval/plugins/importfix_cli.ts`, run from `gates.fix_imports` (both harnesses). 6 cases in `test_importfix.py`:
  - project export;
  - package export (`FlightStatus` from `@prisma/client`);
  - a `'use client'` file;
  - an ambiguous name (refused);
  - an undefined local (left alone);
  - a later error in the same file (line shift).
- **Catch it next time:** whatever an IDE fixes with one unambiguous click, the harness should fix too.
- **Seen in:** `h-q9b` t05 (re-run 1).

### T9. A fuzzy match accepts an invented context line, and would rewrite it
- **Symptom:** t06 `oc-q9b` sent an edit whose oldString ended `}` + blank + `model Flight {`. In the file, `model
  Session {` follows `User`; `Flight` comes much later. The "similar" match (0.934 over the whole window) was
  accepted, and applying it would have renamed `Session` to `Flight`. The schema gate refused it only because the
  result had two `Flight` models. In a `.ts` file the same rename would have been written silently.
- **Cause:** the similar-window match scored the window as a whole, so one wholly different line in an eight-line
  window still passed 0.9. And it wrote the model's version of every line in the window, including context lines the
  model did not mean to change.
- **Found by:** t06 triage: `fuzzy similar 0.934`, then `prisma refused` with "cannot be defined because a model with
  that name already exists". Hermes's own matcher (`tools/fuzzy_match.py`) requires every line to be at least 0.80
  alike; its source notes that looser thresholds "matched unrelated blocks".
- **Fix:** two rules in `fuzzyOldString`.
  - **Per-line floor:** every line of the window must be at least 0.8 alike, Hermes's floor. Closers at the window's
    edges are ignored, so T3's `catch {` / `} catch {` case still matches.
  - **Context kept from the file** (`keepContext`): lines that the edit keeps unchanged (paired by longest common
    subsequence of oldString and newString) are written as the file has them. A near-miss copy (`a - b` for the
    file's `a + b`) can no longer change a line the model did not mean to touch.
  - **Replayed:** only 3 similar matches happened in all counted runs. The other two are one-line edits whose only
    line is the changed one, so neither rule changes them.
- **Catch it next time:** a fuzzy matcher needs a per-line floor as well as a whole-window score, and must write
  only what the model meant to change.
- **Seen in:** `oc-q9b` t06.

### T10. A shell call that changes the project's dependencies
- **Symptom:** t06 `oc-qwen3-14b` imported `auth` from `@better-auth/nextjs`, a package that does not exist. It ran
  `npm install @better-auth/nextjs` (failed), then `npm install better-auth` four times, which upgraded the auth
  library in `package.json` from `^1.4.7` to `^1.7.29`. Out of scope, and invisible in the task's own files.
- **Cause:** nothing stopped package installs. The sandbox kept the damage inside the run's own copy (Seatbelt
  denies writes outside it, and the template still has better-auth 1.5.6), but in a real repo this is a silent
  dependency upgrade. An install of a name a model made up is also how "slopsquatting" attacks work.
- **Found by:** t06 triage: `out_of_scope=['package-lock.json', 'package.json']`.
- **Fix:** shell rule `dependency-change` in `policy.json`, shared by both plugins: `npm|pnpm|yarn|bun` with
  `install|i|add` *and a package name*, or `update|upgrade|uninstall|remove`, is refused. The message says to use what
  is installed (and the project's own wrappers in `lib/`), or to say in the answer that a package is needed. Plain
  `npm install` / `npm ci` (install from the lockfile) still runs. 11 conformance cases. No other counted run ran an
  install.
- **Catch it next time:** check `out_of_scope` files in every triage. A changed lockfile is never part of a task.
- **Seen in:** `oc-qwen3-14b` t06.

### T11. An import of a module that does not exist is seen only at the soft deadline
- **Symptom:** t06 `oc-q9b` (05:41 harness) wrote the route at 268 s importing `prisma` from `@/lib/prisma`. This
  project has no such module: every file does `new PrismaClient()`, and creating `lib/prisma.ts` is t05's task. The
  model first heard of it from the soft-deadline typecheck at 1050 s, and was looking for the file (`glob lib/**`) when
  time ran out. 6 of its 10 tests fail on "Cannot find package '@/lib/prisma'". Its first-attempt run had read an
  existing route and copied that pattern; this one guessed the common Next.js convention.
- **Cause:** neither harness reports type errors after a write. OpenCode's write result is "Created file
  successfully", and Hermes's results carried no diagnostics in any counted run. The existing import-path fixer
  (`fixImports`, OpenCode only) re-points a wrong path when exactly one project file matches; with no match it stays
  silent.
- **Found by:** t06 triage of the 05:41 re-run. A replay over every counted run found unresolved project imports in
  three runs. Two of them (Qwen3 t05 `../lib/prisma`, Qwen3 t06 `@/auth`) had already been fixed by `fixImports`.
  OpenCode's event log shows the model's original arguments (V6), which made them look unfixed at first.
- **Fix:** after the path fixer, both plugins check every new import with TypeScript's own module resolution
  (`unresolvedImports` in `guardrail-core.ts`). An import that still does not resolve gets the `import_unresolved`
  note on the tool result. A note, not a refusal, because a model may create the module next (t05 does exactly that).
  Hermes also gets the path fixer now (`repair_cli.ts` op `import-paths`), with its note moved to `policy.json`
  (`import_fixed`) word for word, so OpenCode's text is unchanged. Replayed: in the counted runs it fires only in that
  t06 run; no Hermes run imports a missing file or package.
- **Catch it next time:** when a gate's finding (here a typecheck error) can be computed cheaply at write time, give it
  at write time. The soft deadline is too late for a 9B that takes 100 s per step.
- **Seen in:** `oc-q9b` t06.

### T2. Guessed paths and folder names
- **Symptom:**
  - `grep` in a folder called `repo`.
  - Reads of invented files (`app/api/admin/page.ts`).
- **Cause:** the model guesses instead of listing. "The repository is the current directory" was read as a folder
  named "repo". **M**.
- **Found by:** triage.
- **Fix:** none needed. Harmless, and the existing path repair and "File not found" recover.
- **Catch it next time:** count these in the report; act only if they become frequent.
- **Seen in:** `oc-q9b` t01, `h-q9b` t01.

## W: Wording the model sees (prompts and harness messages)

### W1. A refusal message that suggests a dangerous shortcut
- **Symptom:** after "oldString matches 3 places … or set replaceAll to true", the Coder 14B set `replaceAll` and
  changed all three `NextResponse.next()` calls, breaking the normal path.
- **Cause:** weak models follow every option a message offers.
- **Found by:** the smoke run (s4b).
- **Fix:** the message now asks for neighbouring lines and one edit per place.
- **Catch it next time:** review every harness-written message as if it were a prompt.
- **Seen in:** `s4b-oc-q14b` t02.

### W2. A procedure step read as a tool name
- **Symptom:** the model called a tool named `checklist` (unknown tool, one step lost).
- **Cause:** the prompt said "1. CHECKLIST: first write a short numbered checklist…".
- **Found by:** triage.
- **Fix:** "…as plain text in your reply (there is no checklist tool)".
- **Catch it next time:** scan each run's tool calls for unknown tool names.
- **Seen in:** `oc-q9b` t03.

### W3. Turns that end on an announced next step
- **Symptom:** the final message is "Next, I will read `app/dashboard/user/page.tsx`." The run ends with 11 minutes
  left.
- **Cause:** the model ends its turn after planning instead of calling the tool. Common in weak models: night 1 counted
  4-5 "plan only" endings per setup.
- **Found by:** triage of `oc-q14b` t01.
- **Fix:** a deterministic continue. If the last line matches `continue_pattern` in `policy.json`, the runner resumes
  with "You stopped right after saying what you would do next ("…"), but you did not do it." The pattern skips
  negations and "let me know". At most 2 times, and only with more than 120 s left.
- **Catch it next time:** a unit test on the pattern (10 cases), and the e2e scenario.
- **Second miss:** a final message whose last line is a bullet under its own step heading ("Let's move on to the next
  step… ### Step 5: Edit `app/dashboard/page.tsx` - Ensure …"). The check now looks at the last 3 lines and also
  accepts step headings that start with an imperative verb ("Step 5: Edit"). "Step 1: Edited" does not match. A replay
  over all runs showed exactly one run changes.
- **Lesson:** when you change a deterministic rule, replay it over every recorded run to see exactly which outcomes
  it changes, and re-run only those.
- **Seen in:** `oc-q14b` t01 (first attempt and re-run).

## G: Gates and judge

### G1. A judge threshold calibrated on one model, used on another
- **Symptom:** Qwen3 14B scored a fully correct t02 fix at P(done) = 0.00 and sent it back. The run took 677 s instead
  of 171 s.
- **Cause:** the 0.2 threshold came from the 9B's scores. Every model has its own confidence scale.
- **Found by:** the smoke run.
- **Fix:** a threshold per model in `policy.json` (`set_judge_threshold.py`). The rule is the lowest score any fully
  passing run got, and a minimum AUC of 0.65 is required. The results:

  | Model | Threshold | AUC |
  |---|---|---|
  | 9B | 0.20 | 0.73 |
  | Coder 14B | 0.08 | 0.71 |
  | Qwen3 14B | gate off (a passing run scored 0.00) | — |
- **Catch it next time:** no judge gate without that model's own calibration.
- **Seen in:** `s4-oc-qwen3-14b` t02.

### G2. The judge accepts half-done work
- **Symptom:** the judge accepted at 0.34 and 0.62, but hidden tests failed (a wrong branch; a missed DB-state check).
- **Cause:** the judge sees only the task text and the diff. A plausible diff that skips a requirement looks done.
  This is the calibrated trade-off: catching it would also send back correct work.
- **Found by:** comparing judge scores with hidden-test results.
- **Fix:** none (by design).
- **Catch it next time:** measure the judge's precision and recall per model in the report.
- **Seen in:** `oc-q14b` t02, `h-q9b` t03.

### G3. The "unvisited files" note can point the wrong way
- **Symptom:** after a send-back, the agent read 8 listed files and changed nothing (8 minutes lost), or tried auth
  edits in unrelated route files.
- **Cause:** the list is every file that mentions the task's key terms. On t05 those are exactly the files to change;
  on t02 they are noise.
- **Found by:** the smoke runs.
- **Fix:** **open**. Left unchanged tonight to measure its effect across tasks.
- **Catch it next time:** the report will compare send-backs with and without the note.
- **Seen in:** `s4-oc-qwen3-14b` t02, `s4b-oc-q14b` t02.

### G5. An "undo" reported as a success makes the model repeat itself
- **Symptom:** the same invalid schema edit was sent 7 times in a row. The model then "fixed" the schema by deleting
  the enum value the task is about (`ADMIN`), and scored 0/12.
- **Cause:** the Prisma check ran *after* the edit. It restored the file and appended "[harness] This change was
  undone…", but the tool result still began "Edited prisma/schema.prisma (1 replacement)" with status "completed".
  So:
  - the weak model read it as a success,
  - the repeat breaker, which only counts failed calls, never fired.
- **Found by:** triage of the 0/12 run. The `guardrail.jsonl` held 7 × `prisma valid:false`, and the event log held 7
  identical edits.
- **Fix:** validate the *would-be* schema in the before-hook, from a temp copy, and **refuse before writing**, like
  the syntax gate. A refusal is a failure, so the identical retry is blocked. Hermes's plugin got the same gate. Its
  after-hook can only observe, so it had never undone anything.
- **Catch it next time:**
  - A guard that changes or undoes a tool's effect must say so in the tool's *status*, not in a footnote, and must
    feed the repeat breaker.
  - The plugin test now checks refusal, repeat refusal, and the duplicate-enum case.
- **Seen in:** `oc-q14b` t01 (2nd attempt).

### G4. A blind fix leaves an unused variable and a logic bug
- **Symptom:** the agent defined `isAdmin`, never used it, and its check compared against a role name that doesn't
  exist. The typecheck passed.
- **Cause:** `role` is a plain `string`, so TypeScript can't flag the wrong literal. The leftover unused name was the
  only signal. (Made worse here by S1: the "fix" was written without the task.)
- **Found by:** triage of t01, reading the final diff.
- **Fix:** the finish gate also reports `no-unused-vars` in touched files. The fixture has zero lint warnings, so any
  such warning is the agent's.
- **Catch it next time:** e2e: the planted error now produces 2 findings (type error plus unused variable).
- **Seen in:** `oc-qwen3-14b` t01.

### G6. The judge never asked about sentences without an imperative
- **Symptom:** on t04 every setup failed the same requirement, "A basePrice of 0 is valid.", but the judge's
  per-requirement list did not contain it.
- **Cause:** the requirement splitter kept only sentences with a cue word (*must*, *respond*, *fix*, ...). Statements
  of a rule ("A basePrice of 0 is valid.") and descriptions of the bug ("It also wrongly rejects a basePrice of 0.",
  the opening sentence of t01-t05) have none. On t04, 3 of 5 sentences were dropped.
- **Found by:** t04 triage. Printing `judge.requirements()` for every task showed drops in 10 of 12.
- **Fix:** every sentence of the task is a requirement (a task prompt is a short spec). The send-back message now
  says a named sentence that describes a bug means the bug may still be there. Otherwise "POST accepts flights whose
  arrival is before the departure" would read like an order. The decision still uses the overall score, so the
  calibration is unchanged.
- **Catch it next time:** a filter that throws away part of the spec must be checked against every task, not one.
- **Seen in:** t04 (all setups); latent in t01-t06, t08, t10.

### G7. The judge believes the model's own comments
- **Symptom:** h-q9b t04 kept the guard that rejects a price of 0. The 9B judge scored "A basePrice of 0 is valid."
  at 0.94.
- **Cause:** the diff adds `// Validate basePrice is a non-negative number (0 is valid)`. A small judge reads the
  claim in the comment as evidence. With added comment lines stripped, the score drops to 0.62.
- **Found by:** re-judging the t04 diffs offline.
- **Fix:** **not adopted.** Stripping comments also lowered a correct diff (0.92 to 0.71), and it shifts the overall
  scores the threshold was calibrated on. Re-calibrate on comment-stripped diffs after the night, then decide.
- **Catch it next time:** a reviewer, human or model, should judge code, not what the code says about itself.
- **Seen in:** `h-q9b` t04.

### G8. A per-edit schema gate deadlocks a relation that needs two edits
- **Symptom:** t06 `oc-qwen3-14b` could not add the `Booking` relation. Adding `bookings Booking[]` to `User` was
  refused ("Type Booking is neither a built-in type…"). Adding `Booking` first would be refused too ("missing an
  opposite relation field"). The run ended at 1/10 with no `Booking` model. Hermes 9B's two whole-file writes (about
  100 s each) were refused for one missing opposite field.
- **Cause:** the 22:58 fix (G5) validates every schema edit on its own, before writing. Prisma needs both sides of a
  relation, so every intermediate state of an edit-by-edit relation is invalid. The gate was built for errors that
  more edits cannot fix (t01's duplicate enum value), and applied to every error.
- **Found by:** t06 triage. Tonight's refusals were classified by error: duplicates (refuse) and dangling
  references (should be written).
- **Fix:** both plugins write a schema whose **only** errors are dangling references (`policy.json` →
  `prisma_pending`: an undefined type, a missing opposite relation field). The tool result says so (`prisma_pending`;
  Hermes through `transform_tool_result`). Anything else is refused as before. The finish gate now also runs
  `prisma validate` on a changed schema (`gates.gate_prisma`), so a half-added relation cannot end the run unnoticed.
  The conformance test checks that both classifiers agree on real `prisma validate` outputs.
- **Catch it next time:** a "refuse invalid states" gate must ask whether the valid end state is reachable through
  states it allows.
- **Seen in:** `oc-qwen3-14b` t06, `h-q9b` t06.

### G9. The half-added-relation rule let a destructive overwrite through
- **Symptom:** t06 `oc-qwen3-14b` (final harness) wrote a 34-line schema with only `model Booking` over the
  151-line schema. It was **written**, as "pending".
- **Cause:** G8's rule judged only the error text. A schema that has lost `User` and `Flight` gives exactly the
  errors of a half-added relation ("Type User is neither a built-in type, nor refers to another model"), because the
  dangling references are the models it deleted. Before G8 this write would have been refused. The fix opened a hole.
- **Found by:** t06 final-harness triage: `prisma pending` logged for a `write`, and `diff.patch` −151/+34.
- **Fix:** `prisma_removed(before, after)` (Python and TypeScript, checked by conformance): the model, enum, type
  and view blocks the change removes. An invalid schema that removed any block is refused with `prisma_removed`
  ("it would remove model User, … Keep every existing model and enum"). A valid schema may still remove a model. Checked by
  replay: no counted pending edit removed a block.
- **Catch it next time:** when a refusal is relaxed for one shape of change, test the relaxed rule against a
  destructive change that produces the same error text.
- **Seen in:** `oc-qwen3-14b` t06.

### G10. A valid schema change that removes fields existing code still uses
- **Symptom:** t06 `oc-qwen3-14b` (05:41 harness) got its `Booking` model in through the pending notes. Then, meaning
  to *add* `capacity Int` to `Flight`, it replaced the `basePrice` line (889 s). Trying to put `basePrice` back, it
  replaced `durationMins` (1094 s). Each schema validated, so every gate passed. The hidden test's own setup creates a
  flight with `durationMins` and no `capacity`, so 6 tests fail before testing anything, and
  `app/api/admin/flights/route.ts`, which the model never touched, stops typechecking.
- **Cause:** the schema gate checks that the schema is valid, not what the change removes. Replacing the line you
  anchored on, instead of adding after it, is a common small-model edit error. In a schema it is a breaking change.
- **Found by:** t06 triage: `PrismaClientValidationError` in `evalkit.ts` (the test's setup), and a type error in an
  untouched file.
- **Fix:** both plugins compare the models' fields before and after each schema write (`prismaFieldsRemoved` /
  `prisma_fields_removed`, conformance-checked). When a removed field's name is still used in project code, the tool
  result gets the `prisma_field_removed` note, naming the fields and up to 5 files. A note, not a refusal: a rename
  takes two edits. Replayed: only those two edits in all counted runs removed a field.
- **First version was too broad (06:35-07:21).** t06 `oc-q9b` added `bookings` to `Airline` itself, removed it
  again, and was told `Airline.bookings` was "still used" by 4 files. Those files only had `/bookings` URLs. The model
  spent about 5 minutes (665-949 s) grepping and reading them, and timed out before writing the booking page (9/10).
  Two flaws: the check compared against the previous write, not the committed schema, and it matched the bare word.
  Now only fields of the committed schema (`git show HEAD:`) count (`committed_fields_removed`), and a use must be
  property-shaped: `.field`, `field:`, or shorthand `{ field, }`. Qwen3's `basePrice` note lists the same 5 files under
  the new rule, so its run stands.
- **Catch it next time:** a validity gate says nothing about compatibility. For schemas and public APIs, also check
  what a change removes, against the code that uses it. And test a new note for false positives against the run that
  first fires it: a wrong note costs a weak model more than no note.
- **Seen in:** `oc-qwen3-14b` t06 (true positive), `oc-q9b` t06 (the false positive, before 07:21).

## E: Environment and fixture

### E1. An advertised command that always fails
- **Symptom:** `npm test` exited 1 with "No test files found". Agents spent a step (about 80 s on the 9B) on it, or
  thought something was broken.
- **Cause:** the preamble recommends `npm test`, but the repo has no tests; the hidden tests are added only for scoring.
- **Found by:** triage of t01 and t03.
- **Fix:** fixture script `vitest run --passWithNoTests` (fixture commit 69ef99d). Scoring runs vitest directly and is
  unaffected.
- **Catch it next time:** a pre-flight that runs every command the preamble names and expects exit 0.
- **Seen in:** `h-q9b` t01, t03.

### E2. Hermes's TypeScript language server never started
- **Symptom:** "lsp[typescript] spawn/initialize failed … TimeoutError". Hermes edits got no diagnostics, while
  OpenCode's did.
- **Cause:** Hermes installs the server with npm into `$HERMES_HOME/lsp` on the first edit. That folder is fresh per
  run, so every run starts a new npm install, and the edit check gave up after about 2 s.
- **Found by:** Hermes's own `logs/agent.log` in the smoke run.
- **Fix:** one shared install (`~/agent-eval/lsp`, typescript-language-server 6.1.0 + TypeScript 6.0.3) on PATH for
  Hermes runs.
- **Catch it next time:** e2e checks that Hermes reports the planted type error through its language server.
- **Seen in:** all Hermes runs before 19:17 on 2026-12-01.

### E3. Hermes's harmless warnings
- **Symptom:**
  - Title generation failed with 501 "structured output is unavailable".
  - "SSH password authentication is ENABLED".
  - "Nous Portal not configured".
- **Cause:**
  - The MLX runner has no structured outputs.
  - Hermes runs a security audit of the machine.
  - Hermes's optional cloud helpers are not logged in.
- **Found by:** triage.
- **Fix:** none needed. `triage.py` filters these out.
- **Catch it next time:** keep the benign-warning list in `triage.py` short and explicit.
- **Seen in:** all Hermes runs.

### E4. A test command that passes with zero tests becomes a false "tests pass"
- **Symptom:** h-q9b t04's final answer: "Tests pass (`npm test`)". vitest had printed "No test files found, exiting
  with code 0". Hidden tests: 9/10.
- **Cause:** the E1 fix (`--passWithNoTests`) turned a confusing failure into a meaningless success. The model reports
  an exit code, not what was tested.
- **Found by:** t04 triage, reading the tool output behind the claim.
- **Fix:** **open (user decision).** Candidate: a deterministic claim check. If the final answer says tests pass and
  no test file ran in the session, send it back once. Not added mid-night: it is a new send-back, with unknown cost
  for a 9B.
- **Catch it next time:** when a fix makes a command succeed, check what the success now *means* to the model.
- **Seen in:** `h-q9b` t04.

### E5. The fixture cannot load its own auth module outside a mock
- **Symptom:** t07 `oc-qwen3-14b` scored 0/3 with a correct route (awaits the async `params`, includes all four
  relations, 404 with an error). All 3 tests crashed while loading: "Cannot find package '@opentelemetry/api'
  imported from node_modules/@better-auth/core/dist/instrumentation/tracer.mjs".
- **Cause:** `@better-auth/core` 1.5.6 declares `@opentelemetry/api` as a required peer dependency and imports it at
  the top of a file. The fixture's lockfile never installed it. Anything that loads `lib/auth.ts` for real crashes,
  including the app's own auth. The hidden tests of t01 and t03-t06 mock `lib/auth`, so nobody noticed. t07's test
  (a public route) does not, and Qwen3 had imported `prisma` from `lib/auth.ts` (an out-of-scope export it added).
- **Found by:** t07 triage. `score_patch.py` on the saved diff reproduces 0/3. Only this counted run's hidden
  results mention the package.
- **Fix:** **pending the user's decision.** Installing `@opentelemetry/api@^1.9.0` in the fixture and committing it
  (O3) was blocked by the session's permission check. Once it is installed, `score_patch.py` re-scores affected runs
  from their saved diffs. No re-run is needed, because no agent's path depends on it: agents never ran the hidden tests,
  and `skipLibCheck` keeps it out of typecheck.
- **Catch it next time:** before a night, load every fixture module once outside mocks (`node -e "import(...)"`
  for each file in `lib/`), and check `npm ls` for missing required peers.
- **Seen in:** `oc-qwen3-14b` t07.

## I: Inference and the machine

### I1. Memory exhaustion hangs the laptop
- **Symptom:** the user's Mac hung. Free memory fell to 1-3% and swap filled (16.5 GB).
- **Cause:** a 10-12 GB model, plus the agent's TypeScript tools (language server, tsc, eslint), plus daytime apps
  (browser, several editors with their own TS servers, chat apps) is more than 18 GB. On night 1, with the apps idle,
  the same setups bottomed out at 6-13% free.
- **Found by:** per-run memory sampling (`memory` in `result.json`).
- **Fix:**
  - Close apps before long runs.
  - A memory guard (`--mem-guard`: kills the run and unloads the model when memory stays low), off by default at the
    user's choice.
- **Catch it next time:** the smoke stage reports the minimum free memory per setup.
- **Seen in:** smoke s4.

### I2. Hermes needs 64K context; a 14B at 64K doesn't fit
- **Symptom:** `ollama ps` showed "12 GB, 9%/91% CPU/GPU". The run starved and timed out.
- **Cause:**
  - Hermes enforces `MINIMUM_CONTEXT_LENGTH = 64_000`, at startup and again while it runs.
  - The 14B at Q4 with a 64K KV cache is about 12 GB, over the Mac's GPU working-set limit (12 GiB on 18 GB).
- **Found by:** `ollama ps` while calibrating.
- **Fix:** Hermes + Qwen3 14B dropped from the comparison. A Q3 quantisation could fit later.
- **Catch it next time:** check `ollama ps` shows "100% GPU" for every model before a batch.
- **Seen in:** smoke s4, prep.

### I3. A hybrid-attention model reprocesses the whole prompt every step
- **Symptom:** 8 of 9 steps had `cache_read = 0`. Late steps took about 80 s each on the 9B.
- **Cause:** Qwen3.5 mixes attention with linear-attention layers. Their running state can't be rewound to a shared
  prefix, so the cache helps only when a new prompt extends the previous one exactly. Re-rendered history, such as
  stripped thinking or normalised tool calls, breaks that.
- **Found by:** per-step token accounting in `events.jsonl`. Night 1 experiment C had shown the GGUF build is no better.
- **Fix:** none (a model property).
- **Catch it next time:** watch `cache_read` per step when choosing models.
- **Seen in:** all 9B runs.

### I5. The Mac sleeps in the middle of a batch
- **Symptom:**
  - The Ollama log had a 5.5-minute gap with no requests.
  - Model calls were logged after the run's time limit.
  - The run's `wall_seconds` (900.6) did not match the clock time it took (about 21 minutes).
- **Cause:**
  - The system sleep setting was 1 minute of idle. At 22:28 the Mac idle-slept. After a brief dark wake it slept
    again with "Dark Wake Thermal Emergency" (a hot machine with the lid likely closed), and woke on user activity at
    22:33:46.
  - Python's `time.monotonic()` on macOS stops during sleep. So the time limit (correctly) counted only awake time,
    while the clock time went on.
- **Found by:** `pmset -g log` after the timeline would not add up.
- **Fix:**
  - `caffeinate -ims -w <batch pid>` for the whole batch.
  - Keep the lid open, on power.
  - The runner now records `slept_seconds`.
- **Catch it next time:** start every long batch under `caffeinate`, and check `slept_seconds` in the report.
- **Seen in:** night_v4 t01 re-run, `oc-qwen3-14b`.

### I6. Ollama drops a long prefill at about 60 s (MLX runner)
- **Symptom:** 3 model calls failed with HTTP 500 after about 60 s, all from OpenCode + 9B runs, each while Ollama
  was still processing a 17-19K-token prompt (its log: "Prompt processing progress processed=14336 total=18833").
- **Cause:** not the harness. Two controlled fake-model tests (headers delayed 75 s; headers then 75 s of silence)
  showed OpenCode waits. Ollama's own log shows its internal call to the MLX runner ending at 60-70 s, so the limit is
  inside Ollama. Why Hermes never hit it is unconfirmed; possibly a different request mode.
- **Found by:** matching the 500s in the Ollama request log to runs, then the two tests.
- **Fix:** none in the harness. Mitigations:
  - smaller prompts (the 9B reprocesses its whole prompt every step, I3),
  - BAML-style retry on 500/503 (OpenCode already retries, and the retry reuses the partly processed prompt).
- **Catch it next time:** the bottleneck report counts 5xx responses per run.
- **Lesson:** "it timed out at 60 s" needs a controlled test before you blame the client. The obvious suspect,
  OpenCode's 60 s `headersTimeout`, was wrong.
- **Seen in:** `oc-q9b` t01 re-run, t03.

### I4. Interleaving models costs a reload every run
- **Symptom:** a different model was loaded on every run.
- **Cause:** only one model fits in memory, and the setups alternated models.
- **Found by:** reading the batch order.
- **Fix:** same-model runs back to back.
- **Catch it next time:** count model loads in `smoke_report.py`.
- **Seen in:** night_v4 plan.

## M: Model behaviour (explained, not corrected)

| ID | Behaviour | Example | Why the harness doesn't fix it |
|---|---|---|---|
| M1 | Inverts the task in its own checklist | Coder 14B t01: "Ensure ADMIN users get 403…" | Correcting it means telling it the answer |
| M2 | Edits the wrong branch | Coder 14B t02: fail-closed logic in `if (!user)`, not in the role-lookup `catch` | Same |
| M3 | Misses a requirement that needs stored state | 9B t03: an `arrivalTime`-only PATCH must use the departure stored in the DB | Same |
| M4 | Ends a turn with an empty reply | Qwen3 14B t02, first turn (53 tokens, no text) | The nudge and continue rules recover it when they can |
| M5 | Claims success when tests fail | Coder 14B t02: "The typecheck passed successfully" at 4/10 | Measured as "false done" in the report |
| M8 | Makes destructive, out-of-scope edits to "fix" its own error | Coder 14B t01: deleted `ADMIN` from `enum UserRole` after 7 refused attempts to add a duplicate | The harness refuses invalid edits; a valid but wrong edit is the model's |
| M7 | A thinking model spends most of its budget before acting | Qwen3 14B t01: first request 9 min 40 s for 721 visible tokens, about 7,000 hidden thinking tokens, 64% of the 15-minute budget | Thinking is part of this setup. A thinking budget or `/no_think` is a different setup, not a fix. Again in t08: two requests of 10 and 2.5 minutes, both cut by the deadlines before any tool call surfaced (Ollama holds a tool call back until it closes). A lower output cap or a thinking budget is a user decision |
| M6 | Slow generation on large edits | 9B t03: 2.7 min for one edit that then did not match | Model and machine limit |
| M9 | Adds a correct new check but keeps an earlier guard that pre-empts it | h-q9b and Qwen3 14B t04: new `basePrice < 0` check, old `\|\| !data.basePrice` left above it, so 0 is still rejected | Pointing at the line is telling it the answer. A "falsy zero" lint is a candidate after the night (it was designed after seeing this fail). The lesson belongs to the memory engine |
| M10 | Fixes one bug by deleting a guard that covered other cases | oc-q9b t04: removed the whole missing-fields check to stop it rejecting 0, so a missing field reaches Prisma (500) | Same |
| M11 | Writes half of a known pattern | Qwen3 14B t05: the singleton *reads* `globalThis.prisma` but never stores the client, so each hot reload makes a new client | A rule for this one pattern would be teaching to the test; the canonical snippet is a memory-engine item |
| M12 | Spends steps exploring what it has already read | 9B Hermes t05: after reading all 14 files, two searches and two `ls` calls (4 steps of about 95 s) before writing anything | Step cost is the machine (I3); the exploration is the model's choice |
| M13 | Uses a default export where the task names the export | 9B Hermes t05: "one shared client named `prisma`" became `export default prisma`, imported as default everywhere | Consistent code typechecks; only a reviewer (judge) or a test sees it |
| M14 | Counts rows where the requirement counts units | oc-q9b t06: capacity check used `prisma.booking.count(...)`, not the sum of `seats`, so multi-seat bookings overfill the flight (201 where 409 is expected) | Telling it is telling the answer. "Capacity is a sum of seats" is domain knowledge, a memory-engine item |
| M15 | Leaves a typecheck error that names the fix | h-q9b t06: `flight.airplane.capacity` without `include: { airplane: true }`. Typecheck said so at 825 s (TS2551). The model then edited the page and the cancelled-flight check, and timed out with the error still there | The error was in the tool result. A "Did you mean" codefix (`airplaneId`) would be wrong, so no deterministic fix |
| M16 | Writes before reading, invents an import path, repeats identical edits | Qwen3 14B t06: first turn wrote the route without reading anything, importing `auth` from `@better-auth/nextjs` (made up). Then 6 edits with identical oldString and newString (all refused), and `Booking` added only at 1108 s | Refusals explain each one. Where the project's auth helper lives is project knowledge, a memory-engine item |
| M17 | Reads a correct warning the wrong way round | Qwen3 14B t06: told that replacing `basePrice` broke 5 files that use it ("put the removed one back"), it tried to restore it, failed to match, and then set out to delete `basePrice` from those files instead | The note named the cause and the fix. Same model, same mistake (replace instead of add) in both t06 runs: a model trait |
| M18 | Does not know a framework convention newer than its training | t08, all three: "The middleware file convention is deprecated. Please use proxy instead" (Next 16: rename `middleware.ts` to `proxy.ts`, export `proxy`). The 9Bs spent 15 minutes exploring (OpenCode searched `node_modules` and the README for "deprecated"; Hermes listed folders) and never edited | Knowledge, not a rule: **a memory-engine item** ("Next 16: middleware.ts → proxy.ts, `export function proxy`"). Hermes also sent 5 glob patterns (`*.ts`) to its regex search (a repair candidate) |

## V: Verifying the harness itself

### V1. The fake-model e2e test couldn't see context loss
- **Symptom:** the pre-flight passed while S1 broke every OpenCode resume.
- **Cause:** the scripted fake model returns its next step whatever it is sent. A context-free session works just as
  well for it.
- **Found by:** the night_v4 t02 review.
- **Fix:** the fake model logs each request's first user message and message count. e2e asserts on them.
- **Catch it next time:** for every harness feature, test what the model *receives*, not only what the tools do.
- **Seen in:** —

### V2. One run per task is noise for weak models
- **Symptom:** the Coder 14B on t01 scored 6/12, then 0/12, then 12/12 (79 s, no errors) in three samples. The fixes
  in between were not exercised by the third run.
- **Cause:** sampling at the model's default temperature. A weak model's first few choices (the checklist, which file
  to open) send it down very different paths.
- **Found by:** re-running one setup after fixes.
- **Fix:** none for the variance itself. For comparisons:
  - repeat runs (the 9B pair gets extra rounds),
  - report per-task spread, not a single number,
  - re-run only because of a fix, and keep the re-run whatever its result.
- **Catch it next time:** decide the number of repetitions from the observed spread before claiming a winner.
- **Seen in:** `oc-q14b` t01.

### V3. Hermes's event stream is silent for resumed turns
- **Symptom:** the t05 triage timeline ended at 664 s, but the final diff had changes made later. Hermes's session DB
  held 3 more tool calls.
- **Cause:** Hermes's `--format stream-json` writes `init` for a `--continue` turn and then nothing: its tool and text
  callbacks do not reach the stream on that path. When the runner stops Hermes at the soft deadline, the final
  `result` event (with the tokens) is never written either. So every resumed Hermes run had:
  - tool calls and errors undercounted;
  - tokens = {};
  - the pre-resume text taken as its final answer (and its "claims success" flag);
  - a continue rule that could not fire after a resume (an OpenCode-only feature in practice, a parity bug).

  Separately, Hermes's stream `input` tokens include cache reads and OpenCode's do not, so token totals were not
  comparable.
- **Found by:** t05 triage. A diff that did not match the timeline led to comparing `events.jsonl` with
  `hermes_home/state.db` for every resumed run (t01, t03, t05).
- **Fix:**
  - The runner builds the Hermes event log from `state.db` (`events_db.jsonl`), with tokens in OpenCode's meaning.
  - The continue rule reads the resumed turn's text from the DB.
  - Tool results are parsed up to the end of their JSON (Hermes appends `<diagnostics>`).
  - `reparse_hermes.py` re-parsed the finished runs.
  - The e2e now fails if a resumed Hermes turn's tool calls are missing from the result.
- **Catch it next time:** treat a tool's own persistent record as the source of truth, and a live stream as a
  convenience. Cross-check the two whenever a run was interrupted.
- **Seen in:** `h-q9b` t01, t03, t05 (every Hermes run that hit the soft deadline).

### V4. A hidden test that passes when the thing it tests is missing
- **Symptom:** t05's "re-importing after a module reset reuses the same client" passed for a module with no `prisma`
  export.
- **Cause:** `expect(second).toBe(first)` with both `undefined`. The test never checks that what it compares exists.
- **Found by:** reading why a 6/7 run passed the hot-reload test without the pattern that test is about.
- **Fix:** none mid-night (scoring must not change during the comparison). After the night: assert
  `toBeInstanceOf(PrismaClient)` before comparing, then re-score every t05 run with the same tests.
- **Catch it next time:** a mutation check for hidden tests. Run each test against an empty or stub implementation,
  and anything that passes there is vacuous.
- **Seen in:** `h-q9b` t05 (re-run 2).

### V5. The e2e could not see a Hermes hook that raised
- **Symptom:** none yet. It was found while adding Hermes's import-path step.
- **Cause:** the Hermes plugin's hooks catch their own exceptions and log `hook-error`, so a tool never fails
  because of the guardrail. A broken hook is therefore silent, and the e2e passed whatever was in that log.
- **Fix:** the e2e now fails when a Hermes run's guardrail log contains `hook-error`.
- **Catch it next time:** every "never fail" wrapper needs a test that reads what it swallowed.

### V6. OpenCode's event log records the model's arguments, not the repaired ones
- **Symptom:** a replay of tonight's runs reported `../lib/prisma` (Qwen3 t05) and `@/auth` (Qwen3 t06) as broken
  imports. The guardrail log shows both were fixed before the write.
- **Cause:** the plugin repairs the call's input in `tool.execute.before`. `events.jsonl` (and `opencode.db`) keep
  the input as the model sent it. The triage timeline prints the same unrepaired arguments.
- **Fix:** none in the harness. Analysis rule: before calling something unfixed, read `guardrail.jsonl` next to the
  event (`import-fix`, `path`, `bracket-repair`, `fuzzy`, `extend` all change the input).
- **Catch it next time:** replays have to apply the harness's own repairs, or read its log, before judging a call.

### V7. t08's hidden test gives 8/10 to an unchanged repo
- **Symptom:** all three t08 runs changed **no file** and all scored 8/10.
- **Cause:** 8 of t08's 10 hidden tests check behaviour the existing `middleware.ts` already has ("without changing
  behaviour"). Only 2 test the migration itself (`proxy.ts` exists, `middleware.ts` is gone, a `proxy` export). Like V4,
  the test passes when the work is missing.
- **Found by:** t08 triage: `files=[]` with 8/10 in every setup.
- **Fix:** after the night (as for V4). The behaviour tests should run against `proxy.ts` and fail while it is
  missing. Until then, read t08 as **0/2 for all three setups**, and the comparison report must not count its 8/10.
- **Catch it next time:** score the unchanged fixture against every hidden test before a night; any test that passes
  there tests nothing the agent does.

## O: Operations

| ID | Issue | Cause | Fix / rule |
|---|---|---|---|
| O1 | A cleanup command aborted a batch before it started | zsh stops on a glob that matches nothing (`rm -rf eval/runs/s4-*`) | Use `find … -exec rm` or `setopt nullglob` |
| O2 | Editing a running bash script is unsafe | bash reads scripts as it goes | Write a new script and hand over with STOP files (`night_v4.sh` → `night_v4_step.sh`) |
| O3 | Integrity guard vs a fixture change | the end-of-run guard restores any uncommitted change in the fixture template | Edit and commit in one step |
| O4 | Global `pkill` could kill the user's own OpenCode or Hermes sessions | name-based cleanup (Codex review) | Kill only processes started by the run (parentage plus start time); tested with decoys |
| O6 | Lines appended to the batch log from another shell were overwritten | the batch opened its log with `>` (not append), so it writes at its own offset | Log side jobs (re-runs) to their own file: `eval/runs/logs/reruns.log` |
| O7 | A whole command was rejected because it contained `curl` | a session hook redirects curl/wget | Check services with their own CLI (`ollama list`) |
| O8 | "Tool errors" include harness no-op notices | the finish gate's import fix rewrote paths, then the model sent the same edit and got "already applied" (t05 Qwen3: 8 of 9 errors) | Report them apart from model errors; the comparison subtracts `already_applied` refusals |
| O5 | Agents could read hidden tests or other runs' diffs | no OS sandbox (Codex review) | macOS Seatbelt per run; `file-read-data` denies, because SQLite needs path metadata |
