// Deterministic "add missing import" for the finish gate (BAML adoption item; night_v4 t05: `prisma` used in
// lib/route-auth.ts without an import, typecheck TS2304, the 9B ran out of time fixing it).
// For each "Cannot find name 'X'" (TS2304, TS2552) it asks TypeScript's own language service for its codefixes, the
// same quick-fix an editor offers, and applies one only when the service offers exactly ONE import fix (BAML's
// ambiguity rule: two candidate modules -> do nothing). Never touches anything but import declarations.
//   echo '{"repo": "...", "errors": [{"file","line","col","code","message"}]}' | node --experimental-strip-types importfix_cli.ts
//   -> {"fixes": [{"file", "name", "description"}], "skipped": [{"file", "name", "reason"}]}
import { createRequire } from "node:module";
import { existsSync, readFileSync, writeFileSync } from "node:fs";
import { join, resolve } from "node:path";

const chunks: Buffer[] = [];
for await (const c of process.stdin) chunks.push(c as Buffer);
const req = JSON.parse(Buffer.concat(chunks).toString("utf8"));
const repo: string = resolve(req.repo);
const out = (o: unknown) => process.stdout.write(JSON.stringify(o));

let ts: any;
try { ts = createRequire(join(repo, "package.json"))("typescript"); } catch { out({ fixes: [], skipped: [], error: "no typescript" }); process.exit(0); }

const cfgPath = join(repo, "tsconfig.json");
const cfg = ts.parseJsonConfigFileContent(ts.readConfigFile(cfgPath, ts.sys.readFile).config, ts.sys, repo);
const versions = new Map<string, number>();
const host = {
  getScriptFileNames: () => cfg.fileNames,
  getScriptVersion: (f: string) => String(versions.get(f) ?? 0),
  getScriptSnapshot: (f: string) => existsSync(f) ? ts.ScriptSnapshot.fromString(readFileSync(f, "utf8")) : undefined,
  getCurrentDirectory: () => repo,
  getCompilationSettings: () => cfg.options,
  getDefaultLibFileName: (o: any) => ts.getDefaultLibFilePath(o),
  fileExists: ts.sys.fileExists, readFile: ts.sys.readFile, readDirectory: ts.sys.readDirectory,
  directoryExists: ts.sys.directoryExists, getDirectories: ts.sys.getDirectories,
};
const ls = ts.createLanguageService(host, ts.createDocumentRegistry());
const prefs = { importModuleSpecifierPreference: "non-relative", includePackageJsonAutoImports: "auto", quotePreference: "auto" };
const fmt = ts.getDefaultFormatCodeSettings("\n");

const fixes: any[] = [], skipped: any[] = [];
const seen = new Set<string>();
const shift = new Map<string, number>();  // lines added above later errors by fixes already applied (imports are on top)
for (const e of req.errors || []) {
  if (!["TS2304", "TS2552"].includes(e.code)) continue;
  const name = (/Cannot find name '([^']+)'/.exec(e.message || "") || [])[1];
  const file = resolve(repo, e.file);
  if (!name || !existsSync(file) || seen.has(file + "\0" + name)) continue;
  seen.add(file + "\0" + name);
  const sf = ls.getProgram()?.getSourceFile(file);
  if (!sf) { skipped.push({ file: e.file, name, reason: "not in the project" }); continue; }
  const line = e.line - 1 + (shift.get(file) ?? 0);
  if (line >= sf.getLineStarts().length) { skipped.push({ file: e.file, name, reason: "position mismatch" }); continue; }
  const start = ts.getPositionOfLineAndCharacter(sf, line, e.col - 1);
  if (sf.text.slice(start, start + name.length) !== name) { skipped.push({ file: e.file, name, reason: "position mismatch" }); continue; }
  const code = Number(e.code.slice(2));
  const all = ls.getCodeFixesAtPosition(file, start, start + name.length, [code], fmt, prefs);
  const imp = all.filter((f: any) => f.fixName === "import");
  if (imp.length !== 1) { skipped.push({ file: e.file, name, reason: imp.length ? `ambiguous: ${imp.map((f: any) => f.description).join(" | ")}` : "no import fix" }); continue; }
  const changes = imp[0].changes;
  if (changes.some((c: any) => resolve(c.fileName) !== file)) { skipped.push({ file: e.file, name, reason: "fix edits another file" }); continue; }
  let text = readFileSync(file, "utf8");
  const edits = changes.flatMap((c: any) => c.textChanges).sort((a: any, b: any) => b.span.start - a.span.start);
  for (const t of edits) text = text.slice(0, t.span.start) + t.newText + text.slice(t.span.start + t.span.length);
  // the fix may only add or change import declarations: everything else must be byte-identical after re-parsing
  const body = (src: any) => src.statements.filter((s: any) => !ts.isImportDeclaration(s)).map((s: any) => s.getText(src));
  const after = ts.createSourceFile(file, text, ts.ScriptTarget.Latest, true);
  if (after.parseDiagnostics.length || JSON.stringify(body(after)) !== JSON.stringify(body(sf))) {
    skipped.push({ file: e.file, name, reason: "fix is not an import-only edit" }); continue;
  }
  writeFileSync(file, text);
  shift.set(file, (shift.get(file) ?? 0) + after.getLineStarts().length - sf.getLineStarts().length);
  versions.set(file, (versions.get(file) ?? 0) + 1);
  fixes.push({ file: e.file, name, description: imp[0].description });
}
out({ fixes, skipped });
