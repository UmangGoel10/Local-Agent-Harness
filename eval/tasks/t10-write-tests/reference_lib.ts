// Reference extraction of the helpers from app/api/flights/search/route.ts (behaviour identical).
// Mutation testing swaps this file for mutants; the agent's tests must pass on this and fail on mutants.
export const buildDateRange = (dateParam: string) => {
  const match = dateParam.match(/^(\d{4})-(\d{2})-(\d{2})$/);
  if (!match) return null;

  const year = Number(match[1]);
  const month = Number(match[2]);
  const day = Number(match[3]);
  const start = new Date(Date.UTC(year, month - 1, day, 0, 0, 0, 0));

  if (
    Number.isNaN(start.getTime()) ||
    start.getUTCFullYear() !== year ||
    start.getUTCMonth() !== month - 1 ||
    start.getUTCDate() !== day
  ) {
    return null;
  }

  const end = new Date(Date.UTC(year, month - 1, day + 1, 0, 0, 0, 0));
  return { start, end };
};

export const parsePriceRange = (searchParams: URLSearchParams) => {
  const minPriceParam = searchParams.get('minPrice');
  const maxPriceParam = searchParams.get('maxPrice');
  const compactRange = searchParams.get('priceRange');

  let minPrice = minPriceParam ? Number(minPriceParam) : undefined;
  let maxPrice = maxPriceParam ? Number(maxPriceParam) : undefined;

  if (compactRange) {
    const [minRaw = '', maxRaw = ''] = compactRange.split(/[-:,]/).map((part) => part.trim());
    if (minPrice === undefined && minRaw) minPrice = Number(minRaw);
    if (maxPrice === undefined && maxRaw) maxPrice = Number(maxRaw);
  }

  if (minPrice !== undefined && Number.isNaN(minPrice)) minPrice = undefined;
  if (maxPrice !== undefined && Number.isNaN(maxPrice)) maxPrice = undefined;
  if (minPrice !== undefined && minPrice < 0) minPrice = 0;
  if (maxPrice !== undefined && maxPrice < 0) maxPrice = undefined;

  if (minPrice !== undefined && maxPrice !== undefined && minPrice > maxPrice) {
    [minPrice, maxPrice] = [maxPrice, minPrice];
  }

  return { minPrice, maxPrice };
};
