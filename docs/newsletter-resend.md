# Newsletter mailing list (MongoDB + Resend)

_Added 2026-12-02. Signed unsubscribe links and one-click unsubscribe added 2026-12-03. Reliable welcome delivery added 2026-12-04._

## How it works

| Step | What happens |
|---|---|
| 1. Sign-up | The website form posts to `POST /api/newsletter` (unchanged). |
| 2. Record | MongoDB `newsletter` collection stores the subscriber. **MongoDB is the authoritative record.** |
| 3. Status | New sign-ups are stored as `status: subscribed`. (The old Google Group newsletter sync has been retired; older records may still say `pending`, which counts as active.) |
| 4. Resend | During the request (bounded, 20 s), the backend makes the address an active contact in the Resend segment **Tiny Explorers Newsletter**. It updates an existing contact rather than creating a duplicate, and recreates one that was deleted in Resend. |
| 5. Welcome email | Sent once per subscription period (a new sign-up, or a deliberate re-sign-up after unsubscribing), during the request, in parallel with step 4. Never for a repeat sign-up. See [Welcome email delivery](#welcome-email-delivery). |
| 6. Public reply | Always the same neutral `{"success": true, "message": "Thanks for subscribing!"}` (HTTP 201), whether the address is new, already subscribed or returning, so the form cannot be used to find out who is on the list. |

Resend replaced "Audiences" with **Contacts** and **Segments** in November 2025, and the Audiences API is deprecated:
- a contact is a global record keyed by email address;
- its `unsubscribed` flag stops Broadcasts reaching it;
- a Broadcast is sent to a segment.

All Resend calls are server-side, in `backend/resend_audience.py`, using the existing `RESEND_API_KEY`. Nothing is exposed to the frontend.

Each subscriber record carries:
- `resend_sync_status`: `synced` or `pending`;
- `resend_last_result`: `synced`, `failed` or `not_configured`;
- `resend_synced_at`;
- after an unsubscribe: `unsubscribed_at` and `unsubscribe_source` (`link`, `one_click`, `admin` or `resend`);
- after a return: `resubscribed_at`, and `reactivation_pending: true` until Resend has been told about the return.

**A Resend failure never loses a sign-up.** The record is saved first, its `resend_sync_status` is marked `pending`, and the automatic sync retries it.

## Welcome email delivery

**Why it changed (2026-12-04).** The welcome email had been moved to run after the response (FastAPI background task). Cloud Run gives a container CPU only while a request is open, so the send crawled after the response: it timed out at 10 s, sometimes still arrived late, and sometimes failed outright (a TLS error). A failed send was logged and forgotten.

**Now:**
- The subscriber record stores the welcome state **before** anything is sent:
  - `welcome_status`: `pending`, `sent`, `failed` or `not_configured`;
  - `welcome_idempotency_key`: `newsletter-welcome/<record id>/<subscription start>`;
  - `welcome_attempts`, `welcome_first_attempt_at`, `welcome_last_attempt_at`, `welcome_last_result`;
  - `welcome_sent_at` and `welcome_email_id` (Resend's id) once confirmed.
- The first attempt runs **inside the sign-up request** (CPU allocated). It is a direct HTTPS call to Resend with a real 15 s limit (`WELCOME_SEND_TIMEOUT_SECONDS`) and the `Idempotency-Key` header.
- If the attempt is not confirmed (timeout, network or TLS error, HTTP 429/5xx/401/403, or 409 "concurrent request"), the record stays `pending`. It is retried:
  - every 5 minutes, and 30 seconds after every start-up, by the backend itself;
  - by `POST /api/admin/newsletter/sync`;
  - when the same person signs up again.
- **No duplicates.** Every retry uses the same idempotency key. If Resend accepted an earlier attempt whose reply was lost, it returns that original result and sends nothing new. An atomic claim on `welcome_attempts` stops two requests or instances from making the same attempt, and attempts are at least 60 s apart.
- Retries stop before Resend's 24-hour idempotency window ends (23 h, `WELCOME_RETRY_WINDOW_SECONDS`) or after 10 attempts (`WELCOME_MAX_ATTEMPTS`). The record is then marked `failed` and an error is logged, rather than risking a duplicate.
- A request Resend itself rejects (e.g. HTTP 422, an invalid address) is marked `failed` and not retried.
- **Opt-outs win.** An unsubscribed record is never sent a welcome, including a pending one, whether the opt-out was made on the website, by staff, or in Resend.
- Records created before 2026-12-04 have no `welcome_status`. Whether they received a welcome is unknown, so a repeat sign-up does not send one. Only unsubscribing and signing up again starts a new welcome.
- The public reply stays the same whatever happens to the email. The subscription itself has succeeded.

Logs show only a masked address (`p***@example.com`) and record ids.

## Contact deleted in Resend

Deleting a contact in the Resend dashboard is **not** an unsubscribe: no opt-out is recorded, so MongoDB, the application's record, still says subscribed.
- A new sign-up by that person recreates the contact (no second welcome if this subscription's welcome was already sent).
- The automatic sync also finds active subscribers whose contact is missing and recreates them (`recreated_missing_contacts` in the summary). It never re-enables a contact that is marked unsubscribed in Resend.
- To remove someone from the list, unsubscribe them (`POST /api/admin/newsletter/unsubscribe`, or their own link). Don't delete them in Resend.

## Unsubscribe

| Route | Effect |
|---|---|
| **Unsubscribe link in a Broadcast** (main route for newsletters) | Resend's own link. Resend marks the contact unsubscribed, so later Broadcasts skip it. The next sync copies this to MongoDB: `status: unsubscribed`, `unsubscribe_source: resend`. |
| **Link in the welcome email** → website `/unsubscribe?token=…` | The page checks the link (read-only), then asks for one click. MongoDB `status: unsubscribed`, `unsubscribe_source: link`, then the Resend contact is marked unsubscribed. |
| **One-click from the mail app** (`List-Unsubscribe` header, RFC 8058) | Gmail/Apple Mail "Unsubscribe" button posts to `POST /api/newsletter/unsubscribe/one-click?token=…` on the API. Same effect, `unsubscribe_source: one_click`. |
| **Staff** (`POST /api/admin/newsletter/unsubscribe`, admin key) | MongoDB `status: unsubscribed`, then the Resend contact is marked unsubscribed. |

Records are never deleted, so the history is kept.

### Signed links (no admin key, no email address)

The welcome email's link carries a token `v1.<subscriber id>.<signature>`. The signature is an HMAC-SHA256 of the record id, made with a server-side key (`backend/newsletter_tokens.py`):
- the key is `NEWSLETTER_UNSUBSCRIBE_SECRET` if set, otherwise derived one-way from the existing `ADMIN_API_KEY`, so **production needs no new secret** and the admin key itself never appears in a link or the browser;
- a token contains no email address; an edited or forged token fails the signature check (constant-time compare);
- links are stable: every link ever sent to a subscriber keeps working, including after they resubscribe;
- rotating `ADMIN_API_KEY` (or setting/changing `NEWSLETTER_UNSUBSCRIBE_SECRET`) invalidates links already sent. People can still use Resend's Broadcast link, their mail app's button, or email `hello@tinyexplorersbda.com`;
- tokens issued before 2026-12-03 (random, stored only as a SHA-256 hash) are still accepted.

Public endpoints (rate limited, no admin key):

| Endpoint | Purpose | Reply |
|---|---|---|
| `GET /api/newsletter/unsubscribe?token=` | Read-only check used by the page before showing the button | `{"status": "subscribed" \| "unsubscribed" \| "invalid"}` |
| `POST /api/newsletter/unsubscribe` `{"token"}` | Unsubscribe (idempotent) | `status`: `unsubscribed`, `already_unsubscribed` or `invalid` |
| `POST /api/newsletter/unsubscribe/one-click?token=` | RFC 8058 one-click from mail apps | 200, or 400 for an invalid token |

Replies never contain an email address. Distinguishing a valid from an invalid token is safe because a token cannot be guessed and does not identify anyone. The page needs a click (not just a visit) so that email security scanners, which open links automatically, cannot unsubscribe anyone.

If Resend is unreachable at that moment, the unsubscribe still counts in MongoDB (`resend_sync_status: pending`). A repeat click or the automatic sync pushes it to Resend.

## Resubscribe

If someone who unsubscribed signs up again on the website form:
- the same MongoDB record becomes active again (`resubscribed_at`, `reactivation_pending: true`);
- their Resend contact is set back to subscribed (then `reactivation_pending: false`);
- one welcome email is sent (a new subscription period, with a new idempotency key).

**Only a deliberate sign-up on the website reactivates a contact.** The background sync never does: before adding an unsynced active subscriber it checks Resend, and if that person unsubscribed in Resend (for example from a Broadcast) it records the opt-out in MongoDB instead (`unsubscribe_source: resend`). The one exception is a record with `reactivation_pending: true`, i.e. a website re-sign-up whose immediate Resend update failed.

## Sync and migration

**The backend runs the sync automatically** about 20 seconds after each start-up (so every deployment migrates existing subscribers), then every 6 hours, retrying every 15 minutes after a failure. A lock in MongoDB (`app_locks`) makes sure only one Cloud Run instance runs it at a time. Nobody needs to handle the admin key for this.

Each sync:
- finds the segment by ID, or by name, and **creates it if missing** (only the sync can create it, never a public request);
- adds every active subscriber not yet synced, which migrates existing subscribers;
- pushes unsynced unsubscribes;
- imports unsubscribes made in Resend (and never reactivates them, see above);
- recreates active subscribers' contacts that were deleted in Resend (see above).

It never sends email. Pending welcome emails are retried separately (see above).

`/api/health` shows the coarse outcome, with no counts or addresses: `newsletter_sync.status` is one of
- `ok`;
- `partial` (some records failed and will be retried);
- `resend_access_denied` (the API key lacks Contacts access: replace it with a Full access key);
- `segment_unavailable`;
- `waiting_for_database`;
- `not_configured`;
- `not_started`.

`POST /api/admin/newsletter/sync` (admin key only, no public route) runs one batch on demand, and `GET /api/admin/diagnostics` shows full counts. Set `NEWSLETTER_AUTO_SYNC=false` to switch the automatic sync off.

It is safe to run repeatedly. It never deletes anything, and it paces requests to stay under Resend's rate limit. Each call handles up to 100 records needing work (`RESEND_SYNC_BATCH`); call it again while the response says `more_to_do: true`.

```bash
# Run from a trusted machine; never paste the key into chat or a document.
curl -X POST https://<cloud-run-url>/api/admin/newsletter/sync -H "X-Admin-Key: $ADMIN_API_KEY"
```

The response's `resend` block reports:
- `configured`, `segment_found`;
- `added_or_updated`, `unsubscribed_in_resend`, `unsubscribes_imported_from_resend`;
- `failed`.

## Configuration (Cloud Run → service `tinyexplorers-production` → Edit & deploy new revision → Variables & Secrets)

| Variable | Value | Secret? |
|---|---|---|
| `RESEND_API_KEY` | Existing. Must be a **Full access** key: a "Sending access" key cannot manage contacts. | Yes |
| `RESEND_NEWSLETTER_SEGMENT_ID` | Optional. The segment's ID from the Resend dashboard. | No |
| `RESEND_NEWSLETTER_SEGMENT_NAME` | Optional; default `Tiny Explorers Newsletter` | No |
| `WEBSITE_URL` | Website origin + base path used for the `/unsubscribe` link and other email links. Default: the GitHub Pages preview. At launch: `https://tinyexplorersbda.com` | No |
| `API_PUBLIC_URL` | Public API URL used for the one-click unsubscribe header. Default: the current Cloud Run URL | No |
| `NEWSLETTER_UNSUBSCRIBE_SECRET` | Optional. Leave unset to derive the link key from `ADMIN_API_KEY`. Setting it later invalidates links already sent | Yes |

## Sending a newsletter (staff)

1. Resend dashboard → **Broadcasts** → create a new broadcast.
2. Audience: select the segment **Tiny Explorers Newsletter**.
3. From: `hello@tinyexplorersbda.com`. Add the subject and content.
4. Keep the **unsubscribe footer**, or a link to `{{{RESEND_UNSUBSCRIBE_URL}}}`. Resend replaces it with a personal link and skips unsubscribed contacts.
5. Preview, and send a test to a staff address.
6. Send now, or schedule.
7. Before sending, check that `/api/health` shows `newsletter_sync.status: ok` (it syncs automatically every 6 hours).

Do not upload or add contacts by hand in Resend: only people who subscribed on the website should be in the segment.
