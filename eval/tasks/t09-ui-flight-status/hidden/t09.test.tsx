// @vitest-environment jsdom
import { describe, it, expect, afterEach, vi } from 'vitest';
vi.mock('next/image', () => ({ default: (p: any) => <img alt={p.alt} src={typeof p.src === 'string' ? p.src : ''} /> }));
import { render, screen, cleanup, within } from '@testing-library/react';
import FlightResults from '@/components/FlightResults';

afterEach(cleanup);

const base = {
  departureTime: new Date('2031-05-01T08:00:00Z'),
  arrivalTime: new Date('2031-05-01T10:00:00Z'),
  durationMins: 120,
  basePrice: 199,
  origin: { iata: 'DEL', city: 'Delhi' },
  destination: { iata: 'BOM', city: 'Mumbai' },
  airline: { name: 'Eval Air', logoUrl: null },
  airplane: { capacity: 180 },
};
const flights = [
  { ...base, id: 'f-sched', flightNumber: 'EV1', status: 'SCHEDULED' },
  { ...base, id: 'f-delay', flightNumber: 'EV2', status: 'DELAYED' },
  { ...base, id: 'f-cancel', flightNumber: 'EV3', status: 'CANCELLED' },
  { ...base, id: 'f-board', flightNumber: 'EV4', status: 'BOARDING' },
];
const card = (flightNumber: string) => screen.getByText(flightNumber).closest('article') as HTMLElement;

describe('FlightResults shows flight status', () => {
  it('bookable flights keep their Book Now link', () => {
    render(<FlightResults flights={flights as any} hasFilters />);
    for (const [num, id] of [['EV1', 'f-sched'], ['EV2', 'f-delay'], ['EV4', 'f-board']]) {
      const link = within(card(num)).getByRole('link', { name: /book now/i });
      expect(link.getAttribute('href')).toBe(`/bookings/${id}`);
    }
  });
  it('cancelled flight has no booking link', () => {
    render(<FlightResults flights={flights as any} hasFilters />);
    expect(within(card('EV3')).queryByRole('link', { name: /book now/i })).toBeNull();
    expect(document.querySelector('a[href="/bookings/f-cancel"]')).toBeNull();
  });
  it('cancelled flight shows a Cancelled badge and a disabled Unavailable button', () => {
    render(<FlightResults flights={flights as any} hasFilters />);
    const c = within(card('EV3'));
    expect(c.getByText(/^\s*cancelled\s*$/i)).toBeTruthy();
    const btn = c.getByRole('button', { name: /unavailable/i }) as HTMLButtonElement;
    expect(btn.disabled).toBe(true);
  });
  it('delayed flight shows a Delayed badge', () => {
    render(<FlightResults flights={flights as any} hasFilters />);
    expect(within(card('EV2')).getByText(/^\s*delayed\s*$/i)).toBeTruthy();
  });
  it('scheduled flight shows neither badge', () => {
    render(<FlightResults flights={flights as any} hasFilters />);
    const c = within(card('EV1'));
    expect(c.queryByText(/^\s*(cancelled|delayed)\s*$/i)).toBeNull();
  });
  it('empty-state messages are unchanged', () => {
    render(<FlightResults flights={[]} hasFilters={false} />);
    expect(screen.getByText(/choose your route and date/i)).toBeTruthy();
  });
});
