/**
 * The API serialises timestamps as naive UTC ("2026-11-29T02:14:19"), with no zone suffix.
 * `new Date()` reads such a string as LOCAL time, which made a campaign created seconds ago show as
 * "about 6 hours ago" in India (UTC+5:30). Treat a zone-less string as UTC.
 */
export function parseApiDate(value: string | Date | null | undefined): Date {
  if (value instanceof Date) return value;
  if (!value) return new Date(NaN);
  const hasZone = /(Z|[+-]\d{2}:?\d{2})$/i.test(value);
  return new Date(hasZone ? value : `${value}Z`);
}
