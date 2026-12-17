import { NextResponse } from 'next/server';
import { PrismaClient } from '@prisma/client';
import { getSessionAndRole, isAdminRole } from '@/lib/route-auth';

const prisma = new PrismaClient();

import type { Prisma } from '@prisma/client';

export async function GET(request: Request) {
  const { session, role } = await getSessionAndRole(request);
  if (!session) return NextResponse.json({ error: 'Unauthorized' }, { status: 401 });
  if (!isAdminRole(role)) return NextResponse.json({ error: 'Forbidden' }, { status: 403 });

  const { searchParams } = new URL(request.url);
  const origin = searchParams.get('origin');
  const destination = searchParams.get('destination');

  const where: Prisma.FlightWhereInput = {};
  if (origin) where.origin = { iata: origin.toUpperCase() };
  if (destination) where.destination = { iata: destination.toUpperCase() };

  const flights = await prisma.flight.findMany({
    where,
    include: {
      origin: true,
      destination: true,
      airline: true,
      airplane: true,
    },
    orderBy: [{ departureTime: 'asc' }],
  });

  return NextResponse.json(flights);
}

const bad = (error: string) => NextResponse.json({ error }, { status: 400 });

export async function POST(request: Request) {
  const { session, role } = await getSessionAndRole(request);
  if (!session) return NextResponse.json({ error: 'Unauthorized' }, { status: 401 });
  if (!isAdminRole(role)) return NextResponse.json({ error: 'Forbidden' }, { status: 403 });

  const data = await request.json();

  if (!data.flightNumber || !data.originId || !data.destinationId || !data.airlineId || !data.airplaneId || !data.departureTime || !data.arrivalTime || data.basePrice === undefined || data.basePrice === null || data.basePrice === '') {
    return bad('Missing mandatory flight fields');
  }

  const departure = new Date(data.departureTime);
  const arrival = new Date(data.arrivalTime);
  if (Number.isNaN(departure.getTime())) return bad('departureTime must be a valid date');
  if (Number.isNaN(arrival.getTime())) return bad('arrivalTime must be a valid date');
  if (arrival.getTime() <= departure.getTime()) return bad('arrivalTime must be after departureTime');
  if (data.originId === data.destinationId) return bad('originId and destinationId must differ');
  const basePrice = typeof data.basePrice === 'number' ? data.basePrice : Number(data.basePrice);
  if (typeof data.basePrice === 'boolean' || !Number.isFinite(basePrice) || basePrice < 0) return bad('basePrice must be a non-negative number');

  const durationMins = Math.round((arrival.getTime() - departure.getTime()) / 60000);

  const flight = await prisma.flight.create({
    data: {
      flightNumber: data.flightNumber,
      originId: data.originId,
      destinationId: data.destinationId,
      airlineId: data.airlineId,
      airplaneId: data.airplaneId,
      departureTime: departure,
      arrivalTime: arrival,
      durationMins,
      basePrice,
      status: data.status || 'SCHEDULED',
    },
  });

  return NextResponse.json(flight, { status: 201 });
}
