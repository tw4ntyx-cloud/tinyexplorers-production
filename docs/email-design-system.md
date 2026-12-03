# Automated email design system

The seven live automated emails use the approved Claude Design package
("Tiny Explorers Email System", `email-system.zip`). That design is the visual
source of truth; this folder implements it as email-safe HTML.

| Code | What it is |
|---|---|
| `backend/email_templates/components.py` | Design tokens and building blocks, ported almost verbatim from the design package's `src/components.py` |
| `backend/email_templates/emails.py` | One builder per email, mapped to the real form fields; every form value is HTML-escaped |
| `backend/email_templates/assets/` | The 30 approved PNGs (384 KB), served by the API |
| `backend/email_service.py` | Sends through Resend (HTML + plain text, headers, Reply-To); never blocks or fails a request |
| `backend/scripts/render_email_previews.py` | Local preview renderer (development only) |
| `backend/tests/test_email_templates.py` | Content, escaping, headers, Resend parameters, asset hosting |

## Live emails

| # | Email | To | Subject | Trigger |
|---|---|---|---|---|
| 1 | Newsletter welcome | subscriber | Welcome to the Tiny Explorers community | new or returning sign-up (never a repeat) |
| 2 | Enrollment inquiry confirmation | family | We've received your enrollment inquiry | `POST /api/enrollment` |
| 3 | Enrollment inquiry notification | hello@ (Reply-To family) | New enrollment inquiry: {parent} ({child age}) | same |
| 4 | General inquiry confirmation | family | We've received your message | `POST /api/inquiry` |
| 5 | General inquiry notification | hello@ (Reply-To family) | New message from {name} | same |
| 6 | Admissions request confirmation | family | Your admissions request has been submitted | `POST /api/admissions` |
| 7 | Admissions request notification | hello@ (Reply-To family) | New admissions request: {parent} ({child}) | same |

From: `Tiny Explorers <hello@tinyexplorersbda.com>` (`FROM_EMAIL`). Every
email has a plain-text part. The welcome email keeps the signed unsubscribe
link (visible in HTML and text) and the RFC 8058 `List-Unsubscribe` /
`List-Unsubscribe-Post` headers.

**Not live (reference only):** the design's Tour confirmation (future concept;
tours stay on Google Calendar and its own notifications) and the system
notification templates. They are not implemented.

## Field mapping

Only real form fields are shown; empty optional rows and empty cards disappear.

- **Enrollment:** parent name, email, phone, child's age, program, ideal start date, "anything we should know?" (message), submitted time, reference.
  The form has no child-name field, so the copy says "your child".
- **General inquiry:** name, email, phone, child age, preferred contact method, message, submitted time, reference.
  The form has no subject field, so the design's subject line is omitted (as the handoff allows). Staff email without a message says so.
- **Admissions:** parent name, email, best way to connect, child name, age or stage, program, start timing, what matters most, next step, submitted time, reference.
  If no child name was given, "your child" is used.

Times are shown in Bermuda local time (`3 December 2026, 10:05 AM AST`).
No response-time promise, phone number, staff names or other unverified
details are added, per the design's "Do not invent" list.

## Images

Emails can only load public https images. They are served by the API itself:
`{API_PUBLIC_URL}/email-assets/<name>.png` (FastAPI `StaticFiles`, no
directory listing). That URL does not change at the domain cutover, so emails
already sent keep their images. `EMAIL_ASSET_BASE_URL` can override the base;
leave it unset. No third-party image host and no base64 images.

## Compromises (email-safe equivalents)

- Outlook for Windows shows square corners and system fonts (accepted in the design). Web fonts load only where mail apps allow; system fallbacks are defined.
- Mobile only: help-card padding 24px → 18px. A long unbroken address overflowed by 3px at 375px; the reference has the same issue.
- `word-break` on quoted messages and the staff "or write to" line, so long words cannot widen the email.
- The staff "or write to" line gets `clear:both`, so on mobile it sits under the Reply button as the design intends. The floated button made it wrap beside the button, in the reference too.
- Staff Reply button shows the first name only (max 20 characters), because a pill button cannot wrap.
- The header subtitle drops `opacity:0.85`: 4.0:1 → 4.8:1 contrast on the blue hero (WCAG AA).

## Preview (development only)

```
cd backend && python scripts/render_email_previews.py /tmp/email-previews
```

This writes 19 HTML/TXT files (full, minimal and stress data for each form
email, plus the welcome). Data is synthetic, nothing is sent, and the database
is never read. Images load from disk. The output folder `backend/email_previews/`
is git-ignored, and no API endpoint exposes previews.

## Verified (2026-12-03)

All 19 variants were rendered in Chromium at 680px and 375px and compared with
the design references. Results: no horizontal overflow, no broken images, no
placeholder leaks, no text under 10px, and axe (WCAG 2 A/AA) 0 violations.
Real mail-app rendering (Gmail, Apple Mail, Outlook) is a manual pre-launch
test.
