# Changelog

All notable changes to this project are recorded here. Dates are UTC.
History before this file existed is summarised from `git log`.

## [Unreleased]

### Fixed (2026-12-04)
- **Newsletter welcome emails were not reliably sent.** Since 2026-12-03 the welcome was sent after the response (background task). On Cloud Run the container gets almost no CPU then, so sends timed out (10 s), sometimes arrived late, and sometimes failed (TLS error); failures were not retried.
  - The welcome is now sent during the sign-up request, through a direct Resend call with a real timeout and an `Idempotency-Key`.
  - Its state is stored on the subscriber record. An unconfirmed send is retried (every 5 min, after each start-up, by the admin sync, or on a repeat sign-up) with the same key, so an email Resend already accepted is never sent twice. Retries stop inside Resend's 24 h idempotency window.
  - Unsubscribed people are never sent a welcome.
  - The Resend contact sync also runs during the request (bounded).
- **Contacts deleted in Resend** while still subscribed in MongoDB are recreated by sign-up and by the automatic sync. A deletion is not treated as an unsubscribe, and real Resend opt-outs are still respected.
- Docs: `docs/newsletter-resend.md` ("Welcome email delivery", "Contact deleted in Resend").

### Fixed (2026-12-03)
- **Enrollment Inquiry could not be submitted** when opened from the footer, the Programs section button or the Adventures page: those buttons passed their click event as the "program", which the browser could not send, so no request was made ("Could not submit. Please try again."). Only a program name can now preselect a program. Regression test added.
- Removed the unapproved "within one business day" reply promise from the enrollment, inquiry and admissions forms, their success messages, the Admissions and Parents pages and the API success messages. (Complaint-procedure timelines in the policies are unchanged.)

### Final pre-launch implementation (2026-12-03)
- **Approved email designs implemented.** The seven automated emails (newsletter welcome; enrollment, general inquiry and admissions confirmations for families and notifications for staff) now use the approved Claude Design email system: table-based, inline-styled, 600px, mobile-responsive, with HTML and plain-text parts. Code: `backend/email_templates/`. Staff notifications have Reply-To set to the family. Only real form fields are shown; empty rows disappear; all input is escaped. No response-time promise. Times are in Bermuda local time (`tzdata` added).
- Email images are served by the API at `/email-assets/` (stable across the domain cutover; no third-party host).
- Dev-only preview renderer: `backend/scripts/render_email_previews.py` (synthetic data, never sends).
- **Newsletter sign-up no longer reveals who is subscribed:** new, already-subscribed and returning addresses get the same reply; the footer always shows the same success message. Still no duplicate records and no second welcome email; returning subscribers are still reactivated.
- **Privacy policy:** the outdated Google Group newsletter wording is replaced with the approved Resend wording.
- Docs: `docs/email-design-system.md`; `EMAIL_ASSET_BASE_URL` in `backend/.env.example` and `docs/deployment/LAUNCH_SETTINGS.md` (leave unset).

### Final pre-launch engineering pass (2026-12-03)
- **Newsletter unsubscribe, rebuilt.** Signed links (`v1.<id>.<HMAC>`, key derived from the existing admin key; no new secret, no admin key in the browser), stable across resubscription; legacy hashed tokens still work. Read-only status check before a one-click confirm, so mail scanners cannot unsubscribe anyone. Friendly "already unsubscribed" on repeat; friendly message for invalid or edited links. RFC 8058 one-click `List-Unsubscribe` headers. If Resend is down the unsubscribe still counts and is retried.
- **The sync never resurrects an opt-out.** Before adding an unsynced subscriber it checks Resend and imports an unsubscribe made there; only a deliberate website sign-up reactivates (`reactivation_pending`).
- **Welcome email redesigned:** branded, table-based HTML that works in mail apps, a plain-text part, the tagline, a visible unsubscribe link and `hello@tinyexplorersbda.com`. Email subjects are stripped of line breaks.
- New `/unsubscribe` page states: checking, ready, done, already, invalid, error.
- React Router v7 future flags enabled (removes console deprecation warnings); frontend tests run without act()/deprecation warnings.
- Docs: `docs/newsletter-resend.md`, `docs/deployment/LAUNCH_SETTINGS.md`, `backend/.env.example` (`API_PUBLIC_URL`, `NEWSLETTER_UNSUBSCRIBE_SECRET`).

### Launch candidate (2026-12-02)
- `main` is now the launch candidate, reconciled from the development branch. See `docs/LAUNCH_CANDIDATE_RECONCILIATION.md` for what moved and what was kept back.
- Newsletter: Resend Contacts/Segments with automatic sync after each deploy and every 6 hours. The Google Group newsletter sync is retired.
- The backend retries the MongoDB connection if it was down at start-up; `/api/health` reports coarse database and newsletter states.
- dnspython 2.9.2.
- Kept on the dev branch, not shipped: form privacy notices (owner-pending), the enquiry outcome endpoint, the retention job, the daily summary template and the staging-only tooling.

### Fixed (2026-11-13)
- **Accessibility: text colour contrast meets WCAG AA.** Text uses deeper "ink" shades of each brand colour (orange #C2410C, green #15803D, blue #2563EB, amber #B45309); orange buttons use dark text; decorative numerals are drawn with CSS. axe-core (WCAG 2 A/AA and best practice), 10 pages × desktop/mobile: 325 → 0. The accessibility statement is updated to match. A guard test blocks bright brand colours being used for text. Owners can still revert (Owner Review Package v2.1, Doc 01 Q11).

### Added (2026-11-12: staging and pre-launch work not waiting on owners or legal review)
- **Private staging copy** (`.devcontainer/start-staging.sh`, port 4000): the production build of this branch, served like a static host, with the API in safe mode (no database, no email, no Workspace). A small "Private staging" label shows only on builds that set `REACT_APP_ENV_LABEL`.
- **Self-hosted fonts** (Poppins, DM Sans via `@fontsource`). Pages no longer contact Google Fonts; the prepared CSP is tightened to match.
- **Newsletter unsubscribe link.** Each subscriber gets a random token, stored only as a hash, linked from the welcome email. The `/unsubscribe` page asks for a confirming click. `POST /api/newsletter/unsubscribe` looks up by token only and gives the same reply either way. Re-subscribing reactivates the record.
- **Enquiry outcome workflow (backend).** Admin-only `POST /api/admin/enquiries/{kind}/{id}/status` records new / contacted / toured / enrolled / not_proceeding / keep / legal_hold, with dated history. Only `not_proceeding` can become eligible for retention. No staff screen yet; awaiting owner decision (Doc 02 Q15).
- **Domain cutover by settings** (`frontend/scripts/site-files.js`, run as `postbuild`). `robots.txt`, `sitemap.xml` and the GitHub Pages `404.html` are generated from `PUBLIC_URL`, `REACT_APP_WEBSITE_URL` and `REACT_APP_ROBOTS`. See `docs/deployment/LAUNCH_SETTINGS.md`.
- Optional `noindex` on `PageMeta` (used by `/unsubscribe`).

### Security (2026-11-12)
- `dnspython` 2.7.0 → 2.9.0 (CVE-2026-114605).

### Added (2026-10-22: policy audit and website legal preparation)
- A short privacy notice under every form (admissions, programme enquiry, general enquiry, newsletter), linking to the Privacy Policy in a new tab. The wording is **proposed** and needs owner approval.
- Policy pages show the document ID, version and effective date. A draft policy (currently the Privacy Policy v1.1) is labelled "Draft policy", says "Not yet in effect", shows a "Draft, pending sign-off" note, and its download is labelled as a draft. `policyStatus.test.js` keeps this in sync with the document generator metadata.
- The newsletter welcome email explains how to unsubscribe.

### Changed / Fixed (2026-10-22)
- Removed the inaccurate claim "Your information stays with us" from two forms: enquiries are also handled by email and cloud providers.
- The accessibility statement no longer claims the colours were checked against WCAG AA contrast. They fail for the brand orange, so it now says this is being worked on.
- Security: `certifi` 2026.4.22 → 2026.10.19 (PYSEC-2026-4320: revoked eMudhra intermediates).
- `docs/policies/*.md`: marked as superseded or partly superseded; the website text is the source.

### Added (end of day 2026-10-19)
- `backend/retention.py`: six-month enquiry retention job, **dry-run by default**. Deletion is off (`RETENTION_DELETE_ENABLED=false`) and capped. It writes an audit log of ids and counts only. Admin endpoint `POST /api/admin/retention/run`. Not scheduled. 10 tests.
- `backend/digest.py`: privacy-minimised daily enquiry summary template (first name and reference only). Not scheduled, not sent. 5 tests. Samples in `docs/digest/`.
- Build-time robots meta (`REACT_APP_ROBOTS`, `noindex, nofollow` for every current build). CI and the Pages deploy fail on unfilled placeholders or a missing noindex.
- Docs: `docs/RETENTION_DESIGN.md`, `docs/security/SECURITY_STATUS.md`, `docs/deployment/PREVIEW_NOINDEX_PLAN.md`, `docs/OWNER_QUESTIONNAIRE_FINAL.md`, `docs/END_OF_DAY_HANDOVER.md`.

### Changed (end of day 2026-10-19)
- Policy DOCX: the 11 incomplete stubs were archived; complete editable copies of all 12 policies are now in `docs/policies/docx/`. `public/policies-docs/` serves PDFs only.

### Security
- 2026-10-19 — Replaced a realistic MongoDB Atlas connection string in
  `backend/tests/test_mongo_url_validation.py` with synthetic values; documented the
  exposure and owner rotation steps (`docs/security/`). Credential rotation pending.
- 2026-10-19 — Upgraded vulnerable backend dependencies (FastAPI 0.146 / Starlette 1.9,
  PyMongo 4.19 / Motor 3.7.1, cryptography 50, python-multipart, urllib3, requests,
  anyio, python-dotenv); removed unused python-jose, passlib, PyJWT, bcrypt; axios 1.20.0.

### Fixed
- 2026-10-19 — `npm start` rendered a blank page at http://localhost:3000/ (dev server used
  the GitHub Pages subpath); `frontend/.env.development` sets `PUBLIC_URL=/` for dev only.
- 2026-10-19 — Homepage "Our Environment" text clipped on phones (360–390px).
- 2026-10-19 — Email delivery no longer blocks the API event loop; bounded wait
  (`EMAIL_SEND_TIMEOUT_SECONDS`); parent emails masked in logs.
- 2026-10-19 — Rate limits can identify real clients behind Cloud Run
  (`TRUSTED_PROXY_HOPS`); spoofed `X-Forwarded-For` prefixes ignored.
- 2026-10-19 — Concurrent duplicate newsletter signups: unique index + race-safe insert;
  `created_at`/`status` indexes.
- 2026-10-19 — `run_dev.sh` / `backend/run.sh` pointed at an old workspace and were not executable.

### Changed
- 2026-10-19 — Round-2 owner answers applied: unconfirmed front-desk, staff-certification,
  multilingual, no-screens and vaccination-schedule claims removed or aligned with the nursery's
  own Media Viewing, Enrollment and Fire policies; Ministry registration stated accurately;
  privacy policy now states six-month retention for non-enrolling enquiries (PDF/DOCX regenerated).
- 2026-10-19 — Site content updated to owner-confirmed facts: town-only address (street
  shared after tour booking), Hamilton only, "Now enrolling"/"Opening soon" instead of
  Fall 2026, per-programme ratios, confirmed staff/safety/facility claims only, unnamed
  nurse, fully nut-free, medication FAQ aligned with the Medicine Policy, stock-photo
  framing softened. Approved newsletter section added to the privacy policy.
- 2026-10-19 — Inquiry form asks for a phone number when Phone/Text is the preferred
  contact method (validated client- and server-side; included in staff email).
- 2026-10-19 — Backend startup/shutdown use FastAPI `lifespan` (Starlette 1.x).
- 2026-10-19 — CI runs all backend unit tests, not only the live API suite.

### Removed
- 2026-10-19 — `@emergentbase/visual-edits` dev dependency (third-party CDN tarball).
- 2026-10-19 — Tracked `backend/__pycache__` files.

### Added
- 2026-10-19 — Policy document generator (`frontend/scripts/policy-docs/`): PDF and DOCX built from the
  website's policy text. Privacy & Confidentiality Policy regenerated as v1.1 with the approved
  Newsletter Sign-Up section (sign-off pending).
- 2026-10-19 — Atlas access-recovery guide, round-2 owner questions, enquiry digest/CSV proposal.
- 2026-10-19 — One-click Codespaces safe preview (`.devcontainer/`, forces in-memory DB
  and no email); dev-server `/api` proxy (`frontend/src/setupProxy.js`).
- 2026-10-19 — Deployment docs: Cloud Build auto-deploy behaviour, zero-traffic staging
  plan, `docs/deployment/smoke-test.sh`; gated credential-rotation runbook; owner
  questionnaire; admin dashboard evaluation; visual/usability review.
- 2026-10-19 — `docs/OWNER_CONFIRMATIONS.md` (business facts awaiting owner approval, with
  proposed neutral wording — not published); frontend hosting evaluation
  (PRODUCTION_READINESS §7).
- 2026-10-19 — Production-preparation audit documentation: `PROJECT_OVERVIEW.md`,
  `PRODUCTION_READINESS.md`, `DEVELOPMENT_ROADMAP.md`, `DEVELOPMENT_HANDOFF.md`,
  `CHANGELOG.md`. Documentation only; no application code, configuration,
  infrastructure, or data changed.

## Prior history (summarised from git)

- 2026-08-29 — Automatic GitHub Pages deployment from `main` (`deploy-gh-pages.yml`).
- 2026-08-28 — Tour CTAs routed to a dedicated TourModal → Google Calendar appointment
  schedule; placeholder phone numbers removed; canonical `hello@tinyexplorersbda.com`
  email and `WEBSITE_URL`/`REACT_APP_WEBSITE_URL` configuration; MongoDB placeholder
  detection and fail-closed production behaviour (503 instead of silent in-memory
  writes); submission timestamps in staff emails; Cloud Run API URL for preview.
- 2026-08-27/28 — Newsletter: inline form states, accessibility, server-side Google
  Workspace group sync with keyless auth, admin sync/unsubscribe endpoints.
- 2026-07-24 → 08-03 — Parent policy pages and PDF downloads, production polish and
  accessibility fixes, router basename for GitHub Pages subpath, temporary preview deploys.
- 2026-07-06 — Initial commit: Tiny Explorers production release (migrated from earlier
  repositories).
