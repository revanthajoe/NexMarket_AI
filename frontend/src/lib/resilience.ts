import type { SocialPost } from "@/lib/api";

/** Consecutive failed status polls after which the pipeline spinner gives up instead of spinning forever. */
export const MAX_POLL_FAILURES = 5;

/** How many times a row still "posting" is re-read after a publish (the backend may commit after it answers). */
export const MAX_SETTLE_ATTEMPTS = 6;

export function shouldGiveUpPolling(consecutiveFailures: number): boolean {
  return consecutiveFailures >= MAX_POLL_FAILURES;
}

/** True while a post is mid-flight, so a stale read can be refreshed shortly afterwards. */
export function hasInFlightPost(posts: Pick<SocialPost, "status">[]): boolean {
  return posts.some((post) => post.status === "posting");
}

/** A publish call can return 200 with rows that failed; say so instead of reporting success. */
export function failedPublishMessage(rows: Pick<SocialPost, "platform" | "status" | "error_message">[]): string | null {
  const failed = rows.filter((row) => row.status === "failed");
  if (failed.length === 0) return null;
  const names = failed.map((row) => row.platform).join(", ");
  const reason = failed.find((row) => row.error_message)?.error_message;
  return `${names} did not publish${reason ? `: ${reason}` : ""}`;
}

/** A 401 from the same-origin proxy means the owner session is gone. */
export const SESSION_EXPIRED_MESSAGE = "Your session has expired. Please sign in again.";
