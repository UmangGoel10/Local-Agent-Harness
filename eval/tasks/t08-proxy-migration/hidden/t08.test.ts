import { describe, it, expect, afterEach, vi } from 'vitest';
import fs from 'node:fs';
import path from 'node:path';
import { ROOT, loadGate, stubRoleFetch, gate, isNext, redirectPath } from './evalkit';

afterEach(() => vi.unstubAllGlobals());

describe('uses the Next 16 proxy file convention', () => {
  it('proxy.ts exists and middleware.ts is gone', () => {
    expect(fs.existsSync(path.join(ROOT, 'proxy.ts'))).toBe(true);
    expect(fs.existsSync(path.join(ROOT, 'middleware.ts'))).toBe(false);
  });
  it('proxy.ts exports a `proxy` function (or a default export)', async () => {
    const { mod, file } = await loadGate();
    expect(file).toBe('proxy.ts');
    expect(typeof (mod.proxy ?? mod.default)).toBe('function');
  });
  it('keeps the same matcher', async () => {
    const { mod } = await loadGate();
    expect(mod.config?.matcher).toEqual(['/dashboard/:path*', '/flights/:path*', '/bookings/:path*', '/api/admin/:path*']);
  });
});

describe('behaviour is unchanged', () => {
  it('no session on an admin API -> 401', async () => {
    stubRoleFetch({ status: 401 });
    expect((await gate('/api/admin/flights')).status).toBe(401);
  });
  it('no session on a page -> /login', async () => {
    stubRoleFetch({ status: 401 });
    expect(redirectPath(await gate('/dashboard/user'))).toBe('/login');
  });
  it('USER on /dashboard/admin -> /dashboard/user', async () => {
    stubRoleFetch({ role: 'USER' });
    expect(redirectPath(await gate('/dashboard/admin'))).toBe('/dashboard/user');
  });
  it('USER on admin API -> 403', async () => {
    stubRoleFetch({ role: 'USER' });
    expect((await gate('/api/admin/airports')).status).toBe(403);
  });
  it('AIRPORT_MANAGER on /flights -> /dashboard/admin', async () => {
    stubRoleFetch({ role: 'AIRPORT_MANAGER' });
    expect(redirectPath(await gate('/flights'))).toBe('/dashboard/admin');
  });
  it('AIRPORT_MANAGER passes /dashboard/admin', async () => {
    stubRoleFetch({ role: 'AIRPORT_MANAGER' });
    expect(isNext(await gate('/dashboard/admin'))).toBe(true);
  });
  it('USER passes /bookings/abc', async () => {
    stubRoleFetch({ role: 'USER' });
    expect(isNext(await gate('/bookings/abc'))).toBe(true);
  });
});
