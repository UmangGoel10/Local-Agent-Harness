import { NextResponse } from 'next/server';
import { PrismaClient } from '@prisma/client';
import { auth } from '@/lib/auth';

const prisma = new PrismaClient();

export async function POST(request: Request) {
  const session = await auth.api.getSession({ headers: request.headers });
  if (!session) return NextResponse.json({ error: 'Unauthorized' }, { status: 401 });

  const body = (await request.json().catch(() => null)) as { flightId?: unknown; seats?: unknown } | null;
  const seats = body?.seats;
  if (typeof seats !== 'number' || !Number.isInteger(seats) || seats < 1 || seats > 9) {
    return NextResponse.json({ error: 'seats must be an integer from 1 to 9' }, { status: 400 });
  }
  if (typeof body?.flightId !== 'string' || !body.flightId) {
    return NextResponse.json({ error: 'flightId is required' }, { status: 400 });
  }

  const result = await prisma.$transaction(async (tx) => {
    const flight = await tx.flight.findUnique({ where: { id: body.flightId as string }, include: { airplane: true } });
    if (!flight) return { status: 404 as const, error: 'Flight not found' };
    if (flight.status === 'CANCELLED') return { status: 409 as const, error: 'Flight is cancelled' };
    const taken = await tx.booking.aggregate({ _sum: { seats: true }, where: { flightId: flight.id, status: 'CONFIRMED' } });
    const remaining = flight.airplane.capacity - (taken._sum.seats ?? 0);
    if (seats > remaining) return { status: 409 as const, error: `Only ${remaining} seats left` };
    const booking = await tx.booking.create({ data: { userId: session.user.id, flightId: flight.id, seats } });
    return { status: 201 as const, booking };
  });

  if ('error' in result) return NextResponse.json({ error: result.error }, { status: result.status });
  return NextResponse.json(result.booking, { status: 201 });
}
