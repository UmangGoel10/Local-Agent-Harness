// The OpenCode guardrail's deterministic bracket repair, for the Hermes plugin (same code, so both harnesses get the
// same fix). Reads {repo, fileName, content, oldString, newString} as JSON on stdin; prints JSON:
//   {"status":"ok"}                    the edit leaves no new syntax error (or the file type is not checked)
//   {"status":"repaired", newString, added, removed, where}
//   {"status":"broken"}                 new syntax error, no unambiguous bracket fix
//   {"status":"skip"}                   oldString does not occur exactly once (left to Hermes's own matching)
//   node --experimental-strip-types eval/plugins/repair_cli.ts < request.json
import { createRequire } from "node:module";
import { join } from "node:path";
import { fixImports, importInsertion, importSpecs, repairBrackets, syntaxErrors, trackedFiles, unresolvedImports } from "./guardrail-core.ts";
import { existsSync, statSync } from "node:fs";

const chunks: Buffer[] = [];
for await (const c of process.stdin) chunks.push(c as Buffer);
const req = JSON.parse(Buffer.concat(chunks).toString("utf8"));
const out = (o: unknown) => process.stdout.write(JSON.stringify(o));

if (!/\.(ts|tsx|js|jsx|mts|cts|mjs|cjs)$/.test(req.fileName)) { out({ status: "ok" }); process.exit(0); }
let ts: any;
try { ts = createRequire(join(req.repo, "package.json"))("typescript"); } catch { out({ status: "ok" }); process.exit(0); }

const content: string = req.content, oldString: string = req.oldString, newString: string = req.newString;
if (req.op === "import-paths") {  // fixImports + unresolvedImports, the OpenCode plugin's import-path step
  const isFile = (x: string) => { try { return statSync(join(req.repo, x)).isFile(); } catch { return false; } };
  const fx = fixImports(req.fileName, req.text, isFile, (n: string) => existsSync(join(req.repo, "node_modules", n)), trackedFiles(req.repo));
  out({ status: "ok", text: fx.text, changes: fx.changes, unresolved: unresolvedImports(ts, req.repo, req.fileName, fx.text, importSpecs(ts, req.oldText ?? "")) });
  process.exit(0);
}
if (req.op === "import-insert") {  // imports sent with an empty old_string -> anchored after the file's last import
  const ins = importInsertion(ts, req.fileName, content, newString);
  out(ins ? { status: "repaired", ...ins } : { status: "skip" });
  process.exit(0);
}
const start = content.indexOf(oldString);
if (start < 0 || content.indexOf(oldString, start + 1) >= 0) { out({ status: "skip" }); process.exit(0); }
const end = start + oldString.length;
const base = syntaxErrors(ts, req.fileName, content).length;
if (syntaxErrors(ts, req.fileName, content.slice(0, start) + newString + content.slice(end)).length <= base) {
  out({ status: "ok" });
} else {
  const fix = repairBrackets(ts, req.fileName, content, start, end, newString, base);
  out(fix ? { status: "repaired", ...fix } : { status: "broken" });
}
