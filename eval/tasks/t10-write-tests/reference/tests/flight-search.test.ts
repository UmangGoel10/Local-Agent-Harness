import { describe, it, expect } from 'vitest';
import { buildDateRange, parsePriceRange } from '@/lib/flight-search';

const p = (q: string) => parsePriceRange(new URLSearchParams(q));

describe('buildDateRange', () => {
  it('returns a UTC [start, next day) range for a valid date', () => {
    const r = buildDateRange('2031-05-01')!;
    expect(r.start.toISOString()).toBe('2031-05-01T00:00:00.000Z');
    expect(r.end.toISOString()).toBe('2031-05-02T00:00:00.000Z');
  });
  it('rolls over month ends', () => {
    expect(buildDateRange('2031-01-31')!.end.toISOString()).toBe('2031-02-01T00:00:00.000Z');
  });
  it('rejects impossible dates', () => {
    expect(buildDateRange('2031-02-30')).toBeNull();
    expect(buildDateRange('2031-13-01')).toBeNull();
  });
  it('requires zero-padded YYYY-MM-DD with nothing after it', () => {
    expect(buildDateRange('2031-5-1')).toBeNull();
    expect(buildDateRange('2031-05-01T10:00')).toBeNull();
    expect(buildDateRange('2031-05-01x')).toBeNull();
    expect(buildDateRange('')).toBeNull();
  });
});

describe('parsePriceRange', () => {
  it('reads explicit min and max', () => expect(p('minPrice=100&maxPrice=300')).toEqual({ minPrice: 100, maxPrice: 300 }));
  it('keeps an explicit minPrice of 0', () => expect(p('minPrice=0')).toEqual({ minPrice: 0, maxPrice: undefined }));
  it('parses compact ranges with -, : and ,', () => {
    expect(p('priceRange=100-300')).toEqual({ minPrice: 100, maxPrice: 300 });
    expect(p('priceRange=100:300')).toEqual({ minPrice: 100, maxPrice: 300 });
    expect(p('priceRange=100,300')).toEqual({ minPrice: 100, maxPrice: 300 });
  });
  it('explicit params win over the compact range', () => expect(p('minPrice=150&priceRange=100-300')).toEqual({ minPrice: 150, maxPrice: 300 }));
  it('drops NaN values', () => expect(p('minPrice=abc&maxPrice=xyz')).toEqual({ minPrice: undefined, maxPrice: undefined }));
  it('clamps a negative min to 0 and drops a negative max', () => {
    expect(p('minPrice=-50')).toEqual({ minPrice: 0, maxPrice: undefined });
    expect(p('maxPrice=-50')).toEqual({ minPrice: undefined, maxPrice: undefined });
  });
  it('swaps min and max when reversed', () => expect(p('minPrice=500&maxPrice=100')).toEqual({ minPrice: 100, maxPrice: 500 }));
});
