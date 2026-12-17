"""The finish gate's missing-import codefix (gates.add_missing_imports via eval/plugins/importfix_cli.ts), on a scratch
copy of the fixture: a project export, a package export, a 'use client' file, an ambiguous name and a plain undefined
local. Run: python3 eval/tools/test_importfix.py"""
from __future__ import annotations

import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from gates import fix_imports, gate_typecheck  # noqa: E402
from scoring import TEMPLATE  # noqa: E402


def main() -> int:
    tmp = Path(tempfile.mkdtemp(prefix="importfix-"))
    repo = tmp / "fb"
    try:
        subprocess.run(["cp", "-cR", str(TEMPLATE), str(repo)], check=True)
        (repo / "lib/prisma.ts").write_text("import { PrismaClient } from '@prisma/client';\nexport const prisma = new PrismaClient();\n")
        ra = repo / "lib/route-auth.ts"
        t = ra.read_text().replace("import { PrismaClient, UserRole } from '@prisma/client';\n", "import { UserRole } from '@prisma/client';\n")
        ra.write_text(t.replace("const prisma = new PrismaClient();\n", ""))
        for d, v in (("x", 1), ("y", 2)):
            (repo / "lib" / d).mkdir()
            (repo / "lib" / d / "dup.ts").write_text(f"export const helperDup = {v};\n")
        (repo / "lib/plant.ts").write_text("export function check(s: string) {\n  const a: FlightStatus = 'SCHEDULED' as FlightStatus;\n"
                                           "  console.log(helperDup, role, a, s);\n}\n")
        (repo / "app/plant-client.tsx").write_text("'use client';\n\nexport default function P() {\n  return <div>{String(prisma)}</div>;\n}\n")
        before = ra.read_text()
        errs = gate_typecheck(repo, tmp)
        fixed = fix_imports(repo, errs)
        got = sorted((f["file"], f.get("name")) for f in fixed)
        left = sorted((e["file"], e["message"]) for e in gate_typecheck(repo, tmp))
        fails = []
        want = [("app/plant-client.tsx", "prisma"), ("lib/plant.ts", "FlightStatus"), ("lib/route-auth.ts", "prisma")]
        if got != want:
            fails.append(f"fixes {got} != {want}")
        if [m for _, m in left] != ["Cannot find name 'helperDup'.", "Cannot find name 'role'."]:
            fails.append(f"left {left}")
        body = lambda s: [l for l in s.splitlines() if not l.startswith("import ")]
        if body(ra.read_text()) != body(before):
            fails.append("route-auth.ts changed outside its imports")
        if not (repo / "app/plant-client.tsx").read_text().startswith("'use client';"):
            fails.append("'use client' is no longer the first statement")
        print("importfix:", "all tests passed" if not fails else "FAIL\n  " + "\n  ".join(fails))
        return 1 if fails else 0
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
