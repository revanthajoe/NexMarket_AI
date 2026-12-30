# Social Media Integration

## Supported platforms

`SUPPORTED_PLATFORMS` in `backend/app/services/posting/posting_service.py`:
Instagram, Facebook, Telegram, WhatsApp. (LinkedIn and Twitter/X adapters
existed briefly during development and were removed — not enough demand to
justify maintaining four platform integrations plus two more.)

## Adapter pattern

Every platform implements the same `SocialPlatformAdapter` interface
(`backend/app/services/posting/adapters.py`):

```python
class SocialPlatformAdapter(ABC):
    async def post(self, payload: PostPayload) -> PostResult: ...
    async def fetch_metrics(self, platform_post_id: str) -> PostMetrics: ...
    async def health_check(self) -> bool: ...
```

`posting_service._get_adapter(platform)` picks the concrete adapter:

- `SOCIAL_MODE=mock` → always `MockAdapter`, regardless of credentials.
- `SOCIAL_MODE=live` but a platform's required env vars aren't all set →
  that platform is refused with a clear error (`LIVE mode enabled but
  credentials missing ... Silent fallback to mock is prohibited`); nothing is
  sent and nothing is reported as posted. Platforms that *are* configured
  still publish.
- `SOCIAL_MODE=live` additionally needs `LIVE_PUBLISHING_ENABLED=true`
  (server-side gate, default off). The unattended n8n pipeline also needs
  `AUTO_PUBLISH_LIVE=true`.
- Otherwise the real adapter, constructed with that platform's credentials.

## Per-platform credentials

`_credentials_present()` in `posting_service.py` is the single source of
truth for what each platform needs — kept here in sync with it:

| Platform | Required env vars |
|---|---|
| Instagram | `META_ACCESS_TOKEN`, `META_IG_USER_ID` |
| Facebook | `META_ACCESS_TOKEN`, `META_PAGE_ID` |
| Telegram | `TELEGRAM_BOT_TOKEN`, `TELEGRAM_CHAT_ID` |
| WhatsApp | `WHATSAPP_ACCESS_TOKEN`, `WHATSAPP_PHONE_NUMBER_ID`, `WHATSAPP_RECIPIENT` |

All of these live in `backend/.env` only — never committed, never sent to the
frontend, never logged. `TelegramAdapter`'s error formatting explicitly
redacts the bot token before it can reach a log line or an API error message.

## Media URLs

Instagram, Facebook, and WhatsApp fetch posted media **server-side** — the
platform's own servers make an outbound request to whatever image URL you
give them, so `http://localhost:8000/...` never works for them. `PUBLIC_MEDIA_BASE_URL`
(falling back to `STATIC_BASE_URL` when unset) must be a URL reachable from
the public internet — a real domain in front of the backend, or a tunnel
(ngrok, etc.) during testing.

The studio loads poster files through its owner-session proxy. Existing
`/static/posters/<file>` URLs require a delivery grant, so draft and revision
URLs cannot be opened anonymously. Live Instagram, Facebook and WhatsApp
publishing issues a one-hour signed HTTPS URL for the selected file. Point
`PUBLIC_MEDIA_BASE_URL` at the backend's `/static` prefix or the signed-only
`backend/scripts/serve_posters.py` tunnel target. The tunnel target needs the
same `APP_API_KEY` as the backend. Keep delivery query strings out of any
reverse-proxy access logs. If the
result is still a localhost / private address, or not `https`, the post is
refused **before** any platform call (a definite failure, retryable once the
URL is fixed); see `public_image_url()` in `app/services/posting/meta.py`.

Telegram is the one exception: `TelegramAdapter` uploads the image as
multipart form bytes directly, so it never needs a fetchable URL and works
even on `localhost`.

## Connecting Instagram and Facebook (Meta)

One Page access token serves both platforms (`META_ACCESS_TOKEN`). Use a
**test Facebook Page** and a **test Instagram account switched to Professional
(Business or Creator)** and linked to that Page first; the API cannot publish to
a personal or private Instagram account.

1. Create the Page and the Professional Instagram account; link them
   (Page settings -> Linked accounts).
2. Create a Meta developer app (Business type); add Facebook Login for
   Business and the Instagram product. Keep it in **Development mode**: people
   with a role on the app can use the permissions below without App Review.
   Posting for other people's accounts later needs App Review and business
   verification.
3. Permissions for testing: `pages_show_list`, `pages_read_engagement`,
   `pages_manage_posts`, `instagram_basic`, `instagram_content_publish`, plus
   `instagram_manage_insights` and `read_insights` for metrics.
4. Generate a user token with those permissions, exchange it for a
   **long-lived user token**, then fetch the **Page access token** from it (a
   Page token derived from a long-lived user token does not expire on its own).
5. Collect the IDs: `META_PAGE_ID` (the Page), `META_IG_USER_ID` (the Instagram
   Business account linked to it), plus `META_APP_ID` and `META_APP_SECRET`
   (used only for the token check below).
6. Put the five values in `backend/.env` yourself. They are never shown in the
   app or in logs. To publish for real also set `SOCIAL_MODE=live` and
   `LIVE_PUBLISHING_ENABLED=true`, and a public `PUBLIC_MEDIA_BASE_URL`.

Settings: `META_GRAPH_VERSION` (default `v26.0`; the Graph API retires old
versions, change it here), `INSTAGRAM_AI_LABEL` (default `true`: Instagram posts
carry Meta's "AI info" label via the `is_ai_generated` container option; set
`false` if Meta rejects the parameter).

Pre-flight checks (live mode, before anything is sent): Instagram needs an
image, a caption of at most 2,200 characters, at most 30 hashtags, an image at
least 320px wide and an aspect ratio between 4:5 and 1.91:1 (measured on the
poster file). These limits are constants in `app/services/posting/meta.py`;
the accepted ratio range comes from third-party guides and is confirmed
against the real API in the live test. Poster formats that fall outside it (for
example a 9:16 story) are refused with a clear message.

**Connected accounts** (Settings page, read-only): for live, configured
Instagram and Facebook it shows which account the token reaches, whether the
token is valid, when it expires and which permissions it has (Graph
`debug_token`), and Instagram's remaining publishing quota
(`content_publishing_limit`). No token is ever returned or logged. Meta's own
pages disagree on Instagram's daily cap (25, 50 and 100 all appear), so the
real remaining quota is read from the API; NexMarket's own cap
(`LIVE_POST_DAILY_CAP`) still applies.

Tokens can be invalidated (password change, permission removal). Renew by
repeating steps 4 and 6; the Connected accounts panel shows validity and expiry.

## Independence guarantee

Publishing to several platforms in one call never lets one platform's
failure affect another's. This is a property of two shared methods on
`SocialPostingService` (`backend/app/services/posting/posting_service.py`):

```python
async def create_posts_for_platforms(self, db, campaign_id, platforms, ...):
    """One SocialPost row per platform, already committed as status='posting'."""

async def publish_platforms(self, db, posts, text, image_url=None):
    """Publish each row in turn; a per-platform except swallows failures —
    this must never raise, or one platform's error stops the rest."""
```

Both call sites use these instead of duplicating the loop:

- `POST /posting/campaign/{campaign_id}/publish` — the standalone multi-platform endpoint.
- The n8n pipeline's `"post"` step (`n8n_webhooks.run_pipeline`) — see
  [n8n-workflow.md](n8n-workflow.md).

Each platform's outcome lives entirely on its own `SocialPost.status` row
(`posted` / `failed` / `posting` / `pending` / `scheduled`) — there is no
combined "campaign post status" to be wrong.

## Live vs. mock

`SocialPost.is_mock` and `AnalyticsEvent.is_mock` mark every row produced by
`MockAdapter`, and the frontend renders a `mock` badge wherever that's true
(`PostingTab`'s post-history list). This is the only UI distinction between
live and mock — there is no separate "demo mode" concept to maintain.

## Honesty notes

Instagram and Facebook live publishing has NOT yet been verified against the
real Meta API in this repository (the code paths, pre-flight checks and status
calls are covered by tests with mocked HTTP). Open questions settled only by the
first live test: whether Instagram accepts PNG posters or needs a JPEG copy,
the exact accepted aspect-ratio range, and how Graph `v26.0` responds to these
calls. Telegram is the only platform exercised live so far. Verifying a live
platform requires real credentials and a publicly reachable
`PUBLIC_MEDIA_BASE_URL`, neither of which this repository can supply for you.
## Campaign link tracking

Set a campaign's **Campaign link** to the HTTPS landing page and set the backend's
`TRACKING_BASE_URL` to the public HTTPS origin that forwards `/r/` to FastAPI.
If you configure `POST_LINK_ALLOWLIST`, include the tracking host and destination host.
Each live post retains its selected destination. The redirect has no user-supplied destination parameter,
and it counts requests by post and UTC day. Known prefetch requests are excluded. Platform clicks and
tracked clicks appear separately in Analytics and campaign reports. A tracked click by itself cannot
provide CTR, reach, or an impression.
