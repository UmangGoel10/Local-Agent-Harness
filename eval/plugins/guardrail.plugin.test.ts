// Integration test of the real plugin with a stub OpenCode host: hooks fire on fake tool events in a throwaway copy of
// the fixture, so every rule is exercised without a model.   node --experimental-strip-types eval/plugins/guardrail.plugin.test.ts
import assert from "node:assert/strict";
import { execFileSync } from "node:child_process";
import { existsSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { registerHooks } from "node:module";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";

const here = fileURLToPath(new URL(".", import.meta.url));
const stub = pathToFileURL(join(here, "opencode-plugin-stub.ts")).href;
registerHooks({
  resolve(spec, ctx, next) {
    return spec === "@opencode/plugin" ? { url: stub, shortCircuit: true } : next(spec, ctx);
  },
});

const box = mkdtempSync(join(process.env.TMPDIR ?? tmpdir(), "guardrail-"));
const repo = join(box, "repo");
execFileSync("cp", ["-cR", join(here, "../fixture/flight-book"), repo]);
process.env.PWD = repo;
process.env.EVAL_GUARDRAIL_LOG = join(box, "guardrail.jsonl");

const hooks: Record<string, (e: any) => Promise<void>> = {};
const plugin = (await import("./guardrail.ts")).default as any;
await plugin.setup({ tool: { hook: async (name: string, cb: any) => { hooks[name] = cb; } } });

let n = 0;
async function call(tool: string, input: any, run?: (e: any) => any) {
  const e: any = { tool, input, id: `c${++n}` };
  try {
    await hooks["execute.before"](e);
  } catch (err: any) {
    const after = { ...e, status: "error", error: { message: err.message } };
    await hooks["execute.after"](after);
    return { refused: true, message: err.message as string, event: e };
  }
  let result: any = { output: "ok" };
  try {
    result = run ? run(e) : result;
  } catch (err: any) {
    await hooks["execute.after"]({ ...e, status: "error", error: { message: err.message } });
    return { refused: false, failed: true, message: err.message as string, event: e };
  }
  const after: any = { ...e, status: "completed", result };
  await hooks["execute.after"](after);
  return { refused: false, event: e, result: after.result };
}
const applyEdit = (e: any) => {
  const p = join(repo, e.input.path);
  const c = readFileSync(p, "utf8");
  if (!c.includes(e.input.oldString)) throw new Error(`Could not find oldString in ${e.input.path}.`);
  writeFileSync(p, c.replace(e.input.oldString, () => e.input.newString));
  return { output: "Edit applied" };
};
const applyWrite = (e: any) => { writeFileSync(join(repo, e.input.path), e.input.content); return { output: "Wrote file" }; };

try {
  // reroute: read with a glob
  let r = await call("read", { path: "app/api/**/route.ts" });
  assert.equal(r.event.tool, "glob");
  assert.deepEqual(r.event.input, { pattern: "app/api/**/route.ts" });

  // path: missing -> unique tracked file
  r = await call("read", { path: "route-auth.ts" });
  assert.equal(r.event.input.path, "lib/route-auth.ts");

  // path: written from the filesystem root -> repo-relative (OpenCode would refuse it as an external directory)
  r = await call("read", { path: "/lib/route-auth.ts" });
  assert.equal(r.event.input.path, "lib/route-auth.ts");
  r = await call("grep", { pattern: "ADMIN", path: "/lib" });
  assert.equal(r.event.input.path, "lib");

  // edit of an unread file with invented text -> refused with the file shown
  r = await call("edit", { path: "middleware.ts", oldString: "if (user.isAdmin) { allow(); }", newString: "x" }, applyEdit);
  assert.ok(r.refused && r.message.includes("you have not read this file") && r.message.includes("1: "), r.message);
  // ... the identical call again -> repeat refusal
  r = await call("edit", { path: "middleware.ts", oldString: "if (user.isAdmin) { allow(); }", newString: "x" }, applyEdit);
  assert.ok(r.refused && r.message.startsWith("You already made exactly this edit call"), r.message);

  // indentation slip on a file that was (auto)read -> fixed and applied
  const mw = readFileSync(join(repo, "middleware.ts"), "utf8");
  const line = mw.split("\n").find((l) => /^\s{2,}\S/.test(l) && mw.split(l).length === 2)!;
  r = await call("edit", { path: "middleware.ts", oldString: line.trim(), newString: line.trim() + " // checked" }, applyEdit);
  assert.ok(!r.refused && !r.failed, r.message);
  assert.ok(readFileSync(join(repo, "middleware.ts"), "utf8").includes(line + " // checked"));

  // syntax gate: an edit that unbalances braces is refused and nothing is written
  const before = readFileSync(join(repo, "middleware.ts"), "utf8");
  r = await call("edit", { path: "middleware.ts", oldString: line + " // checked", newString: line + " // checked\n}}" }, applyEdit);
  assert.ok(r.refused && r.message.startsWith("Change refused, nothing was written"), r.message);
  assert.equal(readFileSync(join(repo, "middleware.ts"), "utf8"), before);

  // ambiguous -> refused with line numbers (a file the agent wrote, with a repeated line)
  await call("write", { path: "lib/dup.ts", content: "export function a() {\n  return 1;\n}\nexport function b() {\n  return 1;\n}\n" }, applyWrite);
  r = await call("edit", { path: "lib/dup.ts", oldString: "  return 1;", newString: "  return 2;" }, applyEdit);
  assert.ok(r.refused && r.message.includes("matches 2 places in lib/dup.ts (lines 2, 5)"), r.message);

  // indentation slip across several lines -> repaired (fuzzy) and applied with the file's indentation
  r = await call("edit", { path: "lib/dup.ts", oldString: "export function b() {\nreturn 1;\n}", newString: "export function b() {\nreturn 3;\n}" }, applyEdit);
  assert.ok(!r.refused && !r.failed, r.message);
  assert.ok(readFileSync(join(repo, "lib/dup.ts"), "utf8").includes("export function b() {\n  return 3;\n}"));

  // oldString stops mid-statement: dangling old lines that newString re-implements are included (extend)
  await call("write", { path: "lib/upd.ts", content: "export async function upd(db: any, id: string) {\n  const x = await db.update({\n    where: { id },\n    data: {},\n  });\n  return x;\n}\n" }, applyWrite);
  r = await call("edit", { path: "lib/upd.ts", oldString: "export async function upd(db: any, id: string) {\n  const x = await db.update({",
    newString: "export async function upd(db: any, id: string) {\n  const y = await db.update({\n    where: { id },\n    data: {},\n  });\n  return y;\n}" }, applyEdit);
  assert.ok(!r.refused && !r.failed, r.message);
  assert.ok(JSON.stringify(r.result).includes("stopped mid-statement"), JSON.stringify(r.result));
  assert.equal(readFileSync(join(repo, "lib/upd.ts"), "utf8"), "export async function upd(db: any, id: string) {\n  const y = await db.update({\n    where: { id },\n    data: {},\n  });\n  return y;\n}\n");
  // ... but when newString does not re-implement them, refuse and name the old lines to include
  await call("write", { path: "lib/upd2.ts", content: "export async function upd(db: any, id: string) {\n  const x = await db.update({\n    where: { id },\n    data: {},\n  });\n  return x;\n}\n" }, applyWrite);
  r = await call("edit", { path: "lib/upd2.ts", oldString: "export async function upd(db: any, id: string) {\n  const x = await db.update({", newString: "export async function upd(db: any, id: string) {\n  // TODO" }, applyEdit);
  assert.ok(r.refused && r.message.includes("continues over old lines 3-"), r.message);
  // grammar error the parser alone misses: export inside a block
  r = await call("write", { path: "lib/exp.ts", content: "if (process.env.X) {\n  export default 1;\n}\n" }, applyWrite);
  assert.ok(r.refused && r.message.includes("top level"), r.message);

  // import path repair: bare project path -> @/ alias
  r = await call("write", { path: "lib/uses-auth.ts", content: "import { auth } from 'lib/auth';\nimport { NextResponse } from 'next/server';\nexport const a = auth;\nexport const n = NextResponse;\n" }, applyWrite);
  assert.ok(!r.refused, r.message);
  assert.ok(readFileSync(join(repo, "lib/uses-auth.ts"), "utf8").startsWith("import { auth } from '@/lib/auth';\nimport { NextResponse } from 'next/server';"));
  assert.ok(JSON.stringify(r.result).includes("Fixed import path"), JSON.stringify(r.result));

  // overwrite of an unread existing file -> refused; after reading -> allowed
  r = await call("write", { path: "next.config.ts", content: "export const x = 1;\n" }, applyWrite);
  assert.ok(r.refused && r.message.includes("you have not read it"), r.message);
  await call("read", { path: "next.config.ts" });
  r = await call("write", { path: "next.config.ts", content: "export const x = 1;\n" }, applyWrite);
  assert.ok(!r.refused, r.message);

  // a file shown with cat counts as read, so it may then be overwritten
  r = await call("write", { path: "postcss.config.mjs", content: "export default {};\n" }, applyWrite);
  assert.ok(r.refused, "unread overwrite must be refused");
  await call("shell", { command: "cat postcss.config.mjs | head -20" });
  r = await call("write", { path: "postcss.config.mjs", content: "export default { plugins: {} };\n" }, applyWrite);
  assert.ok(!r.refused, r.message);

  // shell: watch mode rewritten, interactive prisma refused
  r = await call("shell", { command: "npx vitest tests/a.test.ts" });
  assert.equal(r.event.input.command, "npx vitest run tests/a.test.ts");
  r = await call("shell", { command: "npm test" });
  assert.equal(r.event.input.command, "npm test");
  r = await call("shell", { command: "npx vitest run" });
  assert.equal(r.event.input.command, "npx vitest run");
  r = await call("shell", { command: "npx prisma migrate dev --name add_booking" });
  assert.ok(r.refused && r.message.includes("prisma db push"), r.message);

  // new file via edit with empty oldString -> write
  r = await call("edit", { path: "lib/new-helper.ts", oldString: "", newString: "export const y = 2;\n" }, applyWrite);
  assert.equal(r.event.tool, "write");
  assert.ok(existsSync(join(repo, "lib/new-helper.ts")));

  // write with a syntax error -> refused
  r = await call("write", { path: "lib/broken.ts", content: "export function f( {\n" }, applyWrite);
  assert.ok(r.refused && !existsSync(join(repo, "lib/broken.ts")), r.message);

  // loop: the same read three times in a row
  await call("read", { path: "package.json" });
  await call("read", { path: "package.json" });
  r = await call("read", { path: "package.json" });
  assert.ok(r.refused && r.message.includes("twice in a row"), r.message);

  // bracket-repair: a newString short of a closing brace is fixed and applied, not refused
  await call("write", { path: "lib/br.ts", content: "export function f(x: number) {\n  if (x > 1) {\n    return 1;\n  }\n  return 0;\n}\n" }, applyWrite);
  r = await call("edit", { path: "lib/br.ts", oldString: "  if (x > 1) {\n    return 1;\n  }", newString: "  if (x > 2) {\n    return 2;" }, applyEdit);
  assert.ok(!r.refused && JSON.stringify(r.result).includes("was missing `}`"), r.message ?? JSON.stringify(r.result));
  assert.ok(readFileSync(join(repo, "lib/br.ts"), "utf8").includes("    return 2;\n  }\n  return 0;"));
  r = await call("write", { path: "lib/br2.ts", content: "export function g() {\n  return [1, 2].map((n) => n * 2);\n" }, applyWrite);
  assert.ok(!r.refused && readFileSync(join(repo, "lib/br2.ts"), "utf8").trimEnd().endsWith("}"), r.message ?? "");

  // miss-again: from the second oldString miss in a row on a read file, the closest lines are shown
  await call("read", { path: "lib/route-auth.ts" });
  r = await call("edit", { path: "lib/route-auth.ts", oldString: "const totallyInvented = 1;", newString: "x" }, applyEdit);
  assert.ok(!r.refused && r.failed, "first miss is the tool's own error");
  r = await call("edit", { path: "lib/route-auth.ts", oldString: "const totallyInvented = 2;", newString: "x" }, applyEdit);
  assert.ok(r.refused && r.message.includes("miss 2 in a row") && /\n\s*\d+: /.test(r.message), r.message.slice(0, 300));
  await call("read", { path: "lib/route-auth.ts" });  // a read resets the count
  r = await call("edit", { path: "lib/route-auth.ts", oldString: "const totallyInvented = 3;", newString: "x" }, applyEdit);
  assert.ok(!r.refused && r.failed, "after a re-read the next miss is again the tool's own error");

  // prisma: an invalid schema change is refused before it is written (and its identical retry is a repeat);
  // a valid one regenerates the client
  const schema = readFileSync(join(repo, "prisma/schema.prisma"), "utf8");
  await call("read", { path: "prisma/schema.prisma" });
  const anchor = schema.split("\n").find((l) => l.startsWith("model "))!;
  r = await call("edit", { path: "prisma/schema.prisma", oldString: anchor, newString: anchor + "\n  broken Field @@nope" }, applyEdit);
  assert.ok(r.refused && r.message.includes("would not validate") && r.message.includes("prisma/schema.prisma"), r.message);
  assert.equal(readFileSync(join(repo, "prisma/schema.prisma"), "utf8"), schema);
  r = await call("edit", { path: "prisma/schema.prisma", oldString: anchor, newString: anchor + "\n  broken Field @@nope" }, applyEdit);
  assert.ok(r.refused && r.message.startsWith("You already made exactly"), r.message);
  // a duplicate enum value (night_v4 t01: 'ADMIN' -> 'AIRPORT_MANAGER') is refused the same way
  const enumLine = schema.split("\n").find((l) => /^\s+ADMIN\s*$/.test(l));
  if (enumLine) {
    r = await call("edit", { path: "prisma/schema.prisma", oldString: enumLine, newString: enumLine.replace("ADMIN", "AIRPORT_MANAGER") }, applyEdit);
    assert.ok(r.refused && r.message.includes("would not validate"), r.message);
    assert.equal(readFileSync(join(repo, "prisma/schema.prisma"), "utf8"), schema);
  }
  // a half-added relation (night_v4 t06) is written with a note, not refused; adding the other side validates
  const userLine = schema.split("\n").find((l) => /^model User \{/.test(l));
  if (userLine) {
    r = await call("edit", { path: "prisma/schema.prisma", oldString: userLine, newString: userLine + "\n  bookings Booking[]" }, applyEdit);
    assert.ok(!r.refused && JSON.stringify(r.result).includes("does not validate yet"), JSON.stringify(r).slice(0, 400));
    r = await call("edit", { path: "prisma/schema.prisma", oldString: userLine, newString: "model Booking {\n  id String @id @default(cuid())\n  userId String\n  user User @relation(fields: [userId], references: [id])\n}\n\n" + userLine }, applyEdit);
    assert.ok(!r.refused && JSON.stringify(r.result).includes("Prisma client was regenerated"), JSON.stringify(r).slice(0, 400));
  }
  r = await call("edit", { path: "prisma/schema.prisma", oldString: anchor, newString: anchor + "\n  nickname String?" }, applyEdit);
  assert.ok(JSON.stringify(r.result).includes("Prisma client was regenerated"), JSON.stringify(r.result).slice(0, 400));

  // night_v4 t06 (Qwen3): read 20 of 151 lines, then wrote only `model Booking` over the schema. Both rules refuse it now:
  // the partial read (Hermes's write_file has the same rule), then, once read in full, the removed models.
  const numbered = (t: string, a: number, b: number) => t.split("\n").slice(a - 1, b).map((l, i) => `${a + i}: ${l}`).join("\n");
  const cur = readFileSync(join(repo, "prisma/schema.prisma"), "utf8");
  await call("read", { path: "prisma/schema.prisma", limit: 20 }, () => ({ output: numbered(cur, 1, 20) + "\n[Output truncated. Continue reading with offset: 21]" }));
  const onlyBooking = "model Booking {\n  id String @id\n  userId String\n  user User @relation(fields: [userId], references: [id])\n}\n";
  r = await call("write", { path: "prisma/schema.prisma", content: onlyBooking }, applyWrite);
  assert.ok(r.refused && r.message.includes("read only lines 1-20") && r.message.includes("offset: 21"), r.message);
  await call("read", { path: "prisma/schema.prisma", offset: 21 }, () => ({ output: numbered(cur, 21, 100000) }));
  r = await call("write", { path: "prisma/schema.prisma", content: onlyBooking }, applyWrite);
  assert.ok(r.refused && r.message.includes("it would remove") && r.message.includes("model User"), r.message);
  assert.equal(readFileSync(join(repo, "prisma/schema.prisma"), "utf8"), cur);
  // a full read in one page then a complete write is allowed (and validates)
  await call("read", { path: "prisma/schema.prisma" }, () => ({ output: numbered(cur, 1, 100000) }));
  r = await call("write", { path: "prisma/schema.prisma", content: cur + "\nenum Extra {\n  A\n}\n" }, applyWrite);
  assert.ok(!r.refused, r.message);

  // night_v4 t06 (oc-q9b): "@/lib/prisma" does not exist in this project. The write goes through, with a note at once
  r = await call("write", { path: "lib/booking-helper.ts", content: "import { prisma } from '@/lib/prisma';\nimport { NextResponse } from 'next/server';\nexport async function POST() { return NextResponse.json({ n: await prisma.flight.count() }); }\n" }, applyWrite);
  assert.ok(!r.refused && JSON.stringify(r.result ?? {}).includes("imports '@/lib/prisma', which this project does not have"), String(r.message ?? JSON.stringify(r)).slice(0, 400));
  r = await call("write", { path: "lib/booking-helper.ts", content: "import { NextResponse } from 'next/server';\nexport async function POST() { return NextResponse.json({}); }\n" }, applyWrite);
  assert.ok(!JSON.stringify(r.result ?? {}).includes("does not have"), JSON.stringify(r.result));
  // night_v4 t06 (Qwen3): a used field replaced while meaning to add one is written (it validates), with a note
  const sch = readFileSync(join(repo, "prisma/schema.prisma"), "utf8");
  const dm = sch.split("\n").find((l) => /^\s+durationMins\s/.test(l))!;
  await call("read", { path: "prisma/schema.prisma" });
  r = await call("edit", { path: "prisma/schema.prisma", oldString: dm, newString: "  capacity      Int?" }, applyEdit);
  assert.ok(!r.refused && JSON.stringify(r.result).includes("removed Flight.durationMins") && JSON.stringify(r.result).includes("app/api/admin/flights/route.ts"), JSON.stringify(r).slice(0, 600));
  // night_v4 t06 (oc-q9b, 06:35): a field this session added and then removed is not "still used" (it is not in HEAD),
  // and "/bookings" URLs are not uses. No note.
  const air = readFileSync(join(repo, "prisma/schema.prisma"), "utf8").split("\n").find((l) => /^model Airline \{/.test(l))!;
  r = await call("edit", { path: "prisma/schema.prisma", oldString: air, newString: air + "\n  bookingsNote  String?" }, applyEdit);
  assert.ok(!r.refused, r.message);
  r = await call("edit", { path: "prisma/schema.prisma", oldString: air + "\n  bookingsNote  String?", newString: air }, applyEdit);
  assert.ok(!r.refused && !JSON.stringify(r.result).includes("removed Airline"), JSON.stringify(r.result).slice(0, 400));

  const logged = readFileSync(process.env.EVAL_GUARDRAIL_LOG!, "utf8").trim().split("\n").map((l) => JSON.parse(l).kind);
  console.log("interventions:", logged.join(" "));
  for (const k of ["reroute", "path", "autoread", "repeat", "syntax", "ambiguous", "fuzzy", "overwrite", "loop", "prisma", "shell", "shell-rewrite", "extend", "import-fix", "miss-again", "bracket-repair", "import-unresolved", "prisma-field-removed"]) assert.ok(logged.includes(k), `rule ${k} did not fire`);
  console.log("guardrail plugin: all integration tests passed");
} finally {
  rmSync(box, { recursive: true, force: true });
}
