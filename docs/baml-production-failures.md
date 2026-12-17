# What BAML defends against: the small things that break LLM output in production

**Source:** BoundaryML/baml at commit `dd7bc97`, cloned to `~/claude-test/baml`. The study covered:

- the parser: `engine/baml-lib/jsonish`, with its **401 regression tests** in 14 files;
- the coercer and scoring code;
- the LLM-client runtime: `engine/baml-runtime/src/internal/llm_client`, `engine/baml-lib/llm-client`;
- prompt rendering: `engine/baml-lib/jinja-runtime/src/output_format`.

Each row below names a failure, shows what it looks like, says how BAML handles it (and where), and gives our
harness's status:

- ✅ handled (and where)
- 🟡 partly handled
- ❌ not handled
- n/a: not relevant to a local coding agent

"Our data" figures come from tonight's runs (about 1,200 tool calls).

**Bottom line**

- **Tool-call format** is where BAML is strongest, and it is no longer our bottleneck: 0 malformed calls from the 9B
  and Qwen3 14B, and 0 truncated replies. We already carry BAML's core there (`eval/tools/sap.py`).
- **Request handling** has a few BAML defences we lack that matter in production: retries on transient server errors,
  timeouts suited to slow local prefill, and refusing *truncated* values instead of applying them. One of these
  turned out to affect us (A1 below).

---

## 1. Finding the answer inside the reply

BAML tries five strategies in order and keeps **every** result as a candidate (`jsonish/parser/entry.rs`):

1. strict JSON,
2. markdown code fences,
3. grepping out every balanced JSON object,
4. the fixing parser,
5. the raw text as a string.

Coercion picks the best candidate later.

| What breaks | Example | How BAML handles it | Ours |
|---|---|---|---|
| Prose before or after the JSON | `The output is: {"hi": ["a"]}` · `{"hi": [...]} is the output.` | Greps balanced objects; the original text is kept as one more candidate (`multi_json_parser.rs`; tests `test_string_from_obj_and_string*`) | ✅ `sap._spans` |
| Markdown code fences, with or without a language tag, with text around them | ```` ```json {...} ``` ```` | `markdown_parser.rs`; each block parsed (`test_json_md_example_*`) | ✅ fenced blocks |
| Several JSON objects in one reply | `{"key":"v1"} {"key":"v2"}` | Candidates: each object alone, all of them as a list, and the original string (`entry.rs`; `test_multiple_top_level_*`) | ✅ every span becomes a call |
| A thinking or scratchpad block before the answer | `<thinking>…</thinking> {...}` | Skipped as prose; the JSON is grepped (`test_sidd`) | ✅ (Ollama also strips Qwen's thinking) |
| Pathologically deep nesting | thousands of `[[[[` | Recursion depth capped at 100 (`entry.rs`) | ❌ `sap` recurses without a cap. A pathological reply could crash the repair proxy (Python's recursion limit). Cheap to add. |
| Model-specific call formats | Qwen's `<function=read><parameter=path>…` | (not BAML) | ✅ `sap` adds `<tool_call>` tags and Qwen XML |

## 2. Repairing broken JSON (the fixing parser)

`fixing_parser/json_parse_state.rs` is a state machine. Its key idea: **whether a quote ends a string is decided by
what comes next.** A quote ends a value only if the next structural character fits the context: `,` or `}` for an
object value, `:` for a key, `,` or `]` in an array.

| What breaks | Example | How BAML handles it | Ours |
|---|---|---|---|
| Unquoted keys | `{key: "v"}` | Context-aware unquoted-string reader (`test_unquoted_keys`) | ✅ `_Fixer.bare` |
| Unquoted values with spaces | `{key: value with space}` | Reads to the next delimiter (`test_json_with_unquoted_values_with_spaces`) | ✅ |
| Single quotes, backticks, triple quotes | `'x'`, `` `x` ``, `"""def f(): …"""` | All are string delimiters; triple-quoted code is de-indented (`test_code.rs`: 24 cases) | ✅ (🟡 no de-indent) |
| **Unescaped quotes inside a string** | `{"rec": "the "best" pick", "n": 1}` | Closes only when the next character fits the structure (`should_close_string`; `test_string_in_object_with_unescaped_quotes*`) | ✅ simplified version of the same rule |
| **Raw newlines inside a string** | code pasted into a JSON string | Accepted as content (`unescaped_newline_*`) | ✅ |
| Trailing commas | `[1, 2, 3,]`, `{"k": "v",}` | Ignored (`test_trailing_comma_*`) | ✅ |
| `", "` typed after a key by mistake | `{"a", "b": 1}` | Detected as a mistaken comma and dropped (fixing-parser comments) | 🟡 commas are skipped like whitespace |
| Comments inside JSON | `/* note */`, `// note` | Skipped (`test_unquoted_keys`) | ✅ |
| **Cut-off output** (unterminated string, array or object) | `{"key": [1, 2, 3` | Auto-closed, **and the value is marked `Incomplete`** so callers can refuse it (`test_invalid_array`, `test_incomplete_string*`, `test_unterminated_map`) | 🟡 We auto-close but **do not mark incomplete**. A truncated `newString` would be applied as if complete. Our data: 0 truncations tonight, but long `write` calls make this a real production risk. |
| Python literals | `True`, `None` | Case variants accepted (`coerce_bool`) | ✅ also `undefined` |
| Markdown inside an unquoted value | `"f": **First fragment, Another**` | Read as text (`test_json_with_markdown_without_quotes`) | 🟡 |
| Braces inside string values | `"t": "use {x} here"` | String state machine (`test_class_with_braces_in_string_value`) | ✅ |
| JSON terminators inside a triple-backtick block | ```` "code": ```{"a":1}``` ```` | Fence-aware (`triple_backticks_contains_json_terminators`) | 🟡 a backtick string ends at the first matching run |
| Spaces inside keys | `{" answer ": …}` | Kept, and matched after trimming (`test_whitespace_in_keys_preserved`) | ✅ keys are canonicalised before matching |
| JSON encoded as a string inside JSON | `{"foo": "[\"bar\"]"}` | Re-parsed when the schema wants a list (`str_with_nested_json`, flag `JsonToString`) | ✅ for tool `arguments` given as a string |

## 3. Fitting values to the expected type (coercion), with a flag per repair

Every conversion adds a **flag** (`deserializer/deserialize_flags.rs`). Each flag has a weight in `score.rs`, and the
candidate with the lowest total wins. Most fixes cost 1-3. "Filled a missing field with a default" costs **100**, and
"used a default although a value was there" costs **110**, so those win only when nothing else fits.

| What breaks | Example | How BAML handles it (flag) | Ours |
|---|---|---|---|
| A number written as text, with commas, currency, or a trailing comma | `"1,234.50"`, `"$1,000"`, `"42,"` | Regex extraction, commas and currency stripped (`coerce_primitive.rs`: `StringToFloat`) | 🟡 plain numeric strings only |
| A fraction | `"1/2"` | Evaluated (`float_from_maybe_fraction`) | ❌ (n/a for tool arguments) |
| A number with units or words | `"1 cup unsalted butter"` | Accepted as a number, but penalised so a `string` alternative wins in a union | n/a |
| A float where an int is expected | `3.0` → `3` | `FloatToInt` | 🟡 |
| A boolean in any case, or inside a sentence | `"TRUE"`, `"False. The statement…"` | Case variants; string-match on the sentence (`test_bool_*`, `test_ambiguous_bool`) | 🟡 case variants only. Our judge reads booleans from **logprobs**, which avoids this entirely. |
| null-like strings | `"null"`, `"None"` | `StringToNull` | ✅ |
| A single value where a list is expected | `{"hi": "a"}` for `string[]` | Wrapped (`SingleToArray`; `test_wrapped_objects`) | ✅ (and a list of lines → one string) |
| A list where a single value is expected | `["a","b"]` for `string` | First match (`FirstMatch`) | 🟡 |
| An object where a string or number is expected | `{"value": 3}` for `int` | `ObjectToPrimitive`, `ObjectToString` | 🟡 |
| A bare value for a one-field class | `"Paris"` for `{city: string}` | Key implied (`ImpliedKey`) | ❌ (n/a: our tools have several fields) |
| Extra keys | `{"path": "a", "foo": 1}` | Dropped and penalised (`ExtraKey`) | ✅ |
| Missing optional field | | Default, cost 1 | ✅ |
| **Missing required field** | | Default, **cost 100**: only wins when nothing else fits | ✅ we refuse outright, which is stricter |
| A bad item inside a list | one malformed element of 10 | Dropped; cost 1 + the number of dropped items (`ArrayItemParseError`) | ❌ (n/a) |
| A union of types | `int \| string` given `"12 apples"` | Try every variant, stop at a perfect score, otherwise pick the lowest. A string wins over a number pulled from prose (`test_ignore_int_if_string_in_union`). | ✅ "fewest flags across tools" picks the tool |
| A recursive type, or one in a cycle | JSON trees | A visited set stops infinite recursion (`coerce_class.rs`) | n/a |

## 4. Matching names: enums, literals, keys, aliases (`coercer/match_string.rs`)

Stages, from strict to loose:

1. exact,
2. **with accents removed**,
3. **without punctuation**,
4. **case-insensitive**, as a last resort,
5. finally substrings, counted, with **ambiguity rejected** when two names match equally.

| What breaks | Example | How BAML handles it | Ours |
|---|---|---|---|
| Case mismatch | `"ONE"` vs `One` | Case-insensitive stage (`case_insensitive`) | ✅ for tool names and keys |
| Punctuation and quotes | `"One."`, `'One'` | Stripped (`no_punctuation*`, `with_quotes`) | ✅ |
| The value inside a sentence | `"The answer is One because…"` | Substring match, rejected if ambiguous (`from_string_with_extra_text_*`, `test_ambiguous_substring_enum`) | ❌ deliberately: guessing a tool name from prose is risky |
| Aliases, and descriptions as targets | the model writes the description instead of the name | Aliases and descriptions are matched too (`aliases_*`, `descriptions*`) | ✅ aliases (`filePath`→`path` and others) |
| Accents | `"senor"` for alias `"señor"` | Accent-insensitive stage (`test_unaccented_*`: 92 international cases) | n/a |
| A key in the wrong case | `"Name"` for `name` | (`test_class_with_capitalization`) | ✅ |
| Strict aliases | once an alias exists, the original name no longer matches | (`test_original_*_fail_when_aliases_exist`) | n/a |

## 5. Scoring, ambiguity and constraints

| Mechanism | BAML | Ours |
|---|---|---|
| Weighted repair flags | `score.rs`: e.g. `SubstringMatch` 2, `StrippedNonAlphaNumeric` 3, `DefaultFromNoValue` 100 | 🟡 every flag weighs 1; a reply needing more than 12 repairs is rejected. Weights aren't worth adding at 2 format failures in 1,200 calls. |
| Choosing between candidates | `array_helper::pick_best`: real values before defaults, then lowest score, then first | ✅ the same idea in `extract_calls` |
| **Do not guess between equally good, different readings** | Ambiguous string matches fail | ✅ in edits: fuzzy oldString only when unique; bracket repair refused when the fix fits both start and end |
| `@assert` (hard) vs `@check` (soft) | A failing assert discards the candidate and can decide a union. A failing check is only reported. (`test_constraints.rs`) | ✅ same split: the syntax and Prisma gates refuse; the judge and lint reports only advise |

## 6. Streaming partial results

| What breaks | How BAML handles it | Ours |
|---|---|---|
| Acting on a half-written value (`"12"` of `"123"`, half a list item) | Every value carries a completion state; `@stream.done` emits only finished objects; `@stream.not_null` holds back until a field exists (`test_streaming.rs`, `semantic_streaming.rs`) | n/a: the harnesses act on finished tool calls. The repair proxy buffers the whole reply before parsing. **Principle to keep:** never apply a value that was auto-closed (see section 2). |

## 7. Calling the model reliably (client runtime)

| What breaks | How BAML handles it | Ours |
|---|---|---|
| Transient server errors | `RetryPolicy`: `max_retries`, constant or exponential backoff (`delay_ms`, `multiplier`, `max_delay_ms`) (`retry_policy.rs`) | 🟡 OpenCode and Hermes retry on their own. **Our judge does not: a judge call that fails counts as "accept"** (`judge.py` is called inside a try/except). Worth a retry. |
| Retrying the wrong errors | Only 429, 500 and 503 count as retryable (`llm_client/mod.rs` `ErrorCode`) | n/a |
| One model down | Fallback chain to another client; round-robin (`strategy/fallback.rs`, `round_robin.rs`) | ❌ (not wanted in a model comparison) |
| Hangs at different stages | **Five separate timeouts:** connect, request, **time-to-first-token**, **idle between chunks**, total. Composite clients get total only. (`llm-client/clients/helpers.rs`) | 🟡 the runner's hard limit and soft deadline. Ollama's own ~60 s prefill drop (I6) is exactly what a configurable TTFT timeout guards against. |
| **A truncated or filtered reply parsed as if complete** | `finish_reason_allow_list` / `deny_list`; a reply that stopped for the wrong reason raises `FinishReasonError` | ❌ No check of `finish_reason` anywhere. 0 cases tonight; worth adding wherever we parse replies (proxy, judge). |
| Errors you can't debug | Typed errors that carry the raw reply: `ValidationError`, `FinishReasonError`, `ClientHttpError` (status), `TimeoutError`, `AbortError` (`baml-runtime/src/errors.rs`) | 🟡 `guardrail.jsonl`, `events.jsonl`, `triage.py`; the proxy logs every repair |
| Different providers, different response shapes | `llm-response-parser` normalises OpenAI, Anthropic, Google, Azure and Vertex responses | n/a: Ollama only |
| Message fields a provider rejects | `allowed_role_metadata` strips them per provider | n/a |

## 8. Preventing errors in the prompt (`jinja-runtime/src/output_format`)

| Technique | BAML | Ours |
|---|---|---|
| Render the expected shape compactly | `ctx.output_format`: a TypeScript-like schema with a prefix ("Answer in JSON using this schema:"), enum values with descriptions, nested classes hoisted to named types (recursive ones always), a configurable `or` separator | n/a: OpenCode and Hermes send tool schemas natively. **The lesson applies to our harness messages:** say exactly what form is wanted (see W1 and W2 in the catalog). |

## 9. Testing practice

- Many of BAML's 401 parser tests are named after real failures, such as `test_ekinsdrow`, `test_sidd`,
  `test_integ_test_failure` and `test_localization`.
- **Every production failure becomes a regression test.** We do the same:
  - the guardrail core and plugin tests,
  - the e2e pre-flight,
  - replaying every changed rule over all recorded runs,
  - `docs/issue-catalog.md`.

---

## What to adopt next, in priority order (with tonight's data)

1. ✅ **Done 01:10.** **Retry transient judge failures** (BAML's retry policy). `judge._chat` now retries 5xx and
   connection errors twice, after 2 s and 6 s; tested with a server that fails twice and then answers. Today a judge call that hits a 5xx or a timeout silently
   *accepts* the run. Fix: 2 retries with backoff, and log the failure. Small and safe.
2. **Refuse truncated tool values** (BAML's `Incomplete` and `finish_reason`). If a tool call had to be auto-closed,
   or the reply stopped for `length`, do not apply its `newString`/`content`; tell the model its call was cut off.
   Wherever we parse replies.
3. ✅ **Done 01:10.** **Depth and size guard in `sap.py`**: beyond depth 100 the rest of the reply is kept as text;
   a 5,000-level reply parses without a crash. Originally planned: (BAML's depth 100), so a pathological reply cannot crash the repair proxy.
4. ✅ **Done 02:38.** **An automatic "add missing import" fix** in the finish gate: the TypeScript language-service
   codefix for TS2304/TS2552, applied only when the service offers exactly one import (BAML's ambiguity rule), and
   only if a re-parse shows that nothing but import lines changed (`eval/plugins/importfix_cli.ts`, called from
   `gates.fix_imports`, so both harnesses get it). Triggered by t05: `prisma` used in `lib/route-auth.ts` without an
   import, and the 9B ran out of time fixing it. Test: `eval/tools/test_importfix.py`.
5. *Not worth it now:* weighted flags, substring matching of tool names (risky), fallback models (they would distort
   the comparison), and streaming semantics (not used).
