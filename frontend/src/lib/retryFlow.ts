import { ApiError } from "@/lib/api";

export type RetryOutcome = "retried" | "cancelled";

/**
 * Retry a failed post without ever sending the duplicate-risk acknowledgement on its own.
 *
 * The first attempt is a plain retry. Only if the backend answers 409 (delivery unconfirmed: the platform may
 * already have published the post) do we ask the user, and only an explicit "yes" sends the acknowledgement.
 * Any other error is passed on unchanged.
 */
export async function retryWithAcknowledgement<T>(
  retry: (postId: string, acknowledgeDuplicateRisk?: boolean) => Promise<T>,
  postId: string,
  askUser: (detail: string) => Promise<boolean>,
): Promise<RetryOutcome> {
  try {
    await retry(postId, false);
    return "retried";
  } catch (error) {
    if (!(error instanceof ApiError) || error.status !== 409) throw error;
    if (!(await askUser(error.message))) return "cancelled";
    await retry(postId, true);
    return "retried";
  }
}
