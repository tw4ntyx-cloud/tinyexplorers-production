# Launch candidate: dev ↔ main reconciliation (2026-12-02)

`main` is now the canonical launch candidate. It was built from the development branch (`claude/trusting-ramanujan-v9r2or`), which already contained every `main` commit. Only work that is approved or purely technical was kept, and owner- or lawyer-pending items were taken out.

The evidence used:
- `docs/OWNER_CONFIRMATIONS.md`;
- Owner Review Package v2.1 (delivered privately);
- commit history;
- the tests;
- browser checks.

## Classification of dev-only work

| Work | Class | On main? |
|---|---|---|
| Round-1 and round-2 owner answers applied to site wording (address town-only, Hamilton only, "Now enrolling", per-programme ratios, staff wording, nurse unnamed, Medicine/Media Viewing/Enrollment policy alignment, nut-free, stock-photo captions, drills "regularly") | A. Approved by the owners, 19 Oct 2026 | Yes |
| Removal of retired or unsupported claims: Fall 2026, "industry-leading" 1:4, Paget campus, Reid Street, street address before booking, named nurse, HEPA, paediatric architect, "100% certified", emergency phone, front desk, multilingual, "no screens", "termly"/"quarterly" drills | A | Yes (guarded by `ownerConfirmations.test.js`) |
| Removal of "Your information stays with us" (inaccurate: email and cloud providers process enquiries) | B. Factual correction | Yes |
| Privacy policy v1.1: owner-approved newsletter section and six-month retention sentence, shown as **Draft, pending sign-off** with version/effective details | A text, draft-labelled | Yes |
| Policy pages show doc ID, version, effective date; drafts labelled "Draft policy · Not yet in effect" | B | Yes |
| Policy PDF/DOCX regeneration; incomplete Word stubs archived; public site serves PDFs only | B | Yes |
| Accessibility: deeper text shades, dark text on orange buttons, CSS-drawn decorative numerals, corrected accessibility statement, guard test (axe 330 → 0) | B | Yes |
| Self-hosted fonts (no Google Fonts requests) | B | Yes |
| Build-time `noindex` for every non-production build; `robots.txt`/`sitemap.xml`/`404.html` generated from settings | B | Yes |
| Milestone 1 hardening: rate-limit client IP behind Cloud Run, newsletter de-duplication, non-blocking email with timeout, inquiry phone validation, startup index creation, dependency upgrades, CI checks | B | Yes |
| Newsletter: Resend Contacts/Segments, self-service unsubscribe link and page, resubscribe handling, automatic sync, Google Group sync retired | B | Yes |
| MongoDB reconnect loop; admin diagnostics; coarse health states | B | Yes |
| Security dependency updates (certifi, dnspython 2.9.2, python-multipart, starlette, etc.; cryptography/ecdsa/google libs removed) | B | Yes |
| Project documentation (readiness, roadmap, handoff, deployment, security status, retention design) | Technical docs | Yes |
| Form privacy notices (`PrivacyNote`, proposed wording) | C. Owner-pending (Doc 03 §5B) | **No** (kept on dev) |
| Enquiry outcome endpoint (`/api/admin/enquiries/.../status`) | C. Owner-pending (Doc 02 Q15) | **No** (dev) |
| Six-month retention job (`retention.py`, dry-run endpoint) | G. Unfinished; depends on owner decisions | **No** (dev) |
| Daily enquiry summary template (`digest.py`) | F. Not scheduled; owner-optional | **No** (dev) |
| Staging-only banner, `start-staging.sh`, `staging-server.js` | F. Development-only | **No** (dev) |
| Privacy Policy v1.2 draft; Data Retention Schedule; Breach Procedure; Vendor Register | C/D. Owner- and lawyer-pending | Never in the repository (private package) |
| Mandatory Reporter, Medicine liability, Enrollment non-discrimination wording | D. Lawyer-pending | Unchanged (published v1.0 text) |

## Still open (documented, not blocking the technical merge)

These are owner or legal decisions. None of them adds a new claim to the website:
- **Licence wording.** The site says "registered with the Bermuda Ministry of Education", which the owners confirmed as "registered". Government sources point to Department of Health licensing (Doc 01 Q5).
- **Policy approval.** Approval of the 11 v1.0 policies is not evidenced (Doc 03 Q25).
- **Enrollment Policy ages.** They differ from the website (Doc 03 Q27).
- **Privacy sign-off.** No signatory, Privacy Officer or PIPA review yet. The retention wording is blocker C6.
- **Colours.** The accessibility colours were applied; the owners are asked to confirm (Doc 01 Q11).

## Branch rule from now on

`main` = launch candidate; the dev branch keeps the excluded items. **Do not merge `main` into the dev branch without restoring them**: the launch commit deletes them on `main` only.
