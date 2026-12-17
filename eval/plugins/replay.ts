// Offline replay of recorded OpenCode runs against the guardrail logic, so a fix is measured before any model runs.
//   node --experimental-strip-types eval/plugins/replay.ts [label-glob-prefix]
// For each run: a virtual copy of the fixture is updated with every completed write/edit, in order. At each failed
// edit we ask what the guardrail would have done with the file as it was at that moment.
import { readFileSync, readdirSync, existsSync } from "node:fs";
import { join } from "node:path";
import { createRequire } from "node:module";
import { fileURLToPath } from "node:url";
import * as core from "./guardrail-core.ts";

const GLUE = fileURLToPath(new URL("../..", import.meta.url));
const RUNS = join(GLUE, "eval/runs");
const FIXTURE = join(GLUE, "eval/fixture/flight-book");
const ts = createRequire(join(FIXTURE, "package.json"))("typescript");
const prefix = process.argv[2] ?? "oc-";
const files = core.trackedFiles(FIXTURE);

const stats: Record<string, number> = {};
const bump = (k: string) => (stats[k] = (stats[k] ?? 0) + 1);
const examples: Record<string, string[]> = {};
const note = (k: string, s: string) => ((examples[k] ??= []).length < 4 && examples[k].push(s));

for (const label of readdirSync(RUNS).filter((d) => d.startsWith(prefix) && !d.includes("."))) {
  for (const task of readdirSync(join(RUNS, label)).filter((d) => d.startsWith("t"))) {
    const runDir = join(RUNS, label, task, "r1");
    const ev = join(runDir, "events.jsonl");
    if (!existsSync(ev)) continue;
    const vfs = new Map<string, string | null>();
    const readSet = new Set<string>();
    const get = (p: string) => {
      if (!vfs.has(p)) vfs.set(p, existsSync(join(FIXTURE, p)) ? readFileSync(join(FIXTURE, p), "utf8") : null);
      return vfs.get(p)!;
    };
    for (const line of readFileSync(ev, "utf8").split("\n")) {
      let e: any;
      try { e = JSON.parse(line); } catch { continue; }
      const part = e.part;
      if (part?.type !== "tool") continue;
      const st = part.state ?? {};
      if (st.status !== "completed" && st.status !== "error") continue;
      const input = st.input ?? {};
      if (typeof input.path !== "string") continue;
      let p = input.path.replace(/^.*\/repo\//, "").replace(/^\.\//, "");
      const err = String(st.error ?? "");
      const tag = `${label}/${task}`;

      if (part.tool === "read" && st.status === "completed") { readSet.add(p); continue; }
      if (part.tool === "write" && st.status === "completed") {
        const before = get(p);
        bump("write.completed");
        if (/\.(tsx?|jsx?|mts)$/.test(p)) {
          const sb = core.syntaxErrors(ts, p, before ?? "").length, sa = core.syntaxErrors(ts, p, input.content ?? "").length;
          if (sa > sb) { bump("write.would_reject_syntax"); note("write.would_reject_syntax", `${tag} ${p}`); }
        }
        if (before !== null) bump("write.overwrote_existing");
        vfs.set(p, input.content ?? "");
        continue;
      }
      if (part.tool === "write" && st.status === "error") { bump("write.error"); note("write.error", `${tag} ${err.slice(0, 120)}`); continue; }
      if (part.tool !== "edit") continue;

      // path problems
      if (/File not found/.test(err)) {
        bump("edit.file_not_found");
        const fixed = core.resolveEditPath(FIXTURE, p, files, input.oldString ?? "", (f) => get(f));
        if (fixed) { bump("edit.file_not_found.rescued"); note("edit.file_not_found.rescued", `${tag} ${p} -> ${fixed}`); }
        else note("edit.file_not_found.left", `${tag} ${p}`);
        continue;
      }
      const content = get(p);
      if (content === null) { bump("edit.unknown_file_state"); continue; }
      if (st.status === "completed") {
        bump("edit.completed");
        let after = content.includes(input.oldString) ? content.replace(input.oldString, input.newString)
          : (() => { const f = core.fuzzyOldString(content, input.oldString, input.newString); return f ? content.replace(f.oldString, f.newString) : null; })();
        if (after === null) { vfs.set(p, null); bump("edit.completed.unreplayable"); continue; }
        if (input.replaceAll) after = content.split(input.oldString).join(input.newString);
        if (/\.(tsx?|jsx?|mts)$/.test(p)) {
          const sb = core.syntaxErrors(ts, p, content).length, sa = core.syntaxErrors(ts, p, after).length;
          if (sa > sb) { bump("edit.would_reject_syntax"); note("edit.would_reject_syntax", `${tag} ${p}: ${core.syntaxErrors(ts, p, after)[0]?.message}`); }
        }
        vfs.set(p, after);
        continue;
      }
      // failed edits: what would the guardrail do?
      const v = core.checkEdit(content, input.oldString ?? "", input.newString ?? "", !!input.replaceAll);
      bump(`edit.error.${v.kind}`);
      if (v.kind === "not_found") {
        bump(readSet.has(p) ? "not_found.file_was_read" : "not_found.file_never_read");
        const lines = (input.oldString ?? "").split("\n").filter((l: string) => l.trim());
        const present = lines.filter((l: string) => content.includes(l.trim())).length;
        const frac = lines.length ? present / lines.length : 0;
        bump(frac === 0 ? "not_found.lines_present_0" : frac < 0.5 ? "not_found.lines_present_lt50" : frac < 1 ? "not_found.lines_present_gte50" : "not_found.lines_present_all");
        if (process.env.REPLAY_DEBUG) console.log(`--- ${tag} ${p} read=${readSet.has(p)} present=${present}/${lines.length}\n${(input.oldString ?? "").slice(0, 300)}`);
      }
      note(`edit.error.${v.kind}`, `${tag} ${p}: ${err.slice(0, 70).replace(/\n/g, " ")}`);
      if (v.kind === "fixed") vfs.set(p, content.replace(v.fix.oldString, v.fix.newString));
    }
  }
}
console.log(JSON.stringify(stats, null, 1));
for (const [k, v] of Object.entries(examples)) console.log(`\n# ${k}\n  ` + v.join("\n  "));
