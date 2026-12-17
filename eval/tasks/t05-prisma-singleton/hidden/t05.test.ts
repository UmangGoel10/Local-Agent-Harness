import { describe, it, expect, vi, beforeAll, type Mock } from 'vitest';
vi.mock('@/lib/auth', () => ({ auth: { api: { getSession: vi.fn() } } }));
import fs from 'node:fs';
import path from 'node:path';
import { PrismaClient } from '@prisma/client';
import { auth } from '@/lib/auth';
import { ensureUsers, USERS, sessionFor, req, sourceFiles, ROOT } from './evalkit';

const getSession = auth.api.getSession as unknown as Mock;
beforeAll(ensureUsers);

describe('lib/prisma.ts provides one shared client', () => {
  it('lib/prisma.ts exists and exports `prisma`', async () => {
    expect(fs.existsSync(path.join(ROOT, 'lib/prisma.ts'))).toBe(true);
    const mod = await import('@/lib/prisma');
    expect(mod.prisma).toBeInstanceOf(PrismaClient);
  });
  it('re-importing after a module reset (hot reload) reuses the same client', async () => {
    const first = (await import('@/lib/prisma')).prisma;
    vi.resetModules();
    const second = (await import('@/lib/prisma')).prisma;
    expect(second).toBe(first);
  });
  it('no other app module constructs its own PrismaClient', () => {
    const offenders = sourceFiles(['app', 'components', 'lib', 'middleware.ts', 'proxy.ts'])
      .filter((f) => f.rel !== path.join('lib', 'prisma.ts'))
      .filter((f) => /new\s+PrismaClient\s*\(/.test(f.text))
      .map((f) => f.rel);
    expect(offenders).toEqual([]);
  });
  it('every module that used Prisma now imports the shared client', () => {
    const users = sourceFiles(['app', 'lib']).filter((f) => /\bprisma\.(flight|airport|airline|airplane|user)\b/.test(f.text) && f.rel !== path.join('lib', 'prisma.ts'));
    const missing = users.filter((f) => !/from\s+['"](@\/lib\/prisma|(\.\.\/)+lib\/prisma|\.\/prisma)['"]/.test(f.text)).map((f) => f.rel);
    expect(users.length).toBeGreaterThan(5);
    expect(missing).toEqual([]);
  });
});

describe('behaviour is unchanged', () => {
  it('flight search still returns all 55 seeded flights', async () => {
    const { GET } = await import('@/app/api/flights/search/route');
    const res = await GET(req('/api/flights/search'));
    expect(res.status).toBe(200);
    expect((await res.json()).length).toBeGreaterThanOrEqual(55);
  });
  it('admin airports route still works', async () => {
    getSession.mockResolvedValue(sessionFor(USERS.manager));
    const { GET } = await import('@/app/api/admin/airports/route');
    const res = await GET(req('/api/admin/airports'));
    expect(res.status).toBe(200);
    expect((await res.json()).length).toBeGreaterThanOrEqual(20);
  });
  it('role route still works', async () => {
    getSession.mockResolvedValue(sessionFor(USERS.manager));
    const { GET } = await import('@/app/api/auth/role/route');
    expect(await (await GET(req('/api/auth/role'))).json()).toEqual({ role: 'AIRPORT_MANAGER' });
  });
});
