# Posting delivery guarantees

**Nothing here is exactly-once.** No platform we post to offers an idempotency key for publishing, so the
code cannot promise a post is published exactly once. What it does promise is narrower:

- A post is never **automatically** re-sent after an *ambiguous* failure unless the platform confirmed it
  was not published.
- Anything that cannot be confirmed is parked as **unconfirmed** and needs a person to acknowledge the
  duplicate risk before it is retried.

## What counts as ambiguous

The request may have reached the platform even though we did not get a clean answer: a read/write
timeout, a protocol error, an HTTP 5xx or 408, a crash or restart while a post was `posting`, or an
unexpected error after the request was sent.

**Not** ambiguous (safe to retry): the connection was refused or timed out before sending, the platform
rejected the request (4xx, Telegram `ok: false`), or — for Instagram — anything before `media_publish`.

## What happens after an ambiguous failure

| Platform | Reconciliation before any retry |
|---|---|
| Instagram | Reads the container's `status_code`. `PUBLISHED` → recorded as posted (no re-send). `FINISHED`/`IN_PROGRESS` → not published, retried **with the same container**. `ERROR`/`EXPIRED` → not published, retried with a new container. Lookup fails → unconfirmed. |
| Facebook | Looks for a recent page post with the same text. Found → recorded as posted. Not found → **unconfirmed** (absence cannot be proven). |
| Telegram | The Bot API has no lookup for sent messages → unconfirmed. |
| WhatsApp | The Cloud API has no lookup we can use → unconfirmed. |

Not verified against Meta's documentation: what a second `media_publish` on an already-published
container does. The Instagram flow therefore checks the container first and does not rely on it.

## Unconfirmed posts

The post stays `failed`, with `response_payload.delivery = "unconfirmed"` and an error message saying
so. Posts interrupted by a restart are marked the same way.

- `POST /api/v1/posting/retry/{id}` returns **409** until the request carries
  `?acknowledge_duplicate_risk=true`. Check the platform first.
- A repeated `POST /api/v1/posting/publish` for the same content returns the existing post and does not
  re-send it.
