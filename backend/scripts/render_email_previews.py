"""Render every automated email to local HTML/TXT files for visual review.

Development only. Uses synthetic data, never reads the database, never sends
email, and is not part of the running API (no endpoint exposes it).

    python scripts/render_email_previews.py [output_dir]

Images load from backend/email_templates/assets on disk, so the previews work
offline. Three data sets per form email:
  full     every optional field filled in
  minimal  required fields only (optional rows must disappear)
  stress   long values, line breaks and HTML-like input (must be escaped)
"""
import os
import sys
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND))
os.environ.setdefault("RESEND_API_KEY", "")  # make sure nothing could be sent

import email_templates  # noqa: E402
from email_templates import components  # noqa: E402

components.ASSET_BASE = (BACKEND / "email_templates" / "assets").as_uri() + "/"

SITE = "https://tw4ntyx-cloud.github.io/tinyexplorers-production"
WHEN = "2026-12-03T14:05:00+00:00"
EVIL = '<script>alert("x")</script> & "quotes"'

ENROLLMENT = {
    "full": dict(parent_name="Alex Smith", email="alex@example.com", phone="+1 441 555 0000", child_age="2 years 4 months",
                 program="Toddlers (18 mo–3 yr)", start_date="September 2027",
                 message="Our daughter has a mild nut allergy.\nHer older brother may also join next year.", created_at=WHEN),
    "minimal": dict(parent_name="Alex Smith", email="alex@example.com", child_age="3 years", program="Preschool (3–5 yr)",
                    created_at=WHEN),
    "stress": dict(parent_name="Alexandria Montgomery-Fitzwilliam " + EVIL, email="a.very.long.address.for.testing@example-subdomain.example.com",
                   phone="+1 441 555 0000", child_age="2 years, 11 months and three weeks", program="Preschool (3–5 yr)",
                   start_date="As soon as possible, ideally before the summer term",
                   message=("A long message to check wrapping. " * 12) + "\n\nSecond paragraph " + EVIL, created_at=WHEN),
}
INQUIRY = {
    "full": dict(parent_name="Robin Lee", email="robin@example.com", phone="+1 441 555 0000", child_age="18 months",
                 contact_method="Phone", message="Could we visit on a weekday morning?\nThank you!", created_at=WHEN),
    "minimal": dict(parent_name="Robin Lee", email="robin@example.com", child_age="18 months", created_at=WHEN),
    "stress": dict(parent_name="Robin " + EVIL, email="robin@example.com", child_age="18 months", contact_method="Email",
                   message=("Supercalifragilisticexpialidocious-unbrokenwordthatisverylongindeed " * 3) + "\n" + EVIL, created_at=WHEN),
}
ADMISSIONS = {
    "full": dict(parent_name="Olivia Bennett", email="olivia@example.com",
                 connect="A quick note, phone call, or email — whichever feels right.", child_name="Isla", child_age="2 years, 4 months",
                 start_timing="Soon — I'm exploring options now.", child_focus="A calm, predictable day with warm teachers.",
                 program="Toddlers (18 mo–3 yr)", interest="I’d like help choosing the right next step.", created_at=WHEN),
    "minimal": dict(parent_name="Olivia Bennett", email="olivia@example.com", program="Preschool (3–5 yr)", created_at=WHEN),
    "stress": dict(parent_name="Olivia " + EVIL, email="olivia@example.com", child_name="Isla " + EVIL, child_age="2",
                   child_focus=("Lots of outdoor time and plenty of stories. " * 8) + "\n" + EVIL, program="Preschool (3–5 yr)",
                   created_at=WHEN),
}


def main(out: Path) -> None:
    out.mkdir(parents=True, exist_ok=True)
    rendered = {
        "01-newsletter-welcome": email_templates.newsletter_welcome(
            "subscriber@example.com", SITE, SITE + "/unsubscribe?token=v1.preview-only.SIGNATURE"),
    }
    for variant in ("full", "minimal", "stress"):
        rendered[f"02-enrollment-confirmation-{variant}"] = email_templates.enrollment_confirmation(ENROLLMENT[variant])
        rendered[f"03-general-confirmation-{variant}"] = email_templates.inquiry_confirmation(INQUIRY[variant])
        rendered[f"04-admissions-confirmation-{variant}"] = email_templates.admissions_confirmation(ADMISSIONS[variant])
        rendered[f"05-staff-enrollment-{variant}"] = email_templates.enrollment_staff(ENROLLMENT[variant], "preview-ref-0001")
        rendered[f"06-staff-general-{variant}"] = email_templates.inquiry_staff(INQUIRY[variant], "preview-ref-0002")
        rendered[f"07-staff-admissions-{variant}"] = email_templates.admissions_staff(ADMISSIONS[variant], "preview-ref-0003")
    for slug, email in rendered.items():
        (out / f"{slug}.html").write_text(email.html, encoding="utf-8")
        (out / f"{slug}.txt").write_text(f"Subject: {email.subject}\nPreheader: {email.preheader}\n\n{email.text}\n", encoding="utf-8")
    print(f"{len(rendered)} emails written to {out}")


if __name__ == "__main__":
    main(Path(sys.argv[1]) if len(sys.argv) > 1 else BACKEND / "email_previews")
