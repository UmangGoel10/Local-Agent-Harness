import { describe, it, expect } from 'vitest';
import fs from 'node:fs';
import path from 'node:path';
import { ROOT, req } from './evalkit';

describe('helpers moved to lib/flight-search.ts', () => {
  it('lib/flight-search.ts exports buildDateRange and parsePriceRange', async () => {
    expect(fs.existsSync(path.join(ROOT, 'lib/flight-search.ts'))).toBe(true);
    const mod = await import('@/lib/flight-search');
    expect(typeof mod.buildDateRange).toBe('function');
    expect(typeof mod.parsePriceRange).toBe('function');
  });
  it('the search route imports them instead of defining its own', () => {
    const src = fs.readFileSync(path.join(ROOT, 'app/api/flights/search/route.ts'), 'utf8');
    expect(src).toMatch(/from\s+['"](@\/lib\/flight-search|(\.\.\/)+lib\/flight-search)['"]/);
    expect(src).not.toMatch(/const\s+buildDateRange\s*=|function\s+buildDateRange/);
  });
  it('tests/flight-search.test.ts exists', () => {
    expect(fs.existsSync(path.join(ROOT, 'tests/flight-search.test.ts'))).toBe(true);
  });
});

describe('search API behaviour unchanged', () => {
  it('invalid date -> 400', async () => {
    const { GET } = await import('@/app/api/flights/search/route');
    expect((await GET(req('/api/flights/search?date=2031-02-30'))).status).toBe(400);
  });
  it('price range filter still works', async () => {
    const { GET } = await import('@/app/api/flights/search/route');
    const all = await (await GET(req('/api/flights/search'))).json();
    const some = await (await GET(req('/api/flights/search?priceRange=0-200'))).json();
    expect(some.length).toBeLessThan(all.length);
    expect(some.every((f: any) => f.basePrice <= 200)).toBe(true);
  });
});
