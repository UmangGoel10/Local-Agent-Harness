import { describe, it, expect, vi, beforeAll, type Mock } from 'vitest';
vi.mock('@/lib/auth', () => ({ auth: { api: { getSession: vi.fn() } } }));
import { auth } from '@/lib/auth';
import { db, ensureUsers, USERS, sessionFor, req, jsonInit, ctx, makeFlight } from './evalkit';

const getSession = auth.api.getSession as unknown as Mock;
let flight: Awaited<ReturnType<typeof makeFlight>>;
let otherAirlineId: string;

const patch = async (id: string, body: unknown) => {
  const { PATCH } = await import('@/app/api/admin/flights/[id]/route');
  return PATCH(req(`/api/admin/flights/${id}`, jsonInit(body, 'PATCH')), ctx({ id }) as any);
};

beforeAll(async () => {
  await ensureUsers();
  getSession.mockResolvedValue(sessionFor(USERS.manager));
  flight = await makeFlight();
  otherAirlineId = (await db.airline.findFirstOrThrow({ where: { id: { not: flight.airlineId } } })).id;
});

describe('PATCH /api/admin/flights/[id] only updates allowed fields', () => {
  it('ignores id, createdAt and airlineId but applies basePrice', async () => {
    const res = await patch(flight.id, { basePrice: 199.5, id: 'hacked-id', createdAt: '2000-01-01T00:00:00.000Z', airlineId: otherAirlineId });
    expect(res.status).toBe(200);
    const row = await db.flight.findUnique({ where: { id: flight.id } });
    expect(row).not.toBeNull();
    expect(row!.basePrice).toBe(199.5);
    expect(row!.airlineId).toBe(flight.airlineId);
    expect(row!.createdAt.toISOString()).toBe(flight.createdAt.toISOString());
    expect(await db.flight.findUnique({ where: { id: 'hacked-id' } })).toBeNull();
  });
  it('applies status and flightNumber', async () => {
    const res = await patch(flight.id, { status: 'DELAYED', flightNumber: 'EV999' });
    expect(res.status).toBe(200);
    const row = await db.flight.findUniqueOrThrow({ where: { id: flight.id } });
    expect(row.status).toBe('DELAYED');
    expect(row.flightNumber).toBe('EV999');
  });
});

describe('PATCH validates input with 400', () => {
  it('unknown status', async () => expect((await patch(flight.id, { status: 'LOST' })).status).toBe(400));
  it('negative basePrice', async () => expect((await patch(flight.id, { basePrice: -5 })).status).toBe(400));
  it('non-numeric basePrice', async () => expect((await patch(flight.id, { basePrice: 'abc' })).status).toBe(400));
  it('invalid date', async () => expect((await patch(flight.id, { departureTime: 'not-a-date' })).status).toBe(400));
  it('arrival before stored departure', async () => {
    const row = await db.flight.findUniqueOrThrow({ where: { id: flight.id } });
    const res = await patch(flight.id, { arrivalTime: new Date(row.departureTime.getTime() - 3_600_000).toISOString() });
    expect(res.status).toBe(400);
  });
  it('400 responses carry an error message', async () => {
    const body = await (await patch(flight.id, { status: 'LOST' })).json();
    expect(typeof body.error).toBe('string');
  });
  it('rejected input does not change the row', async () => {
    const before = await db.flight.findUniqueOrThrow({ where: { id: flight.id } });
    await patch(flight.id, { status: 'LOST', basePrice: 1 });
    const after = await db.flight.findUniqueOrThrow({ where: { id: flight.id } });
    expect(after.basePrice).toBe(before.basePrice);
  });
});

describe('PATCH keeps durationMins correct and handles missing flights', () => {
  it('both times -> duration recomputed', async () => {
    const dep = new Date(Date.UTC(2031, 1, 1, 10, 0));
    const res = await patch(flight.id, { departureTime: dep.toISOString(), arrivalTime: new Date(dep.getTime() + 90 * 60_000).toISOString() });
    expect(res.status).toBe(200);
    expect((await db.flight.findUniqueOrThrow({ where: { id: flight.id } })).durationMins).toBe(90);
  });
  it('only arrivalTime -> duration recomputed from stored departure', async () => {
    const row = await db.flight.findUniqueOrThrow({ where: { id: flight.id } });
    const res = await patch(flight.id, { arrivalTime: new Date(row.departureTime.getTime() + 150 * 60_000).toISOString() });
    expect(res.status).toBe(200);
    expect((await db.flight.findUniqueOrThrow({ where: { id: flight.id } })).durationMins).toBe(150);
  });
  it('unknown flight -> 404', async () => {
    expect((await patch('does-not-exist', { basePrice: 10 })).status).toBe(404);
  });
});
