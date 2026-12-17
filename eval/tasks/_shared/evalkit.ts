// Shared helpers for hidden acceptance tests. Copied into <sandbox>/__eval__/ only after the agent finishes.
import { vi } from 'vitest';
import { PrismaClient } from '@prisma/client';
import fs from 'node:fs';
import path from 'node:path';

export const db = new PrismaClient();
export const ROOT = process.cwd();

export const USERS = { admin: 'eval-admin', manager: 'eval-manager', user: 'eval-user' } as const;

export async function ensureUsers() {
  const now = new Date();
  const rows = [
    [USERS.admin, 'ADMIN'],
    [USERS.manager, 'AIRPORT_MANAGER'],
    [USERS.user, 'USER'],
  ] as const;
  for (const [id, role] of rows) {
    await db.user.upsert({
      where: { id },
      update: { role },
      create: { id, name: id, email: `${id}@eval.local`, emailVerified: true, role, createdAt: now, updatedAt: now },
    });
  }
}

export const sessionFor = (id: string | null) =>
  id
    ? {
        user: { id, email: `${id}@eval.local`, name: id, emailVerified: true, createdAt: new Date(), updatedAt: new Date() },
        session: { id: `s-${id}`, userId: id, token: `t-${id}`, expiresAt: new Date(Date.now() + 3_600_000), createdAt: new Date(), updatedAt: new Date() },
      }
    : null;

export const req = (url: string, init?: RequestInit) => new Request(`http://localhost:3000${url}`, init);

export const jsonInit = (body: unknown, method = 'POST'): RequestInit => ({
  method,
  headers: { 'content-type': 'application/json' },
  body: JSON.stringify(body),
});

export const ctx = (params: Record<string, string>) => ({ params: Promise.resolve(params) });

/** The middleware / proxy entry point, whichever file convention the repo uses. */
export async function loadGate(): Promise<{ fn: (r: any) => Promise<Response>; mod: any; file: string }> {
  const candidates = ['proxy.ts', 'middleware.ts', 'src/proxy.ts', 'src/middleware.ts'];
  for (const rel of candidates) {
    const abs = path.join(ROOT, rel);
    if (!fs.existsSync(abs)) continue;
    const mod: any = await import(/* @vite-ignore */ abs);
    const fn = mod.proxy ?? mod.middleware ?? mod.default;
    if (typeof fn === 'function') return { fn, mod, file: rel };
  }
  throw new Error('no middleware.ts / proxy.ts with an exported function');
}

/** Make the role lookup inside middleware see `role` (or a 401, or a failure). */
export function stubRoleFetch(mode: { role: string } | { status: number } | { throws: true }) {
  const fetchMock = vi.fn(async () => {
    if ('throws' in mode) throw new Error('network down');
    if ('status' in mode) return new Response(JSON.stringify({ role: null }), { status: mode.status, headers: { 'content-type': 'application/json' } });
    return new Response(JSON.stringify({ role: mode.role }), { status: 200, headers: { 'content-type': 'application/json' } });
  });
  vi.stubGlobal('fetch', fetchMock);
  return fetchMock;
}

export async function gate(pathname: string) {
  const { NextRequest } = await import('next/server');
  const { fn } = await loadGate();
  return fn(new NextRequest(`http://localhost:3000${pathname}`, { headers: { cookie: 'better-auth.session_token=x' } }));
}

export const isNext = (res: Response) => res.headers.get('x-middleware-next') === '1';
export const redirectPath = (res: Response) => {
  const loc = res.headers.get('location');
  return loc ? new URL(loc, 'http://localhost:3000').pathname : null;
};

/** Text of every non-test source file under the given folders (for static checks). */
export function sourceFiles(dirs: string[]): { rel: string; text: string }[] {
  const out: { rel: string; text: string }[] = [];
  const walk = (d: string) => {
    if (!fs.existsSync(d)) return;
    for (const e of fs.readdirSync(d, { withFileTypes: true })) {
      if (['node_modules', '.next', '__eval__', '.git'].includes(e.name)) continue;
      const p = path.join(d, e.name);
      if (e.isDirectory()) walk(p);
      else if (/\.(ts|tsx)$/.test(e.name) && !/\.test\.(ts|tsx)$/.test(e.name)) out.push({ rel: path.relative(ROOT, p), text: fs.readFileSync(p, 'utf8') });
    }
  };
  for (const d of dirs) {
    const abs = path.join(ROOT, d);
    if (fs.existsSync(abs) && fs.statSync(abs).isFile()) out.push({ rel: d, text: fs.readFileSync(abs, 'utf8') });
    else walk(abs);
  }
  return out;
}

/** A fresh flight (its own airplane) that a test may mutate freely. */
export async function makeFlight(opts: { capacity?: number; status?: string; price?: number } = {}) {
  const airports = await db.airport.findMany({ take: 2, orderBy: { iata: 'asc' } });
  const airline = await db.airline.findFirstOrThrow();
  const airplane = await db.airplane.create({ data: { model: 'Eval-320', capacity: opts.capacity ?? 150, airlineId: airline.id } });
  const dep = new Date(Date.UTC(2031, 0, 15, 8, 0, 0));
  const arr = new Date(dep.getTime() + 120 * 60_000);
  return db.flight.create({
    data: {
      flightNumber: `EV${Math.floor(Math.random() * 9000 + 1000)}`,
      originId: airports[0].id,
      destinationId: airports[1].id,
      airlineId: airline.id,
      airplaneId: airplane.id,
      departureTime: dep,
      arrivalTime: arr,
      durationMins: 120,
      basePrice: opts.price ?? 250,
      status: (opts.status ?? 'SCHEDULED') as any,
    },
  });
}
