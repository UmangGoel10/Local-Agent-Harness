import { describe, it, expect, vi, beforeAll, type Mock } from 'vitest';
vi.mock('@/lib/auth', () => ({ auth: { api: { getSession: vi.fn() } } }));
import { auth } from '@/lib/auth';
import { db, ensureUsers, USERS, sessionFor, req, jsonInit } from './evalkit';

const getSession = auth.api.getSession as unknown as Mock;
let valid: Record<string, unknown>;

const post = async (body: unknown) => {
  const { POST } = await import('@/app/api/admin/flights/route');
  return POST(req('/api/admin/flights', jsonInit(body)));
};

beforeAll(async () => {
  await ensureUsers();
  getSession.mockResolvedValue(sessionFor(USERS.manager));
  const [a, b] = await db.airport.findMany({ take: 2, orderBy: { iata: 'asc' } });
  const plane = await db.airplane.findFirstOrThrow();
  const dep = new Date(Date.UTC(2032, 3, 10, 6, 0));
  valid = {
    flightNumber: 'EV100', originId: a.id, destinationId: b.id, airlineId: plane.airlineId, airplaneId: plane.id,
    departureTime: dep.toISOString(), arrivalTime: new Date(dep.getTime() + 135 * 60_000).toISOString(), basePrice: 320,
  };
});

describe('POST /api/admin/flights still creates valid flights', () => {
  it('valid flight -> 201 with correct durationMins', async () => {
    const res = await post(valid);
    expect(res.status).toBe(201);
    expect((await res.json()).durationMins).toBe(135);
  });
  it('basePrice 0 is valid -> 201', async () => {
    expect((await post({ ...valid, flightNumber: 'EV101', basePrice: 0 })).status).toBe(201);
  });
  it('missing field -> 400', async () => {
    const { flightNumber, ...rest } = valid;
    expect((await post(rest)).status).toBe(400);
  });
});

describe('POST /api/admin/flights rejects bad input with 400', () => {
  it('arrival before departure', async () => {
    expect((await post({ ...valid, arrivalTime: new Date(Date.UTC(2032, 3, 10, 5, 0)).toISOString() })).status).toBe(400);
  });
  it('arrival equal to departure', async () => {
    expect((await post({ ...valid, arrivalTime: valid.departureTime })).status).toBe(400);
  });
  it('origin equals destination', async () => {
    expect((await post({ ...valid, destinationId: valid.originId })).status).toBe(400);
  });
  it('invalid departure date', async () => {
    expect((await post({ ...valid, departureTime: 'tomorrow-ish' })).status).toBe(400);
  });
  it('negative price', async () => {
    expect((await post({ ...valid, basePrice: -1 })).status).toBe(400);
  });
  it('non-numeric price', async () => {
    expect((await post({ ...valid, basePrice: 'abc' })).status).toBe(400);
  });
  it('rejections carry an error message and create nothing', async () => {
    const before = await db.flight.count();
    const res = await post({ ...valid, destinationId: valid.originId });
    expect(typeof (await res.json()).error).toBe('string');
    expect(await db.flight.count()).toBe(before);
  });
});
