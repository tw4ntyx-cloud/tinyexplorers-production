# Google Workspace newsletter group (retired)

_Retired 2026-12-02._

The newsletter mailing list is now Resend Contacts plus the **Tiny Explorers Newsletter** segment. See `docs/newsletter-resend.md`.

The application no longer adds subscribers to the `newsletter@tinyexplorersbda.com` Google Group:
- `backend/google_workspace.py` has been removed;
- the `google-api-python-client` and `google-auth` dependencies have been removed;
- the `GOOGLE_SERVICE_ACCOUNT_*`, `GOOGLE_WORKSPACE_ADMIN_EMAIL` and `GOOGLE_NEWSLETTER_GROUP_EMAIL` variables are no longer read and can be removed from Cloud Run.

Nothing in Google Workspace was changed or deleted. Remove the newsletter group, its service account and its domain-wide delegation only if the owners want to.

**Not affected:** the tour notification group (`tour-notifications@tinyexplorersbda.com`), Google Calendar tour bookings and the rest of the Google Workspace tour set-up. They are not part of this application's code.
