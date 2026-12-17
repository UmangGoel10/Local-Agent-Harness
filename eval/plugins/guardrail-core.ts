// Pure logic for the OpenCode guardrail plugin (no OpenCode imports, so it can be unit-tested and replayed with Node).
// Principle: decide deterministically in the harness wherever possible; tell the model only what it must act on.
//  - resolvePath / resolveEditPath: a path that does not exist -> the one tracked file it clearly means. For edits, a
//    candidate must actually contain the text being replaced (schema-aligned choice, after BAML's union coercion).
//  - checkEdit: classify an edit before it runs: ok | fixed (line-number prefixes, indentation, near-miss) | ambiguous
//    (with match locations) | identical | already_applied | not_found. Fuzzy fixes are used only when unique and
//    confident (Roo Code apply_diff, Hermes patch).
//  - syntaxErrors: TypeScript parser diagnostics, so an edit that would break the file's syntax is refused before it is
//    written (SWE-agent's lint-on-edit guardrail).
//  - parseTsc / formatTsc: compiler errors grouped by file with the offending source line.
import { execFileSync } from "node:child_process";
import { existsSync, readFileSync } from "node:fs";
import { basename, dirname, isAbsolute, join, normalize, relative } from "node:path";

let tracked: string[] | null = null;
export function trackedFiles(root: string): string[] {
  if (tracked) return tracked;
  try {
    tracked = execFileSync("git", ["ls-files", "--cached", "--others", "--exclude-standard"], { cwd: root, encoding: "utf8" })
      .split("\n").filter(Boolean);
  } catch {
    tracked = [];
  }
  return tracked;
}
export function resetTracked() {
  tracked = null;
}

export function relPath(root: string, p: string): string | null {
  const rel = isAbsolute(p) ? relative(root, p) : p.replace(/^\.\//, "");
  return rel.startsWith("..") ? null : rel;
}

/** "/middleware.ts": a repo path written as if the repo were the filesystem root -> "middleware.ts". Only when the
 *  absolute path does not exist, lies outside the repo, and the same path exists inside the repo. */
const CODE_FILE = /\.(ts|tsx|js|jsx|mts|cts|mjs|cjs)$/;
const tsOptions = new Map<string, any>();
/** The repo's tsconfig compiler options (paths such as "@/*" included), parsed once per repo. */
export function compilerOptions(ts: any, root: string): any {
  if (!tsOptions.has(root)) {
    const cfg = join(root, "tsconfig.json");
    tsOptions.set(root, existsSync(cfg) ? ts.parseJsonConfigFileContent(ts.readConfigFile(cfg, ts.sys.readFile).config, ts.sys, root).options : {});
  }
  return tsOptions.get(root);
}

/** Imports in `text` (the new content of repo file `fileName`) that TypeScript cannot resolve, after `fixImports` has
 *  re-pointed what it can (night_v4 t06: oc-q9b imported `prisma` from "@/lib/prisma", which this project does not
 *  have, and learned it only from the soft-deadline typecheck 13 minutes later). Reported, never refused: a model may
 *  create the module next. `skip`: specifiers already in the old text (only new imports are reported). */
export function unresolvedImports(ts: any, root: string, fileName: string, text: string, skip: string[] = []): string[] {
  if (!CODE_FILE.test(fileName)) return [];
  const opts = compilerOptions(ts, root);
  const abs = join(root, fileName);
  const out: string[] = [];
  for (const imp of ts.preProcessFile(text, true, true).importedFiles as { fileName: string }[]) {
    const spec = imp.fileName;
    if (skip.includes(spec) || out.includes(spec) || spec.startsWith("node:") || (/\.[a-z0-9]+$/i.test(spec) && !CODE_FILE.test(spec))) continue;
    if (!ts.resolveModuleName(spec, abs, opts, ts.sys).resolvedModule) out.push(spec);
  }
  return out;
}

export const importSpecs = (ts: any, text: string): string[] => (ts.preProcessFile(text ?? "", true, true).importedFiles as { fileName: string }[]).map((f) => f.fileName);

/** Same rule as gates.prisma_pending: every `error:` of `prisma validate` is a dangling reference (half-added relation). */
export function prismaPending(out: string, patterns: string[]): boolean {
  const errs = out.replace(/\x1b\[[0-9;]*m/g, "").split("\n").map((l) => /^\s*error:\s*(.*)$/.exec(l)?.[1]).filter((m): m is string => !!m);
  return errs.length > 0 && errs.every((m) => patterns.some((p) => m.includes(p)));
}

/** Read coverage, as Hermes's write guard keeps it: the "N: " numbered lines a read showed, merged into ranges. A file
 *  counts as read in full once the ranges cover 1..its line count (one page, or pages read to the last line). */
export function mergeLines(ranges: [number, number][], output: string): [number, number][] {
  const nums = [...output.matchAll(/^(\d+): /gm)].map((m) => Number(m[1]));
  const all: [number, number][] = [...ranges, ...nums.map((n) => [n, n] as [number, number])].sort((a, b) => a[0] - b[0]);
  const out: [number, number][] = [];
  for (const [a, b] of all) {
    const last = out[out.length - 1];
    if (last && a <= last[1] + 1) last[1] = Math.max(last[1], b); else out.push([a, b]);
  }
  return out;
}
export const lineCount = (text: string) => { const n = text.split("\n").length; return text.endsWith("\n") ? n - 1 : n; };
export const coversAll = (ranges: [number, number][], total: number) => total <= 0 || (ranges.length === 1 && ranges[0][0] <= 1 && ranges[0][1] >= total);

/** Fields ("Flight.durationMins") of models that exist in both schemas, present in `before` and gone from `after`.
 *  night_v4 t06: Qwen3 meant to ADD `capacity Int` to Flight but replaced `basePrice`, then replaced `durationMins`;
 *  every step validated, so only a check on what the change removes sees it. Same rule as gates.prisma_fields_removed. */
export function prismaFieldsRemoved(before: string, after: string): string[] {
  const models = (t: string) => {
    const m = new Map<string, Set<string>>();
    for (const b of (t ?? "").matchAll(/^[ \t]*model[ \t]+(\w+)[ \t]*\{([^}]*)\}/gm)) {
      m.set(b[1], new Set([...b[2].matchAll(/^[ \t]+([A-Za-z_]\w*)[ \t]+[A-Za-z]/gm)].map((f) => f[1])));
    }
    return m;
  };
  const a = models(after), out: string[] = [];
  for (const [name, fields] of models(before)) {
    const now = a.get(name);
    if (now) for (const f of fields) if (!now.has(f)) out.push(`${name}.${f}`);
  }
  return out.sort();
}

/** Blocks ("model User", "enum Role", ...) declared in `before` and gone from `after`. An invalid schema that lost
 *  blocks is not a half-added relation: its dangling references are the models it deleted (night_v4 t06: Qwen3 wrote
 *  only `model Booking` over the 151-line schema). Same rule as gates.py prisma_removed. */
export function prismaRemoved(before: string, after: string): string[] {
  const have = (t: string) => new Set([...(t ?? "").matchAll(/^[ \t]*(model|enum|type|view)[ \t]+(\w+)[ \t]*\{/gm)].map((m) => `${m[1]} ${m[2]}`));
  const a = have(after);
  return [...have(before)].filter((b) => !a.has(b)).sort();
}

export function rootRelative(root: string, p: string): string | null {
  if (!isAbsolute(p) || !relative(root, p).startsWith("..") || existsSync(p)) return null;
  const s = p.replace(/^\/+/, "");
  if (!s) return null;
  if (existsSync(join(root, s))) return s;
  // a NEW file ("/lib/prisma.ts", night_v4 t05): its top folder exists in the repo and not at the filesystem root
  const top = s.split("/")[0];
  return s.includes("/") && existsSync(join(root, top)) && !existsSync("/" + top) ? s : null;
}

function candidates(rel: string, files: string[]): string[] {
  const bySuffix = files.filter((f) => f === rel || f.endsWith("/" + rel));
  if (bySuffix.length) return bySuffix;
  const base = basename(rel);
  return files.filter((f) => basename(f) === base);
}

/** read: a missing path -> the unique tracked file it names by suffix, else by basename. */
export function resolvePath(root: string, p: string, files: string[]): string | null {
  const abs = isAbsolute(p) ? p : join(root, p);
  if (existsSync(abs)) return null;
  const rel = relPath(root, p);
  if (!rel) return null;
  const c = candidates(rel, files);
  return c.length === 1 ? c[0] : null;
}

/** edit: a missing path -> the one candidate file that contains oldString (exactly or by a confident fuzzy match). */
export function resolveEditPath(root: string, p: string, files: string[], oldString: string,
  read: (f: string) => string | null = (f) => (existsSync(join(root, f)) ? readFileSync(join(root, f), "utf8") : null)): string | null {
  const abs = isAbsolute(p) ? p : join(root, p);
  if (existsSync(abs)) return null;
  const rel = relPath(root, p);
  if (!rel || !oldString.trim()) return null;
  const fits = candidates(rel, files).filter((f) => {
    const c = read(f);
    return c !== null && (c.includes(oldString) || fuzzyOldString(c, oldString, oldString) !== null);
  });
  return fits.length === 1 ? fits[0] : null;
}

const lead = (s: string) => s.match(/^[ \t]*/)![0];

function trimBlank(lines: string[]) {
  let a = 0, b = lines.length;
  while (a < b && !lines[a].trim()) a++;
  while (b > a && !lines[b - 1].trim()) b--;
  return lines.slice(a, b);
}

export function levenshtein(a: string, b: string): number {
  if (a === b) return 0;
  if (!a.length) return b.length;
  if (!b.length) return a.length;
  let prev = new Array(b.length + 1);
  for (let j = 0; j <= b.length; j++) prev[j] = j;
  for (let i = 1; i <= a.length; i++) {
    const cur = new Array(b.length + 1);
    cur[0] = i;
    for (let j = 1; j <= b.length; j++) {
      cur[j] = Math.min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (a[i - 1] === b[j - 1] ? 0 : 1));
    }
    prev = cur;
  }
  return prev[b.length];
}

const norm = (s: string) => s.replace(/\s+/g, " ").trim();

export interface FuzzyFix { oldString: string; newString: string; method: "prefix" | "indent" | "blank-lines" | "similar"; score: number }

const PREFIX = /^\d+: /;
/** Read output prefixes lines with "N: ". A model that copies them (on most lines) gets them stripped. */
export function stripLinePrefixes(s: string): string | null {
  const lines = s.split("\n");
  const nonblank = lines.filter((l) => l.trim());
  const hits = nonblank.filter((l) => PREFIX.test(l)).length;
  if (!nonblank.length || hits * 2 < nonblank.length) return null;
  return lines.map((l) => l.replace(PREFIX, "")).join("\n");
}

/** Re-indent newString to the file: each line takes the indent correction of the old line it matches; a changed
 *  line takes the correction of the next old line not yet consumed (the line it most likely replaces). */
function reindent(oldLines: string[], fileLines: string[], newString: string): string {
  const pairs = oldLines.map((o, k) => [o, fileLines[k]] as const).filter(([o]) => o.trim());
  if (!pairs.length) return newString;
  const delta = (k: number) => lead(pairs[k][1]).length - lead(pairs[k][0]).length;
  if (pairs.every((_, k) => delta(k) === delta(0)) && delta(0) === 0) return newString;
  let ptr = 0;
  return newString.split("\n").map((l) => {
    if (!l.trim()) return l;
    let k = pairs.findIndex(([o], i) => i >= ptr && o.trim() === l.trim());
    if (k >= 0) ptr = k + 1; else k = Math.min(ptr, pairs.length - 1);
    const d = delta(k);
    return d > 0 ? " ".repeat(d) + l : l.slice(Math.min(-d, lead(l).length));
  }).join("\n");
}

export function fuzzyOldString(content: string, oldString: string, newString: string): FuzzyFix | null {
  if (!oldString.trim() || content.includes(oldString)) return null;
  const stripped = stripLinePrefixes(oldString);
  if (stripped !== null) {
    const nw = stripLinePrefixes(newString) ?? newString;
    if (content.includes(stripped) && count(content, stripped) === 1) return { oldString: stripped, newString: nw, method: "prefix", score: 1 };
    const inner = fuzzyOldString(content, stripped, nw);
    if (inner) return { ...inner, method: inner.method };
  }
  const fileLines = content.split("\n");
  const want = trimBlank(oldString.replace(/\r\n/g, "\n").split("\n"));
  if (!want.length) return null;
  const n = want.length;

  // 1) same lines, ignoring indentation and trailing whitespace
  const hits: number[] = [];
  for (let i = 0; i + n <= fileLines.length; i++) {
    let ok = true;
    for (let k = 0; k < n && ok; k++) ok = fileLines[i + k].trim() === want[k].trim();
    if (ok) hits.push(i);
  }
  if (hits.length === 1) {
    const window = fileLines.slice(hits[0], hits[0] + n);
    return { oldString: window.join("\n"), newString: reindent(want, window, newString), method: "indent", score: 1 };
  }
  if (hits.length > 1) return null; // ambiguous: let the tool report it

  // 1b) same non-blank lines, ignoring indentation and blank lines (a dropped or extra blank line)
  const wantNb = want.filter((l) => l.trim()).map((l) => l.trim());
  const nb = fileLines.map((l, i) => [l.trim(), i] as const).filter(([t]) => t);
  const nbHits: number[] = [];
  if (wantNb.length >= 2) {
    for (let i = 0; i + wantNb.length <= nb.length; i++) {
      let ok = true;
      for (let k = 0; k < wantNb.length && ok; k++) ok = nb[i + k][0] === wantNb[k];
      if (ok) nbHits.push(i);
    }
  }
  if (nbHits.length === 1) {
    const a = nb[nbHits[0]][1], b = nb[nbHits[0] + wantNb.length - 1][1];
    const window = fileLines.slice(a, b + 1);
    const wantNbLines = want.filter((l) => l.trim());
    const fileNbLines = window.filter((l) => l.trim());
    return { oldString: window.join("\n"), newString: reindent(wantNbLines, fileNbLines, newString), method: "blank-lines", score: 1 };
  }

  // 2) most similar window of the same line count (tolerates small typos / hallucinated tokens)
  const target = norm(want.join("\n"));
  if (target.length > 4000 || fileLines.length > 3000) return null;
  let best = { i: -1, score: 0 }, second = 0;
  for (let i = 0; i + n <= fileLines.length; i++) {
    const cand = norm(fileLines.slice(i, i + n).join("\n"));
    const score = 1 - levenshtein(cand, target) / Math.max(cand.length, target.length, 1);
    if (score > best.score) { second = best.score; best = { i, score }; } else if (score > second) second = score;
  }
  if (best.i >= 0 && best.score >= 0.9 && best.score - second >= 0.05) {
    const window = fileLines.slice(best.i, best.i + n);
    // every line must itself be close (Hermes fuzzy_match's context_aware floor, 0.8): one invented line in an otherwise
    // matching window is not a typo (night_v4 t06: "model Flight {" for the file's "model Session {" scored 0.934 as a
    // window, and the edit would have renamed Session). Closers at the window's edges are carryBoundary's case.
    const lineSim = (w: string, f: string, k: number) => {
      let x = norm(w), y = norm(f);
      if (k === 0) { x = x.replace(/^[\s})\]]+/, ""); y = y.replace(/^[\s})\]]+/, ""); }
      if (k === n - 1) { x = x.replace(/[\s)\]};,]+$/, ""); y = y.replace(/[\s)\]};,]+$/, ""); }
      return 1 - levenshtein(x, y) / Math.max(x.length, y.length, 1);
    };
    if (want.some((w, k) => lineSim(w, window[k], k) < 0.8)) return null;
    return { oldString: window.join("\n"), newString: carryBoundary(want, window, keepContext(want, window, newString)), method: "similar", score: Number(best.score.toFixed(3)) };
  }
  return null;
}

/** A similar-window match: lines the edit keeps unchanged (in oldString and newString alike) are written as the FILE
 *  has them, not as the model copied them, so a near-miss copy ("a - b" for the file's "a + b") never rewrites a line
 *  the model did not mean to change. Lines are paired by a longest common subsequence of oldString and newString. */
export function keepContext(want: string[], window: string[], newString: string): string {
  const out = newString.split("\n");
  const a = want.map((l) => l.trim()), b = out.map((l) => l.trim());
  const L: number[][] = Array.from({ length: a.length + 1 }, () => new Array(b.length + 1).fill(0));
  for (let i = a.length - 1; i >= 0; i--) for (let j = b.length - 1; j >= 0; j--) {
    L[i][j] = a[i] === b[j] ? L[i + 1][j + 1] + 1 : Math.max(L[i + 1][j], L[i][j + 1]);
  }
  for (let i = 0, j = 0; i < a.length && j < b.length;) {
    if (a[i] === b[j]) {
      if (a[i] && norm(window[i]) !== norm(want[i])) out[j] = window[i];
      i++; j++;
    } else if (L[i + 1][j] >= L[i][j + 1]) i++; else j++;
  }
  return out.join("\n");
}

/** A similar-window match can cover closing tokens the model left out at the edges ("  } catch {" for its "  catch {").
 *  When the model's newString keeps that same first (or last) line, put the tokens back, or the edit drops a brace
 *  (night_v4 t02: Qwen3 14B sent "catch {" for "} catch {" five times; each was refused for a syntax error). */
export function carryBoundary(want: string[], window: string[], newString: string): string {
  const out = newString.split("\n");
  const f = window[0].trimStart(), w = want[0].trimStart();
  if (f !== w && f.endsWith(w) && w && /^[\s})\]]+$/.test(f.slice(0, f.length - w.length)) && out[0].trimStart().startsWith(w)) {
    out[0] = lead(out[0]) + f.slice(0, f.length - w.length) + out[0].trimStart();
  }
  const fl = window[window.length - 1].trimEnd(), wl = want[want.length - 1].trimEnd(), last = out.length - 1;
  if (fl !== wl && fl.startsWith(wl) && wl.trim() && /^[\s)\]};,]+$/.test(fl.slice(wl.length)) && out[last].trimEnd().endsWith(wl.trim())) {
    out[last] = out[last].trimEnd() + fl.slice(wl.length);
  }
  return out.join("\n");
}

function count(hay: string, needle: string): number {
  if (!needle) return 0;
  let n = 0, i = 0;
  while ((i = hay.indexOf(needle, i)) !== -1) { n++; i += needle.length; }
  return n;
}

function lineOf(content: string, index: number): number {
  return content.slice(0, index).split("\n").length;
}

export type EditCheck =
  | { kind: "ok"; after: string }
  | { kind: "fixed"; fix: FuzzyFix; after: string }
  | { kind: "ambiguous"; lines: number[] }
  | { kind: "identical" }
  | { kind: "already_applied" }
  | { kind: "not_found" };

/** What an edit would do to `content`, decided before the edit tool runs. `after` is the would-be file. */
export function checkEdit(content: string, oldString: string, newString: string, replaceAll = false): EditCheck {
  if (oldString === newString) return { kind: "identical" };
  const n = count(content, oldString);
  if (n === 1 || (n > 1 && replaceAll)) {
    return { kind: "ok", after: replaceAll ? content.split(oldString).join(newString) : content.replace(oldString, () => newString) };
  }
  if (n > 1) {
    const lines: number[] = [];
    let i = 0;
    while ((i = content.indexOf(oldString, i)) !== -1) { lines.push(lineOf(content, i)); i += oldString.length; }
    return { kind: "ambiguous", lines };
  }
  const fix = fuzzyOldString(content, oldString, newString);
  if (fix && fix.oldString !== fix.newString) return { kind: "fixed", fix, after: content.replace(fix.oldString, () => fix.newString) };
  if (newString.trim().length > 10 && content.includes(newString)) return { kind: "already_applied" };
  return { kind: "not_found" };
}

export interface SyntaxError { line: number; col: number; message: string }

/** File-local errors: the parser's diagnostics plus TypeScript's grammar checks (codes 1000-1999, e.g. `export` inside
 *  a block), from a one-file program with no lib and no module resolution, so no type information is needed (~20 ms).
 *  `ts` is the project's typescript. */
export function syntaxErrors(ts: any, fileName: string, text: string): SyntaxError[] {
  const kind = /\.tsx$/.test(fileName) ? ts.ScriptKind.TSX : /\.jsx$/.test(fileName) ? ts.ScriptKind.JSX
    : /\.(js|mjs|cjs)$/.test(fileName) ? ts.ScriptKind.JS : ts.ScriptKind.TS;
  const sf = ts.createSourceFile(fileName, text, ts.ScriptTarget.Latest, true, kind);
  let diags: any[] = [...(sf.parseDiagnostics ?? [])];
  if (!diags.length) {
    try {
      const options = { noLib: true, noResolve: true, types: [], noEmit: true, allowJs: true,
        target: ts.ScriptTarget.ESNext, module: ts.ModuleKind.ESNext, jsx: ts.JsxEmit.ReactJSX };
      const host = ts.createCompilerHost(options);
      host.getSourceFile = (n: string) => (n === fileName ? sf : undefined);
      host.fileExists = (n: string) => n === fileName;
      const prog = ts.createProgram({ rootNames: [fileName], options, host });
      diags = prog.getSemanticDiagnostics(sf).filter((d: any) => d.code >= 1000 && d.code < 2000);
    } catch { /* grammar check is best effort */ }
  }
  return diags.map((d: any) => {
    const { line, character } = sf.getLineAndCharacterOfPosition(d.start ?? 0);
    return { line: line + 1, col: character + 1, message: ts.flattenDiagnosticMessageText(d.messageText, " ") };
  });
}

// ---------------------------------------------------------------- deterministic bracket repair (BAML-style: repair
// what is unambiguous, refuse only what is not). An edit whose newString is short of (or has extra) brackets compared
// with the text it replaces gets the smallest bracket fix that makes the file parse with no new syntax errors.

const OPEN: Record<number, string> = {}, CLOSE: Record<number, string> = {};
const PAIR: Record<string, string> = { "{": "}", "(": ")", "[": "]" };

/** Bracket tokens of `text` in order (strings, comments and regexes skipped by the TypeScript scanner). */
export function bracketTokens(ts: any, text: string, jsx: boolean): string[] | null {
  if (!OPEN[ts.SyntaxKind.OpenBraceToken]) {
    OPEN[ts.SyntaxKind.OpenBraceToken] = "{"; OPEN[ts.SyntaxKind.OpenParenToken] = "("; OPEN[ts.SyntaxKind.OpenBracketToken] = "[";
    CLOSE[ts.SyntaxKind.CloseBraceToken] = "}"; CLOSE[ts.SyntaxKind.CloseParenToken] = ")"; CLOSE[ts.SyntaxKind.CloseBracketToken] = "]";
  }
  if (text.includes("`")) return null; // template literals: brace scanning needs the parser's help; do not guess
  const sc = ts.createScanner(ts.ScriptTarget.Latest, true, jsx ? ts.LanguageVariant.JSX : ts.LanguageVariant.Standard, text);
  const out: string[] = [];
  for (let k = sc.scan(), guard = 0; k !== ts.SyntaxKind.EndOfFileToken && guard < 200000; k = sc.scan(), guard++) {
    if (OPEN[k]) out.push(OPEN[k]); else if (CLOSE[k]) out.push(CLOSE[k]);
  }
  return out;
}

const net = (toks: string[]) => {
  const n: Record<string, number> = { "{": 0, "(": 0, "[": 0 };
  for (const t of toks) { if (PAIR[t] !== undefined) n[t]++; else n[Object.keys(PAIR).find((o) => PAIR[o] === t)!]--; }
  return n;
};

export interface BracketFix { newString: string; added: string; removed: string; where: "start" | "end" }

/** Smallest bracket fix of newString (replacing content[start:end]) that leaves no more syntax errors than `base`. */
export function repairBrackets(ts: any, fileName: string, content: string, start: number, end: number,
  newString: string, base: number): BracketFix | null {
  const jsx = /\.(tsx|jsx)$/.test(fileName);
  const oldText = content.slice(start, end);
  const to = bracketTokens(ts, oldText, jsx), tn = bracketTokens(ts, newString, jsx);
  if (!to || !tn) return null;
  const no = net(to), nn = net(tn);
  const delta: Record<string, number> = {};
  let any = false;
  for (const k of Object.keys(PAIR)) { delta[k] = nn[k] - no[k]; if (delta[k]) any = true; }
  if (!any) return null; // the brackets balance like the old text: not a bracket problem
  // only one bracket missing or extra is unambiguous; more is a guess that can parse yet mean nothing
  // ("export function f( {" + "})" parses as a bodiless overload signature)
  if (Object.values(delta).reduce((a, d) => a + Math.abs(d), 0) !== 1) return null;
  const parses = (ns: string) => syntaxErrors(ts, fileName, content.slice(0, start) + ns + content.slice(end)).length <= base;
  const cands: BracketFix[] = [];
  const indent = (newString.match(/^[ \t]*/) ?? [""])[0];
  // newString opens more than the old text: closers it dropped at the start (old began "} catch {"), or closers missing
  // at the end (innermost first)
  if (Object.values(delta).some((d) => d > 0)) {
    const lead = oldText.trimStart().match(/^[})\]\s]+/)?.[0]?.replace(/\s+$/, "") ?? "";
    let need = { ...delta }, pre = "";
    for (const ch of lead.replace(/\s/g, "")) {
      const o = Object.keys(PAIR).find((k) => PAIR[k] === ch)!;
      if (need[o] > 0) { pre += ch; need[o]--; }
    }
    if (pre && Object.values(need).every((d) => d <= 0)) {
      const ns = newString.replace(/^([ \t]*)/, `$1${pre} `);
      cands.push({ newString: ns, added: pre, removed: "", where: "start" });
    }
    const stack: string[] = [];
    for (const t of tn) { if (PAIR[t] !== undefined) stack.push(t); else if (stack.length && PAIR[stack[stack.length - 1]] === t) stack.pop(); }
    need = { ...delta };
    let post = "";
    for (let i = stack.length - 1; i >= 0; i--) if (need[stack[i]] > 0) { post += PAIR[stack[i]]; need[stack[i]]--; }
    if (post && Object.values(need).every((d) => d <= 0)) {
      const trimmed = newString.replace(/\s+$/, ""), tail = newString.slice(trimmed.length);
      cands.push({ newString: `${trimmed}\n${indent}${post}${tail}`, added: post, removed: "", where: "end" });
      cands.push({ newString: `${trimmed}${post}${tail}`, added: post, removed: "", where: "end" });
      if (/[;,]$/.test(trimmed)) // "Math.max(x, 1;" -> "Math.max(x, 1);"
        cands.push({ newString: `${trimmed.slice(0, -1)}${post}${trimmed.slice(-1)}${tail}`, added: post, removed: "", where: "end" });
    }
  }
  // newString closes more than the old text: drop the extra closers at its end
  if (Object.values(delta).every((d) => d <= 0)) {
    let ns = newString.replace(/\s+$/, ""), removed = "";
    const need = Object.fromEntries(Object.entries(delta).map(([k, d]) => [PAIR[k], -d]));
    while (ns.length && need[ns[ns.length - 1]] > 0) { removed = ns[ns.length - 1] + removed; need[ns[ns.length - 1]]--; ns = ns.slice(0, -1).replace(/\s+$/, ""); }
    if (removed && Object.values(need).every((d) => d <= 0)) cands.push({ newString: ns + newString.slice(newString.replace(/\s+$/, "").length), added: "", removed, where: "end" });
  }
  // BAML's rule: build every candidate, and do not pick when two different readings fit (a closer that parses both at
  // the start and at the end changes what the code means; the two end placements differ only in layout)
  const ok = cands.filter((c) => parses(c.newString));
  if (!ok.length) return null;
  if (new Set(ok.map((c) => c.where)).size > 1) return null;
  return ok[0];
}

// ---------------------------------------------------------------- imports given as an edit with an empty oldString:
// the one meaning is "add these imports", so anchor them after the file's last import (or after a leading directive
// such as 'use client'), skipping imports the file already has.

/** newString consists only of import declarations (parsed, not guessed). */
export function isImportBlock(ts: any, text: string): boolean {
  if (!text.trim()) return false;
  const sf = ts.createSourceFile("x.ts", text, ts.ScriptTarget.Latest, true, ts.ScriptKind.TSX);
  return (sf.parseDiagnostics ?? []).length === 0 && sf.statements.length > 0
    && sf.statements.every((st: any) => st.kind === ts.SyntaxKind.ImportDeclaration);
}

/** The edit that inserts `imports` after the last import (or the leading directive) of `content`, or null. */
export function importInsertion(ts: any, fileName: string, content: string, imports: string): { oldString: string; newString: string } | null {
  if (!isImportBlock(ts, imports)) return null;
  const kind = /\.tsx$/.test(fileName) ? ts.ScriptKind.TSX : ts.ScriptKind.TS;
  const sf = ts.createSourceFile(fileName, content, ts.ScriptTarget.Latest, true, kind);
  const have = new Set(sf.statements.filter((st: any) => st.kind === ts.SyntaxKind.ImportDeclaration).map((st: any) => st.getText(sf).replace(/\s+/g, " ").trim()));
  const fresh = imports.split("\n").map((l) => l.trimEnd()).filter((l) => l.trim() && !have.has(l.replace(/\s+/g, " ").trim()));
  if (!fresh.length) return null;
  let anchor: any = null;
  for (const st of sf.statements) {
    const isDirective = st.kind === ts.SyntaxKind.ExpressionStatement && st.expression?.kind === ts.SyntaxKind.StringLiteral;
    if (st.kind === ts.SyntaxKind.ImportDeclaration || (isDirective && !anchor)) anchor = st; else break;
  }
  if (!anchor) {
    const first = sf.statements[0];
    if (!first) return null;
    const old = content.slice(first.getStart(sf), first.getEnd());
    return content.split(old).length === 2 ? { oldString: old, newString: fresh.join("\n") + "\n\n" + old } : null;
  }
  const old = content.slice(anchor.getStart(sf), anchor.getEnd());
  return content.split(old).length === 2 ? { oldString: old, newString: old + "\n" + fresh.join("\n") } : null;
}

/** A few numbered lines around `line` of `text`, marking the line itself. */
export function excerpt(text: string, line: number, radius = 2): string {
  const lines = text.split("\n");
  const a = Math.max(1, line - radius), b = Math.min(lines.length, line + radius);
  const out: string[] = [];
  for (let i = a; i <= b; i++) out.push(`${i === line ? ">" : " "}${i}: ${lines[i - 1]}`);
  return out.join("\n");
}

export interface TscError { file: string; line: number; col: number; code: string; message: string }

export function parseTsc(out: string): TscError[] {
  const errs: TscError[] = [];
  for (const l of out.split("\n")) {
    const m = l.match(/^(.+?)\((\d+),(\d+)\): error (TS\d+): (.*)$/);
    if (m) errs.push({ file: m[1], line: +m[2], col: +m[3], code: m[4], message: m[5] });
  }
  return errs;
}

/** Errors grouped by file, the files the agent touched first, each with its source line; at most `max` shown. */
export function formatTsc(errs: TscError[], root: string, touched: Set<string>, max = 8): string {
  const order = [...errs].sort((a, b) => Number(touched.has(b.file)) - Number(touched.has(a.file)));
  const shown = order.slice(0, max);
  const byFile = new Map<string, TscError[]>();
  for (const e of shown) byFile.set(e.file, [...(byFile.get(e.file) ?? []), e]);
  const parts: string[] = [];
  for (const [file, list] of byFile) {
    let src: string[] = [];
    try { src = readFileSync(join(root, file), "utf8").split("\n"); } catch { /* file gone */ }
    parts.push(`${file}:`);
    for (const e of list) parts.push(`  line ${e.line}: ${e.code} ${e.message}${src[e.line - 1] !== undefined ? `\n    ${e.line}: ${src[e.line - 1].trim()}` : ""}`);
  }
  if (errs.length > shown.length) parts.push(`... and ${errs.length - shown.length} more`);
  return parts.join("\n");
}

export interface Extension { start: number; end: number; extraLines: [number, number]; direction: "tail" | "head" }

/** An edit whose oldString stops (or starts) mid-statement leaves a dangling fragment of the old code. Extend the
 *  replaced region [start, end) line by line, tail first then head, to the smallest span after which the file parses
 *  with no more errors than before, but only when the extra old lines are re-implemented in newString (at least 60% of
 *  their non-blank lines appear in it). */
export function extendToParse(ts: any, fileName: string, content: string, start: number, end: number, newString: string,
  baseErrors: number, maxLines = 60, requireCovered = true): Extension | null {
  const newLines = new Set(newString.split("\n").map((l) => l.trim()).filter(Boolean));
  const covered = (extra: string) => {
    if (!requireCovered) return true;
    const ls = extra.split("\n").map((l) => l.trim()).filter(Boolean);
    return ls.length > 0 && ls.filter((l) => newLines.has(l) || newString.includes(l)).length / ls.length >= 0.6;
  };
  const parses = (a: number, b: number) => syntaxErrors(ts, fileName, content.slice(0, a) + newString + content.slice(b)).length <= baseErrors;
  const lineNo = (i: number) => content.slice(0, i).split("\n").length;
  // tail: extend the end to the end of each following line
  let b = end;
  for (let k = 0; k < maxLines; k++) {
    const nl = content.indexOf("\n", content[b] === "\n" ? b + 1 : b);
    b = nl === -1 ? content.length : nl;
    if (covered(content.slice(end, b)) && parses(start, b)) return { start, end: b, extraLines: [lineNo(end + 1), lineNo(b)], direction: "tail" };
    if (nl === -1) break;
  }
  // head: extend the start to the start of each preceding line
  let a = start;
  for (let k = 0; k < maxLines && a > 0; k++) {
    const prev = content.lastIndexOf("\n", a - 2);
    a = prev === -1 ? 0 : prev + 1;
    if (covered(content.slice(a, start)) && parses(a, end)) return { start: a, end, extraLines: [lineNo(a), lineNo(start - 1)], direction: "head" };
  }
  return null;
}

const EXTS = ["", ".ts", ".tsx", ".js", ".jsx", ".mts", "/index.ts", "/index.tsx", "/index.js"];
const IMPORT_RX = /(\bfrom\s+|\bimport\s*\(\s*|\brequire\s*\(\s*|^\s*import\s+)(['"])([^'"\n]+)\2/gm;

/** Import specifiers that do not resolve but clearly mean a project file -> the `@/` alias path (tsconfig "@/*": ["./*"]).
 *  'lib/prisma' (bare) and '../../lib/prisma' (wrong depth) both become '@/lib/prisma' when lib/prisma.ts exists and
 *  the name is not a package. `exists(rel)` answers for repo-relative paths. */
export function fixImports(fromFile: string, text: string, exists: (rel: string) => boolean, isPackage: (name: string) => boolean,
  files: string[] = []): { text: string; changes: { from: string; to: string }[] } {
  const changes: { from: string; to: string }[] = [];
  const resolves = (rel: string) => EXTS.some((e) => exists(rel + e));
  const out = text.replace(IMPORT_RX, (m, pre, q, spec) => {
    if (spec.startsWith("@/")) {
      if (resolves(spec.slice(2))) return m;
    } else if (spec.startsWith(".")) {
      if (resolves(normalize(join(dirname(fromFile), spec)))) return m;
    } else {
      const first = spec.split("/")[0];
      if (spec.startsWith("@") || isPackage(first) || !resolves(spec)) return m; // a package, or not a project path
      changes.push({ from: spec, to: "@/" + spec });
      return `${pre}${q}@/${spec}${q}`;
    }
    // unresolved relative or alias path: the one project file whose path ends with the same segments
    const rest = spec.replace(/^@\//, "").replace(/^(\.\.?\/)+/, "");
    if (!rest || rest.startsWith(".")) return m;
    const hits = files.filter((f) => EXTS.some((e) => f === rest + e || f.endsWith("/" + rest + e)));
    const uniq = [...new Set(hits.map((f) => f.replace(/(\/index)?\.(tsx?|jsx?|mts)$/, "")))];
    if (uniq.length !== 1) return m;
    changes.push({ from: spec, to: "@/" + uniq[0] });
    return `${pre}${q}@/${uniq[0]}${q}`;
  });
  return { text: out, changes };
}
