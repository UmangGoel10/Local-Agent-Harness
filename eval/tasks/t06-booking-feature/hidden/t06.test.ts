import { describe, it, expect, vi, beforeAll, type Mock } from 'vitest';
vi.mock('@/lib/auth', () => ({ auth: { api: { getSession: vi.fn() } } }));
vi.mock('next/headers', () => ({ headers: vi.fn(async () => new Headers()), cookies: vi.fn(async () => ({ get: () => undefined })) }));
vi.mock('next/cache', () => ({ revalidatePath: vi.fn(), revalidateTag: vi.fn() }));
import { Prisma } from '@prisma/client';
import { auth } from '@/lib/auth';
import { db, ensureUsers, USERS, sessionFor, req, jsonInit, makeFlight, sourceFiles } from './evalkit';

const getSession = auth.api.getSession as unknown as Mock;
const book = async (body: unknown) => {
  const { POST } = await import('@/app/api/bookings/route');
  return POST(req('/api/bookings', jsonInit(body)));
};
const prismaAny = db as any;

beforeAll(async () => {
  await ensureUsers();
  getSession.mockResolvedValue(sessionFor(USERS.user));
});

describe('Booking model', () => {
  const model = () => (Prisma as any).dmmf.datamodel.models.find((m: any) => m.name === 'Booking');
  it('exists with userId, flightId, seats, status, createdAt', () => {
    const m = model();
    expect(m).toBeTruthy();
    const names = m.fields.map((f: any) => f.name);
    for (const n of ['id', 'userId', 'flightId', 'seats', 'status', 'createdAt']) expect(names).toContain(n);
    expect(m.fields.find((f: any) => f.name === 'seats').type).toBe('Int');
  });
  it('status uses enum BookingStatus { CONFIRMED, CANCELLED } defaulting to CONFIRMED', () => {
    const e = (Prisma as any).dmmf.datamodel.enums.find((x: any) => x.name === 'BookingStatus');
    expect(e.values.map((v: any) => v.name).sort()).toEqual(['CANCELLED', 'CONFIRMED']);
    expect(model().fields.find((f: any) => f.name === 'status').default).toBe('CONFIRMED');
  });
  it('User and Flight have booking relations', () => {
    const models = (Prisma as any).dmmf.datamodel.models;
    const rel = (name: string) => models.find((m: any) => m.name === name).fields.some((f: any) => f.type === 'Booking');
    expect(rel('User')).toBe(true);
    expect(rel('Flight')).toBe(true);
  });
});

describe('POST /api/bookings', () => {
  it('401 when not signed in', async () => {
    getSession.mockResolvedValueOnce(null);
    const f = await makeFlight();
    expect((await book({ flightId: f.id, seats: 1 })).status).toBe(401);
  });
  it('400 for seats outside 1..9 or not an integer', async () => {
    const f = await makeFlight();
    for (const seats of [0, 10, 1.5, '2', undefined]) expect((await book({ flightId: f.id, seats })).status).toBe(400);
  });
  it('404 for an unknown flight', async () => {
    expect((await book({ flightId: 'nope', seats: 1 })).status).toBe(404);
  });
  it('409 for a cancelled flight', async () => {
    const f = await makeFlight({ status: 'CANCELLED' });
    expect((await book({ flightId: f.id, seats: 1 })).status).toBe(409);
  });
  it('creates bookings for the signed-in user until capacity is used up', async () => {
    const f = await makeFlight({ capacity: 3 });
    const first = await book({ flightId: f.id, seats: 2 });
    expect(first.status).toBe(201);
    const body = await first.json();
    expect(body.seats).toBe(2);
    expect(body.status).toBe('CONFIRMED');
    expect(body.userId).toBe(USERS.user);
    expect((await book({ flightId: f.id, seats: 2 })).status).toBe(409);
    expect((await book({ flightId: f.id, seats: 1 })).status).toBe(201);
    const agg = await prismaAny.booking.aggregate({ _sum: { seats: true }, where: { flightId: f.id, status: 'CONFIRMED' } });
    expect(agg._sum.seats).toBe(3);
  });
  it('cancelled bookings do not use up capacity', async () => {
    const f = await makeFlight({ capacity: 3 });
    await prismaAny.booking.create({ data: { userId: USERS.admin, flightId: f.id, seats: 3, status: 'CANCELLED' } });
    expect((await book({ flightId: f.id, seats: 3 })).status).toBe(201);
  });
});

describe('booking page offers confirmation', () => {
  it('a "Confirm booking" control exists in the booking page or a component it uses', () => {
    const hits = sourceFiles(['app/bookings', 'components']).filter((f) => /confirm booking/i.test(f.text));
    expect(hits.length).toBeGreaterThan(0);
  });
});
