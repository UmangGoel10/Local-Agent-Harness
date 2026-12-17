import { describe, it, expect } from 'vitest';
import { db, req, ctx } from './evalkit';

const get = async (id: string) => {
  const { GET } = await import('@/app/api/flights/[id]/route');
  return GET(req(`/api/flights/${id}`), ctx({ id }) as any);
};

describe('GET /api/flights/[id] (Next 16 async params)', () => {
  it('returns the flight with origin, destination, airline and airplane', async () => {
    const f = await db.flight.findFirstOrThrow({ orderBy: { departureTime: 'asc' } });
    const res = await get(f.id);
    expect(res.status).toBe(200);
    const body = await res.json();
    expect(body.id).toBe(f.id);
    expect(body.flightNumber).toBe(f.flightNumber);
    expect(typeof body.origin.iata).toBe('string');
    expect(typeof body.destination.iata).toBe('string');
    expect(typeof body.airline.name).toBe('string');
    expect(typeof body.airplane.model).toBe('string');
  });
  it('404 with an error for an unknown id', async () => {
    const res = await get('no-such-flight');
    expect(res.status).toBe(404);
    expect(String((await res.json()).error).toLowerCase()).toContain('not found');
  });
  it('works for a second, different flight (no caching across ids)', async () => {
    const [a, b] = await db.flight.findMany({ take: 2, orderBy: { flightNumber: 'asc' } });
    expect((await (await get(a.id)).json()).id).toBe(a.id);
    expect((await (await get(b.id)).json()).id).toBe(b.id);
  });
});
