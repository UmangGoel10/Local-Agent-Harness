// OpenCode V2 plugin: deterministic guardrails for small local models. The harness decides wherever a rule can decide;
// the model is told only what it must act on. Every intervention is logged as JSON lines to $EVAL_GUARDRAIL_LOG.
//
// execute.before
//   repeat     the exact call already failed -> refused with the earlier error (no retry loops)
//   loop       the same read/grep/glob three times in a row with nothing changed in between -> refused
//   reroute    read with a glob pattern -> glob; edit of a missing file with empty oldString -> write
//   path       missing path -> the one tracked file it means (edits: only a file that contains oldString)
//   edit       classified before it runs (guardrail-core checkEdit):
//                fixed (line-number prefixes, indentation, blank lines, near-miss) -> repaired input
//                ambiguous -> refused with the line of every match; identical / already applied -> refused, says why
//                not found in a file never read -> refused, and the file is shown (an automatic read)
//   syntax     edit/write that would leave a TS/JS syntax error -> refused before anything is written (SWE-agent)
//   overwrite  write over an existing file never read this session -> refused (Claude Code's read-before-write rule)
// execute.after
//   prisma     schema.prisma changed -> `prisma validate`; invalid -> file restored and the change refused; valid ->
//              `prisma generate`, so the client types match the schema
//   typecheck  only when GUARDRAIL_TSC_ON_EDIT=1: errors in files the agent touched (the finish gate covers the rest)
// State (files read/written, failed calls) is kept in $EVAL_GUARDRAIL_LOG.state.json so a resumed session keeps it.
import { Plugin } from "@opencode/plugin";
import { execFile, execFileSync } from "node:child_process";
import { appendFileSync, existsSync, mkdtempSync, readFileSync, rmSync, statSync, unlinkSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { createRequire } from "node:module";
import { dirname, isAbsolute, join } from "node:path";
import { fileURLToPath } from "node:url";
import { prismaPending, prismaRemoved, prismaFieldsRemoved, unresolvedImports, importSpecs, mergeLines, lineCount, coversAll,
  checkEdit, excerpt, extendToParse, fixImports, formatTsc, importInsertion, parseTsc, relPath, repairBrackets, resetTracked, resolveEditPath, resolvePath, rootRelative, syntaxErrors,
  trackedFiles,
} from "./guardrail-core.ts";

const root = () => process.env.PWD || process.cwd();

// shared rules and model-facing messages (eval/plugins/policy.json; also used by the Hermes plugin and the runner)
interface ShellRule { id: string; match: string; unless?: string; action: "refuse" | "rewrite"; message?: string; pattern?: string; replacement?: string }
const POLICY: { shell: ShellRule[]; messages: Record<string, string>; prisma_pending?: string[] } =
  JSON.parse(readFileSync(join(dirname(fileURLToPath(import.meta.url)), "policy.json"), "utf8"));
export const msg = (name: string, values: Record<string, string | number> = {}) =>
  POLICY.messages[name].replace(/\{(\w+)\}/g, (m, k) => (k in values ? String(values[k]) : m));
export function shellDecision(command: string): ["refuse", string] | ["rewrite", string] | null {
  for (const rule of POLICY.shell) {
    if (!new RegExp(rule.match).test(command) || (rule.unless && new RegExp(rule.unless).test(command))) continue;
    if (rule.action === "refuse") return ["refuse", rule.message ?? ""];
    if (rule.action === "rewrite") return ["rewrite", command.replace(new RegExp(rule.pattern!), rule.replacement!)];
  }
  return null;
}
const LOG = process.env.EVAL_GUARDRAIL_LOG;
const log = (entry: Record<string, unknown>) => {
  if (LOG) appendFileSync(LOG, JSON.stringify({ t: Date.now(), ...entry }) + "\n");
};

interface State { read: string[]; written: string[]; failed: Record<string, { msg: string; path?: string }>; recent: string[]; misses?: Record<string, number>;
  partial?: Record<string, [number, number][]> }  // files read only in part: the line ranges seen
const STATE = LOG ? LOG + ".state.json" : null;
const state: State = (() => {
  try { return STATE && existsSync(STATE) ? JSON.parse(readFileSync(STATE, "utf8")) : null; } catch { return null; }
})() ?? { read: [], written: [], failed: {}, recent: [] };
const save = () => { if (STATE) writeFileSync(STATE, JSON.stringify(state)); };
const seen = (p: string) => state.read.includes(p) || state.written.includes(p);
const add = (list: string[], p: string) => { if (!list.includes(p)) list.push(p); };

let tsMod: any;
const ts = () => (tsMod ??= (() => { try { return createRequire(join(root(), "package.json"))("typescript"); } catch { return null; } })());
const CODE = /\.(ts|tsx|js|jsx|mts|cts|mjs|cjs)$/;

// validate/generate never connect, so a placeholder URL is enough when no .env provides one
const PRISMA_ENV = { DATABASE_URL: "postgresql://guardrail@localhost:5432/guardrail" };
function run(bin: string, args: string[], timeout = 120_000): Promise<{ code: number; out: string }> {
  return new Promise((resolve) => {
    execFile(bin, args, { cwd: root(), timeout, maxBuffer: 8 << 20, env: { ...PRISMA_ENV, ...process.env, CI: "1" } }, (e: any, stdout, stderr) =>
      resolve({ code: e ? (typeof e.code === "number" ? e.code : 1) : 0, out: `${stdout ?? ""}${stderr ?? ""}` }));
  });
}

const stable = (v: unknown): string =>
  v && typeof v === "object" && !Array.isArray(v)
    ? `{${Object.keys(v as object).sort().map((k) => `${JSON.stringify(k)}:${stable((v as any)[k])}`).join(",")}}`
    : JSON.stringify(v);
const callKey = (tool: string, input: unknown) => `${tool}:${stable(input)}`;

let currentKey = ""; // key of the call being checked in execute.before
let currentPath: string | undefined;
function refuse(kind: string, message: string, extra: Record<string, unknown> = {}): never {
  log({ kind, refused: true, ...extra });
  // a refused call may never reach execute.after, so it is recorded here
  if (currentKey && kind !== "repeat") state.failed[currentKey] = { msg: message.split("\n").slice(0, 6).join("\n").slice(0, 600), path: currentPath };
  if (currentKey) state.recent = [...state.recent, currentKey].slice(-4);
  save();
  throw new Error(message);
}

function absOf(p: string) { return isAbsolute(p) ? p : join(root(), p); }

/** The whole file (numbered) when short, else the part around the line most like the start of `hint`. */
function showFile(text: string, hint: string, maxLines = 220): string {
  const lines = text.split("\n");
  if (lines.length <= maxLines) return lines.map((l, i) => `${i + 1}: ${l}`).join("\n");
  const first = hint.split("\n").find((l) => l.trim())?.trim() ?? "";
  let best = 0, bestScore = -1;
  lines.forEach((l, i) => {
    const t = l.trim();
    const s = t && first ? [...new Set(first.split(/\W+/))].filter((w) => w && t.includes(w)).length : 0;
    if (s > bestScore) { bestScore = s; best = i; }
  });
  const a = Math.max(0, best - 80), b = Math.min(lines.length, a + 160);
  return `(lines ${a + 1}-${b} of ${lines.length})\n` + lines.slice(a, b).map((l, i) => `${a + i + 1}: ${l}`).join("\n");
}

const before = new Map<string, string | null>(); // call id -> file content before a .prisma change
const keys = new Map<string, string>(); // call id -> key of the call as the model made it
const notes = new Map<string, string>(); // call id -> note appended to the tool result

export default Plugin.define({
  id: "eval.guardrail",
  setup: async (ctx: any) => {
    await ctx.tool.hook("execute.before", async (event: any) => {
      const r = root();
      let input = event.input;
      if (!input || typeof input !== "object") return;
      const key = callKey(event.tool, input);
      currentKey = key;
      currentPath = typeof input.path === "string" ? relPath(r, input.path) ?? input.path : undefined;
      keys.set(event.id, key);

      // path: a repo path written from the filesystem root ("/middleware.ts") -> "middleware.ts" (OpenCode would refuse
      // it as an external directory; night_v4 t01: 5 such refusals in one run)
      for (const k of ["path", "filePath"]) {
        if (["read", "edit", "write", "grep", "glob", "list"].includes(event.tool) && typeof input[k] === "string") {
          const fixed = rootRelative(r, input[k]);
          if (fixed) {
            log({ kind: "path", tool: event.tool, from: input[k], to: fixed });
            input[k] = fixed;
            if (k === "path") currentPath = fixed;
          }
        }
      }

      // repeat: the exact call already failed
      const prior = state.failed[key];
      if (prior) {
        refuse("repeat", msg("repeat", { tool: event.tool, prior: prior.msg }), { tool: event.tool });
      }
      // loop: same pure call three times in a row, nothing written in between
      if (["read", "grep", "glob"].includes(event.tool) && state.recent.length >= 2 && state.recent.slice(-2).every((k) => k === key)) {
        refuse("loop", `You have already run this exact ${event.tool} call twice in a row and nothing has changed since. Use the result you already have and take the next step of the task.`, { tool: event.tool });
      }

      // shell: commands that would hang or prompt
      if (event.tool === "shell" && typeof input.command === "string") {
        const d = shellDecision(input.command);
        if (d?.[0] === "refuse") refuse("shell", d[1], { command: input.command.slice(0, 120) });
        if (d?.[0] === "rewrite") {
          log({ kind: "shell-rewrite", from: input.command.slice(0, 120), to: d[1].slice(0, 120) });
          input.command = d[1];
        }
        return;
      }

      if (typeof input.path !== "string") return;

      // reroute: read with a glob pattern -> glob
      if (event.tool === "read" && /[*?{]/.test(input.path) && !existsSync(absOf(input.path))) {
        log({ kind: "reroute", from: "read", to: "glob", pattern: input.path });
        event.tool = "glob";
        event.input = { pattern: input.path.replace(/^\.\//, "") };
        return;
      }

      // path: missing -> the one tracked file it means
      if (event.tool === "read") {
        const fixed = resolvePath(r, input.path, trackedFiles(r));
        if (fixed) { log({ kind: "path", tool: "read", from: input.path, to: fixed }); input.path = fixed; }
        return;
      }

      if (event.tool === "edit" && typeof input.oldString === "string" && typeof input.newString === "string") {
        if (!existsSync(absOf(input.path))) {
          const fixed = resolveEditPath(r, input.path, trackedFiles(r), input.oldString);
          if (fixed) {
            log({ kind: "path", tool: "edit", from: input.path, to: fixed });
            input.path = fixed;
          } else if (!input.oldString.trim()) {
            // reroute: creating a file through edit -> write
            log({ kind: "reroute", from: "edit", to: "write", path: input.path });
            event.tool = "write";
            event.input = input = { path: input.path, content: input.newString };
          } else {
            return; // the tool reports the missing file
          }
        }
      }

      const rel = relPath(r, input.path) ?? input.path;
      const abs = absOf(input.path);

      // import paths that do not resolve but clearly mean a project file -> the @/ alias path
      const field = event.tool === "edit" ? "newString" : event.tool === "write" ? "content" : null;
      if (field && CODE.test(rel) && typeof input[field] === "string") {
        const isFile = (x: string) => { try { return statSync(join(r, x)).isFile(); } catch { return false; } };
        const fx = fixImports(rel, input[field], isFile, (n) => existsSync(join(r, "node_modules", n)), trackedFiles(r));
        if (fx.changes.length) {
          log({ kind: "import-fix", path: rel, changes: fx.changes });
          input[field] = fx.text;
          notes.set(event.id, "\n\n" + msg("import_fixed", { changes: fx.changes.map((c) => `'${c.from}' -> '${c.to}'`).join(", ") }));
        }
        // what still does not resolve is reported at once, not at the soft deadline (night_v4 t06: "@/lib/prisma")
        if (ts()) {
          const oldText = event.tool === "edit" ? String(input.oldString ?? "") : existsSync(abs) ? readFileSync(abs, "utf8") : "";
          const bad = unresolvedImports(ts(), r, rel, input[field], importSpecs(ts(), oldText));
          if (bad.length) {
            log({ kind: "import-unresolved", path: rel, specs: bad });
            notes.set(event.id, (notes.get(event.id) ?? "") + "\n\n" + msg("import_unresolved", { path: rel, specs: bad.map((x) => `'${x}'`).join(", ") }));
          }
        }
      }

      if (event.tool === "edit" && typeof input.oldString === "string" && typeof input.newString === "string") {
        if (!existsSync(abs)) return;
        const content = readFileSync(abs, "utf8");
        // imports with an empty oldString: anchor them after the last import (night_v4 t03: Coder 14B was told
        // "oldString must not be empty" and never added `import { Flight } from '@prisma/client'`)
        if (!input.oldString.trim() && CODE.test(rel) && ts()) {
          const ins = importInsertion(ts(), rel, content, input.newString);
          if (ins) {
            log({ kind: "import-insert", path: rel });
            input.oldString = ins.oldString;
            input.newString = ins.newString;
            notes.set(event.id, (notes.get(event.id) ?? "") + `\n\n[harness] An empty oldString cannot be matched, so your imports were inserted after the existing imports of ${rel}.`);
          }
        }
        const c = checkEdit(content, input.oldString, input.newString, input.replaceAll === true);
        if (c.kind === "identical") {
          refuse("identical", `oldString and newString are identical, so this edit changes nothing. If ${rel} already has what the task needs, move on to the next item; otherwise put the changed text in newString.`, { path: rel });
        }
        if (c.kind === "already_applied") {
          refuse("already_applied", `No change needed: ${rel} already contains newString and not oldString, so this edit was already applied. Move on to the next item.`, { path: rel });
        }
        if (c.kind === "ambiguous") {
          refuse("ambiguous", `oldString matches ${c.lines.length} places in ${rel} (lines ${c.lines.join(", ")}). Add one or two neighbouring lines to oldString so it matches only the place you mean; if several places need the change, edit each one separately.`, { path: rel, lines: c.lines });
        }
        if (c.kind === "not_found") {
          if (!seen(rel)) {
            add(state.read, rel); save();
            refuse("autoread", `oldString was not found in ${rel}: you have not read this file in this session, so it was a guess. Here is the file. Copy oldString exactly from it (without the line-number prefixes) and try again.\n\n${showFile(content, input.oldString)}`, { path: rel });
          }
          // read before: the first miss is reported by the tool; from the second miss in a row on this file the
          // model is shown the lines that look most like its oldString (night_v4 t02: Coder 14B, 14 misses in a row
          // with an oldString it had invented, each a little different, so the repeat rule never fired)
          state.misses = state.misses ?? {};
          const n = (state.misses[rel] = (state.misses[rel] ?? 0) + 1);
          save();
          if (n >= 2) {
            refuse("miss-again", `oldString is not in ${rel}: this is miss ${n} in a row on this file, so the text you are replacing is not what the file contains. These are the lines that look most like it; copy oldString exactly from them (without the line-number prefixes), or re-read the file:\n\n${showFile(content, input.oldString)}`, { path: rel, misses: n });
          }
          return;
        }
        if (c.kind === "fixed") {
          log({ kind: "fuzzy", method: c.fix.method, score: c.fix.score, path: rel });
          input.oldString = c.fix.oldString;
          input.newString = c.fix.newString;
        }
        if (CODE.test(rel) && ts()) {
          const base = syntaxErrors(ts(), rel, content).length;
          const errs = syntaxErrors(ts(), rel, c.after);
          if (errs.length > base && input.replaceAll !== true) {
            // oldString stopped (or started) mid-statement: include the dangling old lines when newString replaces them
            const start = content.indexOf(input.oldString), end = start + input.oldString.length;
            const x = start >= 0 ? extendToParse(ts(), rel, content, start, end, input.newString, base) : null;
            const extOld = x ? content.slice(x.start, x.end) : "";
            if (x && content.split(extOld).length === 2) {
              log({ kind: "extend", direction: x.direction, lines: x.extraLines, path: rel });
              input.oldString = extOld;
              notes.set(event.id, (notes.get(event.id) ?? "") + `\n\n[harness] Your oldString stopped mid-statement, so old lines ${x.extraLines[0]}-${x.extraLines[1]} (which your newString already replaces) were included in the replacement to keep ${rel} valid. Re-read the file if you need the exact result.`);
              return;
            }
            // brackets: the smallest bracket fix that makes the file parse is applied instead of refusing (BAML-style)
            const fix = start >= 0 ? repairBrackets(ts(), rel, content, start, end, input.newString, base) : null;
            if (fix) {
              log({ kind: "bracket-repair", added: fix.added, removed: fix.removed, where: fix.where, path: rel });
              input.newString = fix.newString;
              notes.set(event.id, (notes.get(event.id) ?? "") + `\n\n[harness] Your newString ${fix.added ? `was missing \`${fix.added}\`` : `had an extra \`${fix.removed}\``} ${fix.where === "start" ? "at its start" : "at its end"}; the harness ${fix.added ? "added" : "removed"} it so ${rel} stays valid. Re-read the file if you need the exact result.`);
              return;
            }
            const hint = start >= 0 ? extendToParse(ts(), rel, content, start, end, input.newString, base, 60, false) : null;
            syntaxGate(rel, content, c.after, hint
              ? `Your oldString ${hint.direction === "tail" ? "ends" : "starts"} inside a statement that continues over old lines ${hint.extraLines[0]}-${hint.extraLines[1]}. Either include those lines in oldString and write their replacement in newString, or make oldString ${hint.direction === "tail" ? "end before" : "start after"} that statement.`
              : "");
          }
          syntaxGate(rel, content, c.after);
        }
        if (/\.prisma$/.test(rel)) { await prismaGate(rel, content, c.after); before.set(event.id, content); }
        return;
      }

      if (event.tool === "write" && typeof input.content === "string") {
        const exists = existsSync(abs);
        const old = exists ? readFileSync(abs, "utf8") : "";
        if (exists && !seen(rel) && old.trim()) {
          refuse("overwrite", `${rel} already exists and you have not read it in this session, so writing it would replace code you have not seen. Read it first; then use edit for changes (or write the complete new file if you mean to replace it).`, { path: rel });
        }
        // read only in part (night_v4 t06: Qwen3 read 20 of 151 schema lines, then wrote a 34-line file over it).
        // Hermes's own write_file refuses the same case, so this keeps the two harnesses alike.
        const part = state.partial?.[rel];
        if (exists && old.trim() && part && !coversAll(part, lineCount(old))) {
          const shown = part.map(([a, b]) => (a === b ? `${a}` : `${a}-${b}`)).join(", ");
          const next = part[0][0] > 1 ? 1 : part[0][1] + 1;
          refuse("overwrite", `${rel} has ${lineCount(old)} lines and you have read only lines ${shown} of it in this session, so writing it would replace code you have not seen. Read the rest first (offset: ${next}), or use edit to change only the part you mean.`, { path: rel, partial: part });
        }
        if (CODE.test(rel) && ts()) {
          const base = syntaxErrors(ts(), rel, old).length;
          if (syntaxErrors(ts(), rel, input.content).length > base) {
            const fix = repairBrackets(ts(), rel, old, 0, old.length, input.content, base);
            if (fix) {
              log({ kind: "bracket-repair", added: fix.added, removed: fix.removed, where: fix.where, path: rel });
              input.content = fix.newString;
              notes.set(event.id, (notes.get(event.id) ?? "") + `\n\n[harness] The content ${fix.added ? `was missing \`${fix.added}\`` : `had an extra \`${fix.removed}\``} ${fix.where === "start" ? "at its start" : "at its end"}; the harness ${fix.added ? "added" : "removed"} it so ${rel} is valid.`);
            }
          }
          syntaxGate(rel, old, input.content);
        }
        if (/\.prisma$/.test(rel)) { await prismaGate(rel, old, input.content); before.set(event.id, exists ? old : null); }
      }
    });

    await ctx.tool.hook("execute.after", async (event: any) => {
      const r = root();
      const input: any = event.input ?? {};
      const key = keys.get(event.id) ?? callKey(event.tool, input);
      keys.delete(event.id);
      const rel = typeof input.path === "string" ? relPath(r, input.path) ?? input.path : null;
      if (event.status === "error") {
        const msg = String(event.error?.message ?? "").split("\n").slice(0, 6).join("\n").slice(0, 600);
        if (!/^You already made exactly/.test(msg)) state.failed[key] = { msg, path: rel ?? undefined };
        if (state.recent[state.recent.length - 1] !== key) state.recent.push(key);
      } else {
        if (event.tool === "read" && rel) {
          add(state.read, rel);
          const abs = join(r, rel);
          const text = existsSync(abs) && !statSync(abs).isDirectory() ? readFileSync(abs, "utf8") : null;
          const res: any = event.result ?? {};
          const shown = typeof res.output === "string" ? res.output : typeof res.content === "string" ? res.content
            : Array.isArray(res.content) ? res.content.map((c: any) => c?.text ?? "").join("\n") : "";
          if (text !== null && /^\d+: /m.test(shown)) {
            const ranges = mergeLines(state.partial?.[rel] ?? [], shown);
            state.partial = state.partial ?? {};
            if (coversAll(ranges, lineCount(text))) delete state.partial[rel]; else state.partial[rel] = ranges;
          }
          if (state.misses) delete state.misses[rel];
          // what was just read may make an earlier failed call on that file valid (e.g. a refused overwrite)
          for (const [k, f] of Object.entries(state.failed)) if (f.path === rel) delete state.failed[k];
        }
        if (event.tool === "shell" && typeof input.command === "string" && /^\s*(cat|head|tail|nl|bat|sed\s+-n)\b/.test(input.command)) {
          // a file shown through the shell counts as read
          const files = new Set(trackedFiles(r));
          for (const tok of input.command.split(/[\s|;&<>]+/)) {
            const t = tok.replace(/^['"]|['"]$/g, "").replace(/\\/g, "").replace(/^\.\//, "");
            if (files.has(t)) add(state.read, t);
          }
        }
        if (["edit", "write", "patch"].includes(event.tool)) {
          if (rel) add(state.written, rel);
          if (rel && state.misses) delete state.misses[rel];
          if (rel && event.tool === "write" && state.partial) delete state.partial[rel];  // its whole content is now known
          state.recent = []; // something changed: re-reading is legitimate
          state.failed = {};  // and earlier failures may now succeed
          resetTracked();
        } else state.recent.push(key);
      }
      state.recent = state.recent.slice(-4);
      save();
      if (event.status !== "completed" || !["edit", "write"].includes(event.tool) || !rel) return;

      let note = notes.get(event.id) ?? "";
      notes.delete(event.id);
      if (/\.prisma$/.test(rel)) note += await prismaAfter(rel, before.get(event.id));
      before.delete(event.id);
      if (process.env.GUARDRAIL_TSC_ON_EDIT === "1") note += await typecheckTouched();
      if (!note) return;
      const res = event.result ?? {};
      event.result = {
        ...res,
        ...(typeof res.output === "string" ? { output: res.output + note } : {}),
        ...(typeof res.content === "string" ? { content: res.content + note } : {}),
        ...(Array.isArray(res.content) ? { content: [...res.content, { type: "text", text: note.trim() }] } : {}),
        ...(typeof res.output !== "string" && res.content === undefined ? { content: note.trim() } : {}),
      };
    });
  },
});

function syntaxGate(rel: string, beforeText: string, afterText: string, advice = "") {
  const prev = syntaxErrors(ts(), rel, beforeText).length;
  const errs = syntaxErrors(ts(), rel, afterText);
  if (errs.length > prev) {
    const e = errs[0];
    refuse("syntax", `Change refused, nothing was written: it would leave a syntax error in ${rel} at line ${e.line}: ${e.message}\nThe file would read:\n${excerpt(afterText, e.line, 3)}\n${advice || "Fix the new text (balanced brackets, braces and JSX tags) and try again."}`, { path: rel, line: e.line, message: e.message });
  }
}

// prisma: refuse a schema edit that would not validate, before it is written (like the syntax gate). The after-hook's
// undo stayed a success ("Edited … This change was undone"), so weak models repeated the same edit (night_v4 t01: 7x).
async function prismaGate(rel: string, beforeText: string, afterText: string) {
  const bin = join(root(), "node_modules", ".bin", "prisma");
  if (!existsSync(bin) || typeof afterText !== "string") return;
  const dir = mkdtempSync(join(tmpdir(), "guardrail-prisma-"));
  const tmp = join(dir, "schema.prisma");
  try {
    writeFileSync(tmp, afterText);
    const v = await run(bin, ["validate", "--schema", tmp], 60_000);
    if (v.code !== 0) {
      // a half-added relation (only dangling references) is written; prismaAfter tells the model (night_v4 t06).
      // Not when the edit removed models or enums: then the dangling references are what it deleted.
      const removed = prismaRemoved(beforeText ?? "", afterText);
      if (!removed.length && prismaPending(v.out, POLICY.prisma_pending ?? [])) { log({ kind: "prisma", pending: true, path: rel }); return; }
      const errors = v.out.replace(/\x1b\[[0-9;]*m/g, "").split("\n").filter((l) => /error|-->|\^|│|\d+ \|/i.test(l)).slice(0, 12).join("\n").split(tmp).join(rel);
      if (removed.length) refuse("prisma", msg("prisma_removed", { path: rel, names: removed.join(", "), errors }), { path: rel, removed });
      refuse("prisma", msg("prisma_refused", { path: rel, errors }), { path: rel });
    }
  } finally {
    rmSync(dir, { recursive: true, force: true });
  }
}

async function prismaAfter(rel: string, prev: string | null | undefined): Promise<string> {
  const bin = join(root(), "node_modules", ".bin", "prisma");
  if (!existsSync(bin)) return "";
  const v = await run(bin, ["validate", "--schema", rel], 60_000);
  if (v.code !== 0 && prismaPending(v.out, POLICY.prisma_pending ?? [])) {
    const errors = v.out.replace(/\x1b\[[0-9;]*m/g, "").split("\n").filter((l) => /error|-->/i.test(l) && !/Error code|Validation Error Count|validate wasm/.test(l)).slice(0, 12).join("\n");
    log({ kind: "prisma", valid: false, pending: true, path: rel });
    return "\n\n" + msg("prisma_pending", { path: rel, errors }) + fieldNote(rel, prev);
  }
  if (v.code !== 0) {
    const abs = absOf(rel);
    if (prev === null) unlinkSync(abs); else if (typeof prev === "string") writeFileSync(abs, prev);
    const msg = v.out.split("\n").filter((l) => /error|-->|\^|│|\d+ \|/i.test(l)).slice(0, 12).join("\n");
    log({ kind: "prisma", valid: false, path: rel });
    return `\n\n[harness] This change was undone: ${rel} would be invalid.\n${msg}\nThe file is back to its previous content. Fix the schema text and try again.`;
  }
  const g = await run(bin, ["generate"], 120_000);
  log({ kind: "prisma", valid: true, generated: g.code === 0, path: rel });
  return (g.code === 0 ? "\n\n" + msg("prisma_valid") : "") + fieldNote(rel, prev);
}

// a schema change that removed fields existing code still uses (night_v4 t06: Qwen3 replaced `basePrice`, then
// `durationMins`, while meaning to add `capacity`; each step validated). A note, not a refusal: a rename takes two edits.
function fieldNote(rel: string, prev: string | null | undefined): string {
  if (typeof prev !== "string") return "";
  const now = readFileSync(absOf(rel), "utf8");
  // only fields of the committed schema: existing code cannot use a field this session added (night_v4 t06: oc-q9b
  // added and then removed Airline.bookings, and was sent to read 4 files that only had "/bookings" URLs)
  let head = "";
  try { head = execFileSync("git", ["show", `HEAD:${rel}`], { cwd: root(), encoding: "utf8", stdio: ["ignore", "pipe", "ignore"] }); } catch { head = ""; }
  const committed = new Set(prismaFieldsRemoved(head, now));
  const removed = prismaFieldsRemoved(prev, now).filter((f) => committed.has(f));
  if (!removed.length) return "";
  const alt = [...new Set(removed.map((r) => r.split(".")[1]))].join("|");
  // a use is property-shaped: `.field`, `field:` or shorthand `{ field, }`, never the bare word (URLs, prose)
  const rx = new RegExp(`\\.(${alt})\\b|\\b(${alt})\\s*:|[{,]\\s*(${alt})\\s*[,}]`);
  resetTracked();
  const users = trackedFiles(root()).filter((f) => /\.(ts|tsx|js|jsx)$/.test(f) && !/^(prisma|node_modules|__eval__)\//.test(f))
    .filter((f) => { try { return rx.test(readFileSync(join(root(), f), "utf8")); } catch { return false; } }).slice(0, 5);
  if (!users.length) return "";
  log({ kind: "prisma-field-removed", removed, users, path: rel });
  return "\n\n" + msg("prisma_field_removed", { fields: removed.join(", "), path: rel, them: removed.length > 1 ? "them" : "it", files: users.join(", ") });
}

async function typecheckTouched(): Promise<string> {
  const bin = join(root(), "node_modules", ".bin", "tsc");
  if (!existsSync(bin)) return "";
  const info = (LOG ?? "/tmp/guardrail") + ".tsbuildinfo";
  const out = await run(bin, ["--noEmit", "--pretty", "false", "--incremental", "--tsBuildInfoFile", info], 90_000);
  const touched = new Set(state.written);
  const errs = parseTsc(out.out).filter((e) => touched.has(e.file));
  log({ kind: "typecheck", errors: errs.length });
  return errs.length ? `\n\n[typecheck] ${errs.length} error(s) in files you changed:\n${formatTsc(errs, root(), touched, 6)}` : "";
}
