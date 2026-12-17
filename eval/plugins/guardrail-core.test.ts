// node --experimental-strip-types eval/plugins/guardrail-core.test.ts
import assert from "node:assert/strict";
import { createRequire } from "node:module";
import { fileURLToPath } from "node:url";
import { carryBoundary, checkEdit, keepContext, prismaRemoved, prismaFieldsRemoved, unresolvedImports, excerpt, importInsertion, isImportBlock, repairBrackets, fixImports, fuzzyOldString, levenshtein, parseTsc, resolveEditPath, resolvePath, rootRelative, stripLinePrefixes, syntaxErrors } from "./guardrail-core.ts";
const ts = createRequire(fileURLToPath(new URL("../fixture/flight-book/package.json", import.meta.url)))("typescript");

const file = [
  "export async function middleware(request: NextRequest) {",
  "  const { pathname } = request.nextUrl;",
  "",
  "  const isAirportManager = role === 'AIRPORT_MANAGER';",
  "  if (isAdminPath && !isAirportManager) {",
  "    return NextResponse.json({ error: 'Forbidden' }, { status: 403 });",
  "  }",
  "}",
].join("\n");

// exact match -> no fix needed
assert.equal(fuzzyOldString(file, "const isAirportManager = role === 'AIRPORT_MANAGER';", "x"), null);
// wrong indentation (model dropped the two leading spaces) -> fixed and newString re-indented
let f = fuzzyOldString(file, "const isAirportManager = role === 'AIRPORT_MANAGER';\nif (isAdminPath && !isAirportManager) {",
  "const isAdmin = role === 'AIRPORT_MANAGER' || role === 'ADMIN';\nif (isAdminPath && !isAdmin) {")!;
assert.equal(f.method, "indent");
assert.ok(file.includes(f.oldString));
assert.ok(f.newString.startsWith("  const isAdmin"));
// indentation wrong on some lines only -> per-line correction
f = fuzzyOldString("function b() {\n  return 1;\n}\n", "function b() {\nreturn 1;\n}", "function b() {\nreturn 3;\n}")!;
assert.equal(f.newString, "function b() {\n  return 3;\n}");
// uniform dedent with an inserted line -> inserted line follows its neighbours
f = fuzzyOldString("    if (a) {\n      go();\n    }\n", "if (a) {\n  go();\n}", "if (a) {\n  log();\n  go();\n}")!;
assert.equal(f.newString, "    if (a) {\n      log();\n      go();\n    }");
// small hallucinated difference (double quotes) -> similar match
f = fuzzyOldString(file, '  const isAirportManager = role === "AIRPORT_MANAGER";', "  const x = 1;")!;
assert.equal(f.method, "similar");
assert.equal(f.oldString, "  const isAirportManager = role === 'AIRPORT_MANAGER';");
// completely invented text -> no fix (tool still reports the error)
assert.equal(fuzzyOldString(file, "if (user.role === 'ADMIN') { allow(); }", "x"), null);
// ambiguous duplicate lines -> no fix
assert.equal(fuzzyOldString("  }\n  a();\n  }\n  a();", "}\na();", "x"), null);

// path resolution
const files = ["middleware.ts", "lib/route-auth.ts", "lib/auth.ts", "app/api/admin/flights/route.ts", "app/api/flights/search/route.ts"];
assert.equal(resolvePath("/nonexistent-root", "src/middleware.ts", files), "middleware.ts");
// rootRelative: "/x" meant as repo-relative, only when it exists in the repo and not on the filesystem
{
  const fx = fileURLToPath(new URL("../fixture/flight-book", import.meta.url));
  assert.equal(rootRelative(fx, "/middleware.ts"), "middleware.ts");
  assert.equal(rootRelative(fx, "/lib/route-auth.ts"), "lib/route-auth.ts");
  assert.equal(rootRelative(fx, "/app"), "app");
  assert.equal(rootRelative(fx, "/no/such/file.ts"), null);
  assert.equal(rootRelative(fx, "/etc/hosts"), null);              // exists on the filesystem: not ours to touch
  assert.equal(rootRelative(fx, fx + "/middleware.ts"), null);     // already inside the repo
  assert.equal(rootRelative(fx, "middleware.ts"), null);           // relative already
  assert.equal(rootRelative(fx, "/lib/prisma.ts"), "lib/prisma.ts");       // new file, its folder is the repo's (t05)
  assert.equal(rootRelative(fx, "/lib/db/client.ts"), "lib/db/client.ts"); // new folder under a repo folder
  assert.equal(rootRelative(fx, "/tmp/new.ts"), null);                     // /tmp exists on the filesystem
  assert.equal(rootRelative(fx, "/usr/new.ts"), null);
  assert.equal(rootRelative(fx, "/new.ts"), null);                         // top-level new file: ambiguous, left alone
}

assert.equal(resolvePath("/nonexistent-root", "route-auth.ts", files), "lib/route-auth.ts");
assert.equal(resolvePath("/nonexistent-root", "route.ts", files), null); // ambiguous
assert.equal(resolvePath("/nonexistent-root", "admin/flights/route.ts", files), "app/api/admin/flights/route.ts");

assert.equal(levenshtein("kitten", "sitting"), 3);
assert.equal(parseTsc("a.ts(1,2): error TS2304: Cannot find name 'x'.\nfoo\nb.ts(3,4): error TS2307: x").length, 2);

// fix 1: an edit to a missing path is redirected only to a candidate that contains oldString
const vfs: Record<string, string> = { "app/api/a/route.ts": "export const a = 1;\n", "app/api/b/route.ts": "export const b = 2;\n" };
const rd = (f: string) => vfs[f] ?? null;
const rfiles = Object.keys(vfs);
assert.equal(resolveEditPath("/nonexistent-root", "route.ts", rfiles, "export const b = 2;", rd), "app/api/b/route.ts");
assert.equal(resolveEditPath("/nonexistent-root", "route.ts", rfiles, "export const c = 3;", rd), null); // new content: no redirect
assert.equal(resolveEditPath("/nonexistent-root", "lib/new-file.ts", rfiles, "", rd), null);

// line-number prefixes copied from read output
assert.equal(stripLinePrefixes("12: const a = 1;\n13:   b();"), "const a = 1;\n  b();");
assert.equal(stripLinePrefixes("const a = 1;"), null);
assert.equal(stripLinePrefixes("const o = {\n  1: 'a',\n};"), null); // indented numeric keys are code, not prefixes
assert.equal(stripLinePrefixes("<Link\n120:   href={x}\n121: >"), "<Link\n  href={x}\n>"); // prefix on most lines
// a dropped blank line
const gap = "import a from 'a';\nimport b from 'b';\n\n\nconst p = new P();\n";
f = fuzzyOldString(gap, "import b from 'b';\n\nconst p = new P();", "import b from 'b';\nconst p = q;")!;
assert.equal(f.method, "blank-lines");
assert.equal(f.oldString, "import b from 'b';\n\n\nconst p = new P();");
f = fuzzyOldString(file, "4:   const isAirportManager = role === 'AIRPORT_MANAGER';", "4:   const x = 1;")!;
assert.equal(f.method, "prefix");
assert.equal(f.newString, "  const x = 1;");

// checkEdit classification
assert.equal(checkEdit(file, "a", "a").kind, "identical");
assert.deepEqual(checkEdit("x\ny\nx\n", "x", "z"), { kind: "ambiguous", lines: [1, 3] });
assert.equal(checkEdit("x\ny\nx\n", "x", "z", true).kind, "ok");
assert.equal(checkEdit(file, "nothing like this at all here", "q").kind, "not_found");
assert.equal(checkEdit(file, "if (old) { thing(); }", "  return NextResponse.json({ error: 'Forbidden' }, { status: 403 });").kind, "already_applied");
const ok = checkEdit(file, "role === 'AIRPORT_MANAGER'", "role === 'ADMIN'");
assert.ok(ok.kind === "ok" && ok.after.includes("role === 'ADMIN'"));
// replacement text with $ patterns is inserted literally
const dollar = checkEdit("a = 1", "1", "'$&$1'");
assert.ok(dollar.kind === "ok" && dollar.after === "a = '$&$1'");

// syntax gate
assert.equal(syntaxErrors(ts, "a.ts", file).length, 0);
assert.ok(syntaxErrors(ts, "a.ts", file + "\n}").length > 0);
assert.ok(syntaxErrors(ts, "a.tsx", "export const A = () => <div>{x</div>;").length > 0);
assert.equal(syntaxErrors(ts, "a.tsx", "export const A = () => <div>{x}</div>;").length, 0);
assert.ok(excerpt("a\nb\nc\nd", 2, 1).includes(">2: b"));
// import paths
const proj = new Set(["lib/prisma.ts", "lib/auth.ts", "components/Navbar.tsx", "app/api/x/route.ts"]);
const ex = (r: string) => proj.has(r);
const pkg = (n: string) => ["next", "react", "zod"].includes(n);
let fi = fixImports("app/api/x/route.ts", "import prisma from 'lib/prisma';\nimport { NextResponse } from 'next/server';\nimport z from 'zod';", ex, pkg, [...proj]);
assert.deepEqual(fi.changes, [{ from: "lib/prisma", to: "@/lib/prisma" }]);
assert.ok(fi.text.startsWith("import prisma from '@/lib/prisma';"));
fi = fixImports("app/api/x/route.ts", 'import { auth } from "../../lib/auth";\nimport N from "../../../components/Navbar";', ex, pkg, [...proj]);
assert.deepEqual(fi.changes, [{ from: "../../lib/auth", to: "@/lib/auth" }]); // wrong depth (app/lib/auth) -> fixed; ../../../components/Navbar resolves -> kept
fi = fixImports("app/api/x/route.ts", "import a from '@/lib/prisma';\nimport b from './helper';\nconst m = await import('lib/auth');", ex, pkg, [...proj]);
assert.deepEqual(fi.changes, [{ from: "lib/auth", to: "@/lib/auth" }]); // './helper' unknown -> left alone

// night_v4 t06 (OpenCode 9B): oldString invented "model Flight {" after User; the file has "model Session {" there.
// The window scored 0.934 and the edit would have renamed Session -> Flight. Every line must now be >= 0.8 alike.
{
  const schema = "model User {\n  id            String       @id\n  sessions      Session[]\n  accounts      Account[]\n  bookings      Booking[]\n\n  @@unique([email])\n  @@map(\"user\")\n}\n\nmodel Session {\n  id        String   @id\n}\n\nmodel Flight {\n  id String @id\n}\n";
  const old = "  sessions      Session[]\n  accounts      Account[]\n  bookings      Booking[]\n\n  @@unique([email])\n  @@map(\"user\")\n}\n\nmodel Flight {";
  const nw = "  sessions      Session[]\n  accounts      Account[]\n\n  @@unique([email])\n  @@map(\"user\")\n}\n\nmodel Flight {";
  assert.equal(fuzzyOldString(schema, old, nw), null);
  assert.equal(checkEdit(schema, old, nw).kind, "not_found");
}
// a near-miss context line is written as the file has it; the line the model changes takes its newString
{
  const file = "function f(a, b) {\n  const total = a + b;\n  const tax = total * 0.18;\n  return total + tax;\n}\n";
  const old = "  const total = a - b;\n  const tax = total * 0.18;\n  return total + tax;";
  const nw = "  const total = a - b;\n  const tax = Math.round(total * 0.18);\n  return total + tax;";
  const f = fuzzyOldString(file, old, nw)!;
  assert.equal(f.method, "similar");
  assert.equal(f.newString, "  const total = a + b;\n  const tax = Math.round(total * 0.18);\n  return total + tax;");
  // keepContext leaves changed lines and exact context alone
  assert.equal(keepContext(["x = 1", "y = 2"], ["x = 1", "y = 2"], "x = 1\ny = 3"), "x = 1\ny = 3");
}
// prismaRemoved: night_v4 t06 Qwen3 wrote only `model Booking` over the schema
assert.deepEqual(prismaRemoved("model User {\n}\nenum Role {\n  A\n}\n", "model Booking {\n}\n"), ["enum Role", "model User"]);
assert.deepEqual(prismaRemoved("model User {\n}\n", "model User {\n  b Booking[]\n}\nmodel Booking {\n}\n"), []);
// unresolvedImports: only new imports that TypeScript cannot resolve (night_v4 t06)
{
  const root = fileURLToPath(new URL("../fixture/flight-book", import.meta.url));
  const text = "import { prisma } from '@/lib/prisma';\nimport { auth } from '@/lib/auth';\nimport x from 'not-a-package';\nimport './globals.css';\nimport { NextResponse } from 'next/server';\n";
  assert.deepEqual(unresolvedImports(ts, root, "app/api/bookings/route.ts", text), ["@/lib/prisma", "not-a-package"]);
  assert.deepEqual(unresolvedImports(ts, root, "app/api/bookings/route.ts", text, ["@/lib/prisma"]), ["not-a-package"]);
  assert.deepEqual(unresolvedImports(ts, root, "notes.md", text), []);
}
assert.deepEqual(prismaFieldsRemoved("model F {\n  a Int\n  b Int\n}\n", "model F {\n  a Int\n  c Int\n}\n"), ["F.b"]);
console.log("guardrail-core: all tests passed");

// carryBoundary: the fuzzy window starts with closers the model left out ("} catch {" for "catch {")
{
  const want = ["  catch {", "    return NextResponse.next();", "  }"];
  const win = ["  } catch {", "    return NextResponse.next();", "  }"];
  assert.equal(carryBoundary(want, win, "  catch {\n    return deny();\n  }"), "  } catch {\n    return deny();\n  }");
  // newString that does not keep the same first line is left alone
  assert.equal(carryBoundary(want, win, "  // rewritten\n  }"), "  // rewritten\n  }");
  // suffix closers on the last line ("})" for "}")
  assert.equal(carryBoundary(["  foo(() => {", "    a();", "  }"], ["  foo(() => {", "    a();", "  });"], "  foo(() => {\n    b();\n  }"), "  foo(() => {\n    b();\n  });");
  // through checkEdit: the t02 case now parses
  const mw = "export async function m() {\n  let role = null;\n  try {\n    role = await getRole();\n  } catch {\n    return NextResponse.next();\n  }\n  return role;\n}\n";
  const c = checkEdit(mw, "  catch {\n    return NextResponse.next();\n  }", "  catch {\n    return NextResponse.json({ error: 'x' }, { status: 503 });\n  }");
  assert.equal(c.kind, "fixed");
  assert.ok(c.kind === "fixed" && c.after.includes("  } catch {\n    return NextResponse.json"), c.kind === "fixed" ? c.after : "");
  assert.equal(syntaxErrors(ts, "m.ts", c.kind === "fixed" ? c.after : "").length, 0);
}
console.log("guardrail-core: carryBoundary tests passed");

// repairBrackets: unambiguous bracket fixes that the parser confirms; everything else is left to the syntax gate
{
  const f = "export function a(x: number) {\n  if (x > 1) {\n    return 1;\n  }\n  return 0;\n}\n";
  const at = (old: string) => [f.indexOf(old), f.indexOf(old) + old.length] as const;
  const base = syntaxErrors(ts, "a.ts", f).length;
  // a missing closing brace at the end of the new block
  let [s0, e0] = at("  if (x > 1) {\n    return 1;\n  }");
  let fix = repairBrackets(ts, "a.ts", f, s0, e0, "  if (x > 2) {\n    return 2;", base);
  assert.ok(fix && fix.added === "}" && syntaxErrors(ts, "a.ts", f.slice(0, s0) + fix.newString + f.slice(e0)).length === 0, JSON.stringify(fix));
  // a missing closing paren
  [s0, e0] = at("    return 1;");
  fix = repairBrackets(ts, "a.ts", f, s0, e0, "    return Math.max(x, 1;", base);
  assert.ok(fix && fix.added === ")", JSON.stringify(fix));
  // an extra closer at the end
  fix = repairBrackets(ts, "a.ts", f, s0, e0, "    return 1; }", base);
  assert.ok(fix && fix.removed === "}", JSON.stringify(fix));
  // a dropped leading closer (t02: "} catch {" written as "catch {")
  const g = "async function m() {\n  try {\n    await r();\n  } catch {\n    return 1;\n  }\n  return 2;\n}\n";
  const o = "  } catch {\n    return 1;\n  }";
  const s1 = g.indexOf(o);
  fix = repairBrackets(ts, "m.ts", g, s1, s1 + o.length, "  catch {\n    return 3;\n  }", 0);
  assert.ok(fix && fix.where === "start" && fix.newString.startsWith("  } catch {"), JSON.stringify(fix));
  // balanced but broken in another way: not a bracket problem, no repair
  assert.equal(repairBrackets(ts, "a.ts", f, s0, e0, "    return 1 +;", base), null);
  // ambiguous: a "}" fits both before and after the new lines -> refuse rather than pick (BAML ambiguity rule)
  {
    const h = "function k() {\n  a();\n  b();\n}\n";
    const o2 = "  a();";
    const s2 = h.indexOf(o2);
    const amb = repairBrackets(ts, "k.ts", h, s2, s2 + o2.length, "  a(); }", 0);
    assert.ok(amb === null || amb.removed === "}", JSON.stringify(amb));
  }
  // two brackets missing: a guess, not repaired (it would parse as a bodiless signature)
  assert.equal(repairBrackets(ts, "b.ts", "", 0, 0, "export function f( {\n", 0), null);
  // template literals are not guessed at
  assert.equal(repairBrackets(ts, "a.ts", f, s0, e0, "    return `${x}`;{", base), null);
}
console.log("guardrail-core: repairBrackets tests passed");

// importInsertion: imports sent as an edit with an empty oldString go after the last import / leading directive
{
  const route = "import { NextResponse } from 'next/server';\nimport {\n  prisma,\n} from '@/lib/prisma';\n\nexport async function GET() {\n  return NextResponse.json({});\n}\n";
  assert.ok(isImportBlock(ts, "import { Flight } from '@prisma/client';\n"));
  assert.ok(!isImportBlock(ts, "const x = 1;"));
  let r = importInsertion(ts, "route.ts", route, "import { Flight } from '@prisma/client';\n");
  assert.ok(r && route.replace(r.oldString, r.newString).includes("} from '@/lib/prisma';\nimport { Flight } from '@prisma/client';"), JSON.stringify(r));
  assert.equal(importInsertion(ts, "route.ts", route, "import { NextResponse } from 'next/server';"), null);  // already there
  const client = "'use client';\n\nexport default function P() { return null; }\n";
  r = importInsertion(ts, "p.tsx", client, "import { useState } from 'react';");
  assert.ok(r && client.replace(r.oldString, r.newString).startsWith("'use client';\nimport { useState } from 'react';"), JSON.stringify(r));
  const bare = "export const a = 1;\n";
  r = importInsertion(ts, "a.ts", bare, "import x from 'y';");
  assert.ok(r && bare.replace(r.oldString, r.newString).startsWith("import x from 'y';\n\nexport const a = 1;"), JSON.stringify(r));
}
console.log("guardrail-core: importInsertion tests passed");

