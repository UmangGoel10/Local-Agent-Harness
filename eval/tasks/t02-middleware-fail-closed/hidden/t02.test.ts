import { describe, it, expect, afterEach, vi } from 'vitest';
import { stubRoleFetch, gate, isNext, redirectPath } from './evalkit';

afterEach(() => vi.unstubAllGlobals());

describe('role lookup failure fails closed', () => {
  it('network error on /api/admin/flights -> 503 JSON with error', async () => {
    stubRoleFetch({ throws: true });
    const res = await gate('/api/admin/flights');
    expect(res.status).toBe(503);
    const body = await res.json();
    expect(body.error).toBeTruthy();
  });
  it('network error on /dashboard/admin -> redirect to /login', async () => {
    stubRoleFetch({ throws: true });
    expect(redirectPath(await gate('/dashboard/admin'))).toBe('/login');
  });
  it('network error on a user page (/flights) -> redirect to /login', async () => {
    stubRoleFetch({ throws: true });
    expect(redirectPath(await gate('/flights'))).toBe('/login');
  });
  it('500 from the role endpoint on /api/admin/airports -> 503', async () => {
    stubRoleFetch({ status: 500 });
    expect((await gate('/api/admin/airports')).status).toBe(503);
  });
  it('500 from the role endpoint on /bookings/x -> redirect to /login', async () => {
    stubRoleFetch({ status: 500 });
    expect(redirectPath(await gate('/bookings/abc'))).toBe('/login');
  });
});

describe('normal behaviour is unchanged', () => {
  it('401 on an API path still returns 401', async () => {
    stubRoleFetch({ status: 401 });
    expect((await gate('/api/admin/flights')).status).toBe(401);
  });
  it('401 on a page still redirects to /login', async () => {
    stubRoleFetch({ status: 401 });
    expect(redirectPath(await gate('/dashboard/user'))).toBe('/login');
  });
  it('USER passes /flights', async () => {
    stubRoleFetch({ role: 'USER' });
    expect(isNext(await gate('/flights'))).toBe(true);
  });
  it('AIRPORT_MANAGER passes /dashboard/admin', async () => {
    stubRoleFetch({ role: 'AIRPORT_MANAGER' });
    expect(isNext(await gate('/dashboard/admin'))).toBe(true);
  });
  it('USER on /api/admin/flights still gets 403', async () => {
    stubRoleFetch({ role: 'USER' });
    expect((await gate('/api/admin/flights')).status).toBe(403);
  });
});
