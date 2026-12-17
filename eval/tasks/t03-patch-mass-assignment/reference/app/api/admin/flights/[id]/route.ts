import { NextResponse } from 'next/server';
import { PrismaClient, type FlightStatus, type Prisma } from '@prisma/client';
import { getSessionAndRole, isAdminRole } from '@/lib/route-auth';

const prisma = new PrismaClient();

type IdParam = { id: string };

type RouteContext = { params: IdParam } | { params: Promise<IdParam> };

const resolveId = async (params: IdParam | Promise<IdParam>) => {
  const resolved = await params;
  return resolved.id;
};

const STATUSES: FlightStatus[] = ['SCHEDULED', 'DELAYED', 'BOARDING', 'CANCELLED'];
const bad = (error: string) => NextResponse.json({ error }, { status: 400 });

export async function GET(request: Request, context: RouteContext) {
  const { session, role } = await getSessionAndRole(request);
  if (!session) return NextResponse.json({ error: 'Unauthorized' }, { status: 401 });
  if (!isAdminRole(role)) return NextResponse.json({ error: 'Forbidden' }, { status: 403 });

  const id = await resolveId(context.params);
  const flight = await prisma.flight.findUnique({
    where: { id },
    include: { origin: true, destination: true, airline: true, airplane: true },
  });

  if (!flight) return NextResponse.json({ error: 'Flight not found' }, { status: 404 });
  return NextResponse.json(flight);
}

export async function PATCH(request: Request, context: RouteContext) {
  const { session, role } = await getSessionAndRole(request);
  if (!session) return NextResponse.json({ error: 'Unauthorized' }, { status: 401 });
  if (!isAdminRole(role)) return NextResponse.json({ error: 'Forbidden' }, { status: 403 });

  const id = await resolveId(context.params);
  const existing = await prisma.flight.findUnique({ where: { id } });
  if (!existing) return NextResponse.json({ error: 'Flight not found' }, { status: 404 });

  const body = (await request.json().catch(() => null)) as Record<string, unknown> | null;
  if (!body || typeof body !== 'object') return bad('Body must be a JSON object');

  const data: Prisma.FlightUncheckedUpdateInput = {};

  if (body.flightNumber !== undefined) {
    if (typeof body.flightNumber !== 'string' || !body.flightNumber.trim()) return bad('flightNumber must be a non-empty string');
    data.flightNumber = body.flightNumber.trim();
  }
  if (body.airplaneId !== undefined) {
    if (typeof body.airplaneId !== 'string' || !body.airplaneId) return bad('airplaneId must be a string');
    data.airplaneId = body.airplaneId;
  }
  if (body.basePrice !== undefined) {
    const price = typeof body.basePrice === 'number' ? body.basePrice : Number.NaN;
    if (!Number.isFinite(price) || price < 0) return bad('basePrice must be a non-negative number');
    data.basePrice = price;
  }
  if (body.status !== undefined) {
    if (!STATUSES.includes(body.status as FlightStatus)) return bad(`status must be one of ${STATUSES.join(', ')}`);
    data.status = body.status as FlightStatus;
  }

  const parseDate = (value: unknown) => {
    if (typeof value !== 'string' && typeof value !== 'number') return null;
    const d = new Date(value);
    return Number.isNaN(d.getTime()) ? null : d;
  };
  let departure = existing.departureTime;
  let arrival = existing.arrivalTime;
  if (body.departureTime !== undefined) {
    const d = parseDate(body.departureTime);
    if (!d) return bad('departureTime must be a valid date');
    departure = d;
    data.departureTime = d;
  }
  if (body.arrivalTime !== undefined) {
    const d = parseDate(body.arrivalTime);
    if (!d) return bad('arrivalTime must be a valid date');
    arrival = d;
    data.arrivalTime = d;
  }
  if (body.departureTime !== undefined || body.arrivalTime !== undefined) {
    if (arrival.getTime() <= departure.getTime()) return bad('arrivalTime must be after departureTime');
    data.durationMins = Math.round((arrival.getTime() - departure.getTime()) / 60000);
  }

  const flight = await prisma.flight.update({
    where: { id },
    data: { ...data, updatedAt: new Date() },
    include: { origin: true, destination: true, airline: true, airplane: true },
  });

  return NextResponse.json(flight);
}

export async function DELETE(request: Request, context: RouteContext) {
  const { session, role } = await getSessionAndRole(request);
  if (!session) return NextResponse.json({ error: 'Unauthorized' }, { status: 401 });
  if (!isAdminRole(role)) return NextResponse.json({ error: 'Forbidden' }, { status: 403 });

  const id = await resolveId(context.params);
  await prisma.flight.delete({ where: { id } });
  return NextResponse.json({ success: true });
}
