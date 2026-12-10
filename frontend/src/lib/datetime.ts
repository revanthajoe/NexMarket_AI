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

/** "Good morning/afternoon/evening" for the viewer's local hour (it used to say morning all day). */
export function greeting(now: Date = new Date()): string {
  const hour = now.getHours();
  if (hour < 5) return "Good evening";
  if (hour < 12) return "Good morning";
  if (hour < 17) return "Good afternoon";
  return "Good evening";
}

/** Local date and time, e.g. "29 Nov 2026, 9:05 pm" (the viewer's own time zone). */
export function formatLocal(value: string | Date | null | undefined): string {
  const d = parseApiDate(value);
  if (Number.isNaN(d.getTime())) return "";
  return d.toLocaleString(undefined, { dateStyle: "medium", timeStyle: "short" });
}

/** The timestamp that matters for a post: when it went out, when it will go out, else when created. */
export function postTimeLabel(post: {
  status: string;
  posted_at?: string | null;
  scheduled_at?: string | null;
  created_at: string;
}): string {
  if (post.posted_at) return `Posted ${formatLocal(post.posted_at)}`;
  if (post.scheduled_at && post.status !== "failed") return `Scheduled for ${formatLocal(post.scheduled_at)}`;
  return `Created ${formatLocal(post.created_at)}`;
}

/**
 * A `<input type="datetime-local">` value ("2026-11-29T21:00") is the viewer's local time with no
 * zone. Send it to the API as an explicit UTC instant, otherwise the server takes it as UTC and a
 * post scheduled for 21:00 in India goes out at 02:30 the next morning.
 */
export function localInputToUtcIso(value: string): string | undefined {
  if (!value) return undefined;
  const d = new Date(value); // a zone-less date-time string is parsed as local time
  return Number.isNaN(d.getTime()) ? undefined : d.toISOString();
}

/** Current local time formatted for a datetime-local input's `min`, rounded to the minute. */
export function localInputNow(now: Date = new Date()): string {
  const pad = (n: number) => String(n).padStart(2, "0");
  return `${now.getFullYear()}-${pad(now.getMonth() + 1)}-${pad(now.getDate())}T${pad(now.getHours())}:${pad(now.getMinutes())}`;
}
