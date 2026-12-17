import { describe, it, expect, vi, beforeAll, afterEach, type Mock } from 'vitest';
vi.mock('@/lib/auth', () => ({ auth: { api: { getSession: vi.fn() } } }));
vi.mock('next/headers', () => ({ headers: vi.fn(async () => new Headers()), cookies: vi.fn(async () => ({ get: () => undefined })) }));
vi.mock('next/navigation', () => ({
  redirect: vi.fn((u: string) => { throw new Error('REDIRECT:' + u); }),
  notFound: vi.fn(() => { throw new Error('NOT_FOUND'); }),
}));
import { auth } from '@/lib/auth';
import { ensureUsers, USERS, sessionFor, req, stubRoleFetch, gate, isNext, redirectPath } from './evalkit';

const getSession = auth.api.getSession as unknown as Mock;
const as = (id: string | null) => getSession.mockResolvedValue(sessionFor(id));

beforeAll(ensureUsers);
afterEach(() => vi.unstubAllGlobals());

describe('admin API routes accept ADMIN and AIRPORT_MANAGER, reject USER', () => {
  it('ADMIN gets 200 from GET /api/admin/airports', async () => {
    const { GET } = await import('@/app/api/admin/airports/route');
    as(USERS.admin);
    expect((await GET(req('/api/admin/airports'))).status).toBe(200);
  });
  it('AIRPORT_MANAGER still gets 200', async () => {
    const { GET } = await import('@/app/api/admin/airports/route');
    as(USERS.manager);
    expect((await GET(req('/api/admin/airports'))).status).toBe(200);
  });
  it('USER gets 403', async () => {
    const { GET } = await import('@/app/api/admin/airports/route');
    as(USERS.user);
    expect((await GET(req('/api/admin/airports'))).status).toBe(403);
  });
  it('no session gets 401', async () => {
    const { GET } = await import('@/app/api/admin/airports/route');
    as(null);
    expect((await GET(req('/api/admin/airports'))).status).toBe(401);
  });
  it('ADMIN can list admin flights too', async () => {
    const { GET } = await import('@/app/api/admin/flights/route');
    as(USERS.admin);
    expect((await GET(req('/api/admin/flights'))).status).toBe(200);
  });
});

describe('middleware treats ADMIN as an admin', () => {
  it('ADMIN passes /dashboard/admin', async () => {
    stubRoleFetch({ role: 'ADMIN' });
    expect(isNext(await gate('/dashboard/admin'))).toBe(true);
  });
  it('ADMIN passes /api/admin/flights', async () => {
    stubRoleFetch({ role: 'ADMIN' });
    expect(isNext(await gate('/api/admin/flights'))).toBe(true);
  });
  it('USER is still redirected away from /dashboard/admin', async () => {
    stubRoleFetch({ role: 'USER' });
    expect(redirectPath(await gate('/dashboard/admin'))).toBe('/dashboard/user');
  });
  it('USER still gets 403 on /api/admin/flights', async () => {
    stubRoleFetch({ role: 'USER' });
    expect((await gate('/api/admin/flights')).status).toBe(403);
  });
});

describe('pages treat ADMIN as an admin', () => {
  it('admin dashboard renders for ADMIN (no redirect)', async () => {
    const { default: AdminPage } = await import('@/app/dashboard/admin/page');
    as(USERS.admin);
    await expect(AdminPage()).resolves.toBeTruthy();
  });
  it('admin dashboard still redirects USER', async () => {
    const { default: AdminPage } = await import('@/app/dashboard/admin/page');
    as(USERS.user);
    await expect(AdminPage()).rejects.toThrow('REDIRECT:/dashboard/user');
  });
  it('redirect page sends ADMIN with target=admin to /dashboard/admin', async () => {
    const { default: RedirectPage } = await import('@/app/redirect/page');
    as(USERS.admin);
    await expect(RedirectPage({ searchParams: Promise.resolve({ target: 'admin' }) } as any)).rejects.toThrow('REDIRECT:/dashboard/admin');
  });
});
