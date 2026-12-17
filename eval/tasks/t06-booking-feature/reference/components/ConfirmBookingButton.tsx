'use client';

import { useState } from 'react';

export default function ConfirmBookingButton({ flightId }: { flightId: string }) {
  const [state, setState] = useState<'idle' | 'busy' | 'done' | 'error'>('idle');
  const [message, setMessage] = useState('');

  const confirm = async () => {
    setState('busy');
    const res = await fetch('/api/bookings', {
      method: 'POST',
      headers: { 'content-type': 'application/json' },
      body: JSON.stringify({ flightId, seats: 1 }),
    });
    const body = await res.json().catch(() => ({}));
    if (res.ok) {
      setState('done');
      setMessage('Booking confirmed.');
    } else {
      setState('error');
      setMessage(body.error ?? 'Booking failed.');
    }
  };

  return (
    <div className="mt-6 flex items-center gap-3">
      <button
        type="button"
        onClick={confirm}
        disabled={state === 'busy' || state === 'done'}
        className="rounded-lg bg-emerald-600 px-4 py-2 text-sm font-semibold text-white hover:bg-emerald-700 disabled:opacity-60"
      >
        Confirm booking
      </button>
      {message && <p className="text-sm text-slate-700">{message}</p>}
    </div>
  );
}
