# Newsletter mailing list (MongoDB + Resend)

_Added 2026-12-02._

## How it works

| Step | What happens |
|---|---|
| 1. Sign-up | The website form posts to `POST /api/newsletter` (unchanged). |
| 2. Record | MongoDB `newsletter` collection stores the subscriber. **MongoDB is the authoritative record.** |
| 3. Status | New sign-ups are stored as `status: subscribed`. (The old Google Group newsletter sync has been retired; older records may still say `pending`, which counts as active.) |
| 4. Resend | Right after replying to the visitor, the backend makes the address an active contact in the Resend segment **Tiny Explorers Newsletter**. It updates an existing contact rather than creating a duplicate. |
| 5. Welcome email | Sent once for a new or returning subscriber; never for a repeat sign-up. |

Resend replaced "Audiences" with **Contacts** and **Segments** in November 2025, and the Audiences API is deprecated:
- a contact is a global record keyed by email address;
- its `unsubscribed` flag stops Broadcasts reaching it;
- a Broadcast is sent to a segment.

All Resend calls are server-side, in `backend/resend_audience.py`, using the existing `RESEND_API_KEY`. Nothing is exposed to the frontend.

Each subscriber record carries:
- `resend_sync_status`: `synced` or `pending`;
- `resend_last_result`: `synced`, `failed` or `not_configured`;
- `resend_synced_at`;
- after an unsubscribe: `unsubscribed_at` and `unsubscribe_source` (`admin` or `resend`);
- after a return: `resubscribed_at`.

**A Resend failure never loses a sign-up.** The record is saved first, its `resend_sync_status` is marked `pending`, and the automatic sync retries it.

## Unsubscribe

| Route | Effect |
|---|---|
| **Unsubscribe link in a Broadcast** (main route) | Resend marks the contact unsubscribed, so later Broadcasts skip it. The next sync copies this to MongoDB: `status: unsubscribed`, `unsubscribe_source: resend`. |
| **Link in the welcome email** (`/unsubscribe` page) | MongoDB `status: unsubscribed`, `unsubscribe_source: link`, then the Resend contact is marked unsubscribed. |
| **Staff** (`POST /api/admin/newsletter/unsubscribe`, admin key) | MongoDB `status: unsubscribed`, then the Resend contact is marked unsubscribed. |

Records are never deleted, so the history is kept.

## Resubscribe

If someone who unsubscribed signs up again on the website:
- the same MongoDB record becomes active again (`resubscribed_at`);
- their Resend contact is set back to subscribed;
- one welcome email is sent.

A repeat sign-up from an address that is still active also re-enables the Resend contact. A deliberate sign-up always wins over an older unsubscribe.

## Sync and migration

**The backend runs the sync automatically** about 20 seconds after each start-up (so every deployment migrates existing subscribers), then every 6 hours, retrying every 15 minutes after a failure. A lock in MongoDB (`app_locks`) makes sure only one Cloud Run instance runs it at a time. Nobody needs to handle the admin key for this.

Each sync:
- finds the segment by ID, or by name, and **creates it if missing** (only the sync can create it, never a public request);
- adds every active subscriber not yet synced, which migrates existing subscribers;
- pushes unsynced unsubscribes;
- imports unsubscribes made in Resend.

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

## Sending a newsletter (staff)

1. Resend dashboard → **Broadcasts** → create a new broadcast.
2. Audience: select the segment **Tiny Explorers Newsletter**.
3. From: `hello@tinyexplorersbda.com`. Add the subject and content.
4. Keep the **unsubscribe footer**, or a link to `{{{RESEND_UNSUBSCRIBE_URL}}}`. Resend replaces it with a personal link and skips unsubscribed contacts.
5. Preview, and send a test to a staff address.
6. Send now, or schedule.
7. Before sending, check that `/api/health` shows `newsletter_sync.status: ok` (it syncs automatically every 6 hours).

Do not upload or add contacts by hand in Resend: only people who subscribed on the website should be in the segment.
