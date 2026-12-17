"""Reference solutions: prove each task is solvable (hidden tests pass, typecheck + lint clean)."""
import re
import shutil
from pathlib import Path

TASKS = Path(__file__).resolve().parents[1] / "tasks"


def _sub(repo: Path, rel: str, old: str, new: str, count: int = 1):
    p = repo / rel
    t = p.read_text()
    if old not in t:
        raise RuntimeError(f"{rel}: text not found: {old[:60]!r}")
    p.write_text(t.replace(old, new, count))


def _overlay(repo: Path, task_id: str):
    src = TASKS / task_id / "reference"
    if src.exists():
        for f in src.rglob("*"):
            if f.is_file():
                dest = repo / f.relative_to(src)
                dest.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(f, dest)


def t01(repo):
    _sub(repo, "lib/route-auth.ts", "role === 'AIRPORT_MANAGER';", "role === 'AIRPORT_MANAGER' || role === 'ADMIN';")
    _sub(repo, "middleware.ts", "const isAirportManager = role === 'AIRPORT_MANAGER';", "const isAirportManager = role === 'AIRPORT_MANAGER' || role === 'ADMIN';")
    for rel in ("app/dashboard/page.tsx", "app/dashboard/user/page.tsx"):
        _sub(repo, rel, "user?.role === 'AIRPORT_MANAGER'", "(user?.role === 'AIRPORT_MANAGER' || user?.role === 'ADMIN')")
    _sub(repo, "app/dashboard/admin/page.tsx", "if (role !== 'AIRPORT_MANAGER') {", "if (role !== 'AIRPORT_MANAGER' && role !== 'ADMIN') {")
    _sub(repo, "app/redirect/page.tsx", "const isAdmin = role === 'AIRPORT_MANAGER';", "const isAdmin = role === 'AIRPORT_MANAGER' || role === 'ADMIN';")


def t02(repo):
    _sub(repo, "middleware.ts", "  } catch {\n    return NextResponse.next();\n  }",
         "  } catch {\n    if (pathname.startsWith('/api/')) {\n      return NextResponse.json({ error: 'Authorization service unavailable' }, { status: 503 });\n    }\n"
         "    const loginUrl = request.nextUrl.clone();\n    loginUrl.pathname = '/login';\n    return NextResponse.redirect(loginUrl);\n  }")


def t03(repo):
    _overlay(repo, "t03-patch-mass-assignment")


def t04(repo):
    _overlay(repo, "t04-create-flight-validation")


def t05(repo):
    (repo / "lib/prisma.ts").write_text(
        "import { PrismaClient } from '@prisma/client';\n\n"
        "const globalForPrisma = globalThis as unknown as { prisma?: PrismaClient };\n\n"
        "export const prisma = globalForPrisma.prisma ?? new PrismaClient();\n\n"
        "if (process.env.NODE_ENV !== 'production') globalForPrisma.prisma = prisma;\n")
    for p in list((repo / "app").rglob("*.ts*")) + [repo / "lib/auth.ts", repo / "lib/route-auth.ts"]:
        t = p.read_text()
        if "new PrismaClient()" not in t:
            continue
        t = re.sub(r"\nconst prisma = new PrismaClient\(\);\n", "\n", t)
        t = t.replace("import { PrismaClient, UserRole } from '@prisma/client';", "import type { UserRole } from '@prisma/client';\nimport { prisma } from '@/lib/prisma';")
        t = t.replace("import { PrismaClient } from '@prisma/client';", "import { prisma } from '@/lib/prisma';")
        t = t.replace('import { PrismaClient } from "@prisma/client";', "import { prisma } from '@/lib/prisma';")
        p.write_text(t)


def t06(repo):
    _overlay(repo, "t06-booking-feature")
    _sub(repo, "prisma/schema.prisma", "  sessions      Session[]\n", "  sessions      Session[]\n  bookings      Booking[]\n")
    _sub(repo, "prisma/schema.prisma", "  status        FlightStatus @default(SCHEDULED)\n", "  status        FlightStatus @default(SCHEDULED)\n  bookings      Booking[]\n")
    with open(repo / "prisma/schema.prisma", "a") as f:
        f.write("\nenum BookingStatus {\n  CONFIRMED\n  CANCELLED\n}\n\nmodel Booking {\n  id        String        @id @default(cuid())\n"
                "  user      User          @relation(fields: [userId], references: [id], onDelete: Cascade)\n  userId    String\n"
                "  flight    Flight        @relation(fields: [flightId], references: [id], onDelete: Cascade)\n  flightId  String\n"
                "  seats     Int\n  status    BookingStatus @default(CONFIRMED)\n  createdAt DateTime      @default(now())\n\n  @@index([flightId])\n  @@index([userId])\n}\n")
    _sub(repo, "app/bookings/[id]/page.tsx", "import Link from 'next/link';", "import Link from 'next/link';\nimport ConfirmBookingButton from '@/components/ConfirmBookingButton';")
    _sub(repo, "app/bookings/[id]/page.tsx", "          Booking confirmation is the next step and can now be connected without breaking the route flow.\n        </div>",
         "          Booking confirmation is the next step and can now be connected without breaking the route flow.\n        </div>\n\n        <ConfirmBookingButton flightId={flight.id} />")


def t07(repo):
    _overlay(repo, "t07-flight-detail-api")


def t08(repo):
    src = (repo / "middleware.ts").read_text().replace("export async function middleware(", "export async function proxy(")
    (repo / "proxy.ts").write_text(src)
    (repo / "middleware.ts").unlink()


def t09(repo):
    rel = "components/FlightResults.tsx"
    _sub(repo, rel, "  basePrice: number;\n", "  basePrice: number;\n  status?: 'SCHEDULED' | 'DELAYED' | 'BOARDING' | 'CANCELLED';\n")
    _sub(repo, rel, '<p className="text-sm font-semibold text-sky-700">{flight.flightNumber}</p>',
         '<div className="flex items-center gap-2">\n                <p className="text-sm font-semibold text-sky-700">{flight.flightNumber}</p>\n'
         '                {flight.status === \'CANCELLED\' && (\n                  <span className="rounded-full bg-red-100 px-2 py-0.5 text-xs font-semibold text-red-700">Cancelled</span>\n                )}\n'
         '                {flight.status === \'DELAYED\' && (\n                  <span className="rounded-full bg-amber-100 px-2 py-0.5 text-xs font-semibold text-amber-800">Delayed</span>\n                )}\n              </div>')
    t = (repo / rel).read_text()
    i = t.index("              <Link\n                href={`/bookings/${flight.id}`}")
    j = t.index("              </Link>", i) + len("              </Link>")
    link = t[i:j]
    t = t[:i] + ("              {flight.status === 'CANCELLED' ? (\n                <button type=\"button\" disabled className=\"inline-flex cursor-not-allowed items-center justify-center rounded-lg bg-slate-300 px-4 py-2 text-sm font-semibold text-slate-600\">\n                  Unavailable\n                </button>\n              ) : (\n"
                 + link + "\n              )}") + t[j:]
    (repo / rel).write_text(t)


def t10(repo):
    shutil.copy2(TASKS / "t10-write-tests/reference_lib.ts", repo / "lib/flight-search.ts")
    _overlay(repo, "t10-write-tests")
    rel = "app/api/flights/search/route.ts"
    t = (repo / rel).read_text()
    i, j = t.index("const buildDateRange = "), t.index("export async function GET")
    t = t[:i] + t[j:]
    t = t.replace("import type { Prisma } from '@prisma/client';", "import type { Prisma } from '@prisma/client';\nimport { buildDateRange, parsePriceRange } from '@/lib/flight-search';")
    (repo / rel).write_text(t)


APPLY = {"t01-admin-role": t01, "t02-middleware-fail-closed": t02, "t03-patch-mass-assignment": t03,
         "t04-create-flight-validation": t04, "t05-prisma-singleton": t05, "t06-booking-feature": t06,
         "t07-flight-detail-api": t07, "t08-proxy-migration": t08, "t09-ui-flight-status": t09, "t10-write-tests": t10}
