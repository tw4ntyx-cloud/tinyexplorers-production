"""Tiny Explorers automated emails, built from the approved design components.

Each builder returns a RenderedEmail (subject, preheader, html, text). Builders
take only fields that exist on the real forms (server.py models); optional
fields that are empty are left out, never printed as "None". Every form value
is HTML-escaped here before it reaches a template.

Layouts follow email-system/src/build_emails.py from the approved design
package. Copy differences from the reference exist only where the real form
lacks a field the design used as a placeholder (e.g. Enrollment and General
Inquiry have no child-name or subject field).
"""
from dataclasses import dataclass, field
from datetime import datetime, timezone
from html import escape
from typing import Any, Dict, List, Mapping, Optional, Tuple
from urllib.parse import quote

from .components import (
    C, EMAIL, SANS, card_close, card_open, divider, doc, fact_tiles, footer_parent, footer_staff, group_card, h1, h2,
    h3, hand, help_card, hero, hero_welcome, info_card, link, message_panel, mono, p, quote_block, section, signoff,
    staff_band, accent_rule, status_card, steps, summary_card, tag, tiles2x2, tracker, button,
)

TAGLINE = "Where Learning Blossoms, and Adventures Begin."
GAP = '<div style="height:10px;line-height:10px;font-size:0;">&nbsp;</div>'


@dataclass
class RenderedEmail:
    subject: str
    preheader: str
    html: str
    text: str
    headers: Dict[str, str] = field(default_factory=dict)


# ---------- value helpers ----------

def clean(value: Any) -> str:
    """Form value as plain text: never 'None', trimmed."""
    if value is None:
        return ""
    return str(value).strip()


def esc(value: Any) -> str:
    return escape(clean(value), quote=True)


def one_line(value: Any, limit: int = 120) -> str:
    """For subjects/preheaders: no line breaks, bounded length."""
    return " ".join(clean(value).split())[:limit]


def present(rows: List[Tuple[str, Any]]) -> List[Tuple[str, Any]]:
    """Drop rows whose value is empty (design rule: omit empty optional rows)."""
    return [(label, value) for label, value in rows if clean(value)]


def html_rows(rows: List[Tuple[str, Any]], multiline: Tuple[str, ...] = ()) -> List[Tuple[str, str]]:
    out = []
    for label, value in present(rows):
        v = esc(value)
        if label in multiline:
            v = f'<span style="white-space:pre-line;">{v}</span>'
        out.append((label, v))
    return out


def email_link(address: str) -> str:
    return link(esc(address), "mailto:" + quote(clean(address), safe="@.+-_"), C["x_blue"], True, 500)


def format_submitted(value: Any) -> str:
    """Submission time in Bermuda local time when the zone data is available, else UTC."""
    if isinstance(value, str):
        try:
            value = datetime.fromisoformat(value)
        except ValueError:
            return clean(value)
    if not isinstance(value, datetime):
        return ""
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    try:
        from zoneinfo import ZoneInfo
        local = value.astimezone(ZoneInfo("Atlantic/Bermuda"))
    except Exception:  # noqa: BLE001 - no tz database in the image: fall back to UTC
        local = value.astimezone(timezone.utc)
    hour = local.strftime("%I").lstrip("0") or "12"
    return f"{local.day} {local.strftime('%B %Y')}, {hour}:{local.strftime('%M %p')} {local.tzname() or 'UTC'}"


def text_rows(rows: List[Tuple[str, Any]]) -> str:
    return "\n".join(f"{label}: {clean(value)}" for label, value in present(rows))


def text_footer_parent(reason: str, unsubscribe_url: Optional[str] = None) -> str:
    lines = ["--", TAGLINE, "Tiny Explorers Nursery & Preschool", "Hamilton, Bermuda", EMAIL, "", reason]
    if unsubscribe_url:
        lines += ["", f"Unsubscribe: {unsubscribe_url}"]
    return "\n".join(lines)


HELP_TEXT = f"Here to help: email us at {EMAIL} (Hamilton, Bermuda)."


# ---------- parent: newsletter welcome ----------

def newsletter_welcome(email: str, site_url: str, unsubscribe_url: str) -> RenderedEmail:
    subject = "Welcome to the Tiny Explorers community"
    preheader = "You're subscribed. Here's what you can look forward to from Tiny Explorers."
    # Real sends always pass the address; without one, wording falls back to "this address".
    e_email = esc(email) if clean(email) else "this address"
    t_email = clean(email) or "this address"
    e_site = escape(site_url, quote=True)
    e_unsub = escape(unsubscribe_url, quote=True)
    reason = f"You&rsquo;re receiving this email because you subscribed to Tiny Explorers updates at {e_email}."

    inner = card_open() + hero_welcome(
        f'Welcome to our {hand("community", C["x_orange"])}!',
        'Thank you for subscribing to updates from Tiny Explorers. We&rsquo;re so glad you&rsquo;re here.',
    ) + section(
        p('Hello, and welcome,', 17, 26, C['ink'], 500, 0, 12) +
        p('Thank you for subscribing to Tiny Explorers updates. From now on you&rsquo;ll hear from us about the things that '
          'matter in our little corner of Hamilton: the moments worth sharing, and the dates worth saving.', mb=22) +
        status_card('check', 'You&rsquo;re subscribed', f'Updates will be sent to {e_email}.', C['t_green'], C['x_green']),
        36, 8,
    ) + section(
        divider('orange') + h2('What you can expect', 28, 32, 6) +
        p('A handful of thoughtful notes, never clutter. Here&rsquo;s what will find its way to your inbox:', 15, 23, mb=18) +
        tiles2x2([
            ('calendar', 'Open house &amp; events', 'Open house dates and special events, so you can plan ahead.'),
            ('book', 'Parenting essays &amp; tips', 'Thoughtful reading on the early years, and practical ideas for home.'),
            ('sprout', 'Our philosophy', 'Insights into Tiny Explorers&rsquo; philosophy and approach to learning.'),
            ('star', 'Community moments', 'Community updates and milestones from our nursery and preschool.'),
        ]),
        22, 8,
    ) + section(
        info_card(
            f'<table role="presentation" width="100%" cellspacing="0" cellpadding="0" border="0"><tr>'
            f'<td class="stack" valign="middle" style="padding-right:16px;">{h3("Come and have a look around", 21, 26, 4)}'
            f'{p("While you wait for our first update, explore Tiny Explorers online.", 14, 21, mb=0)}</td>'
            f'<td class="stack stack-gap" valign="middle" align="right" width="1">{button("Visit Tiny Explorers", e_site, "secondary")}</td>'
            f'</tr></table>', C['white']),
        14, 12,
    ) + section(help_card(), 12, 0) + section(signoff(), 28, 40) + card_close() + footer_parent(reason, unsubscribe_url=e_unsub)

    text = "\n".join([
        "Welcome to our community!",
        "",
        "Hello, and welcome,",
        "",
        "Thank you for subscribing to Tiny Explorers updates. From now on you'll hear from us about the things that "
        "matter in our little corner of Hamilton: the moments worth sharing, and the dates worth saving.",
        "",
        f"You're subscribed. Updates will be sent to {t_email}.",
        "",
        "WHAT YOU CAN EXPECT",
        "- Open house & events: open house dates and special events, so you can plan ahead.",
        "- Parenting essays & tips: thoughtful reading on the early years, and practical ideas for home.",
        "- Our philosophy: insights into Tiny Explorers' philosophy and approach to learning.",
        "- Community moments: community updates and milestones from our nursery and preschool.",
        "",
        f"Come and have a look around: {site_url}",
        "",
        HELP_TEXT,
        "",
        "With warmth,",
        "The Tiny Explorers team",
        "",
        text_footer_parent(f"You're receiving this email because you subscribed to Tiny Explorers updates at {t_email}.",
                           unsubscribe_url),
    ])
    return RenderedEmail(subject, preheader, doc(esc(subject), esc(preheader), inner), text)


# ---------- parent: enrollment inquiry confirmation ----------

ENROLLMENT_FIELDS = [  # (label shown in emails, form field)
    ("Parent / guardian", "parent_name"),
    ("Email", "email"),
    ("Phone", "phone"),
    ("Child's age", "child_age"),
    ("Program of interest", "program"),
    ("Ideal start date", "start_date"),
    ("Anything we should know?", "message"),
]


def enrollment_confirmation(sub: Mapping[str, Any]) -> RenderedEmail:
    subject = "We've received your enrollment inquiry"
    preheader = "Thank you for your enrollment inquiry. Here's what happens next."
    submitted = format_submitted(sub.get("created_at"))
    rows = [(label, sub.get(key)) for label, key in ENROLLMENT_FIELDS] + [("Submitted", submitted)]
    reason = ('You&rsquo;re receiving this one-time email because an Enrollment Inquiry was submitted on the Tiny Explorers '
              'website with this address.')

    inner = card_open() + hero('green', 'inquiry received',
        f'Thank you, we&rsquo;ve {hand("received")} your inquiry',
        'Your enrollment inquiry has reached Tiny Explorers safely. Here&rsquo;s what happens next.',
    ) + section(
        p(f'Dear {esc(sub.get("parent_name"))},', 17, 26, C['ink'], 500, 0, 12) +
        p('Thank you for thinking of Tiny Explorers for your child. Choosing where your child will learn and play is a big '
          'decision, and we&rsquo;re grateful you&rsquo;ve taken the first step with us.', mb=14) +
        p('This email confirms that your enrollment inquiry has been received. A member of our team will review it and get '
          'back to you using the contact details you provided.', mb=0),
        36, 26,
    ) + section(
        divider('green') + h2('What happens next', 28, 32, 16) +
        steps([
            ('Inquiry received', 'Your details are safely with our team.', True),
            ('We review your inquiry', 'We read through everything you shared with us.', False),
            ('We&rsquo;ll be in touch', 'We&rsquo;ll contact you using the details you provided.', False),
        ], 'green'),
        6, 26,
    ) + section(
        summary_card('Your inquiry &middot; as submitted', html_rows(rows, ("Anything we should know?",)),
                     'Spotted something that needs correcting? Just let us know by email.'),
        0, 14,
    ) + section(help_card(), 12, 0) + section(signoff(), 28, 40) + card_close() + footer_parent(reason)

    text = "\n".join([
        "Thank you, we've received your inquiry",
        "",
        f"Dear {clean(sub.get('parent_name'))},",
        "",
        "Thank you for thinking of Tiny Explorers for your child. Choosing where your child will learn and play is a big "
        "decision, and we're grateful you've taken the first step with us.",
        "",
        "This email confirms that your enrollment inquiry has been received. A member of our team will review it and get "
        "back to you using the contact details you provided.",
        "",
        "WHAT HAPPENS NEXT",
        "1. Inquiry received (done): your details are safely with our team.",
        "2. We review your inquiry: we read through everything you shared with us.",
        "3. We'll be in touch: we'll contact you using the details you provided.",
        "",
        "YOUR INQUIRY, AS SUBMITTED",
        text_rows(rows),
        "",
        "Spotted something that needs correcting? Just let us know by email.",
        "",
        HELP_TEXT,
        "",
        "With warmth,",
        "The Tiny Explorers team",
        "",
        text_footer_parent("You're receiving this one-time email because an Enrollment Inquiry was submitted on the "
                           "Tiny Explorers website with this address."),
    ])
    return RenderedEmail(subject, preheader, doc(esc(subject), esc(preheader), inner), text)


# ---------- parent: general inquiry confirmation ----------

def inquiry_confirmation(sub: Mapping[str, Any]) -> RenderedEmail:
    subject = "We've received your message"
    preheader = "Thanks for getting in touch with Tiny Explorers. Your message has arrived safely."
    submitted = format_submitted(sub.get("created_at"))
    message = clean(sub.get("message"))
    reason = ('You&rsquo;re receiving this one-time email because a message was sent through the contact form on the '
              'Tiny Explorers website with this address.')

    copy_block = ''
    if message:  # the form's message is optional; with none there is nothing to echo back
        copy_block = section(
            quote_block(None, esc(message), 'blue') +
            p('A copy of what you sent, for your records.', 13, 20, C['gray'], 400, 10, 0),
            0, 14,
        )
    status_body = f'Sent {esc(submitted)}' if submitted else 'Your message is with our team.'
    inner = card_open() + hero('blue', 'message received',
        f'Thanks for getting in {hand("touch")}',
        'Your message has arrived safely with the Tiny Explorers team.',
    ) + section(
        p(f'Hi {esc(sub.get("parent_name"))},', 17, 26, C['ink'], 500, 0, 12) +
        p('Thank you for reaching out. We&rsquo;ve received your message and our team will review it and reply to you at '
          f'{esc(sub.get("email"))}.', mb=22) +
        status_card('chat', 'Message received', status_body, C['t_blue'], C['x_blue']),
        36, 24,
    ) + copy_block + section(help_card(line='Thought of something else? You can always write to us directly.'), 12, 0) + \
        section(signoff('Warmly,'), 28, 40) + card_close() + footer_parent(reason)

    text_lines = [
        "Thanks for getting in touch",
        "",
        f"Hi {clean(sub.get('parent_name'))},",
        "",
        f"Thank you for reaching out. We've received your message and our team will review it and reply to you at "
        f"{clean(sub.get('email'))}.",
        "",
        "Message received." + (f" Sent {submitted}." if submitted else ""),
    ]
    if message:
        text_lines += ["", "YOUR MESSAGE (a copy for your records)", message]
    text_lines += [
        "", "Thought of something else? You can always write to us directly at " + EMAIL + ".",
        "", "Warmly,", "The Tiny Explorers team", "",
        text_footer_parent("You're receiving this one-time email because a message was sent through the contact form on "
                           "the Tiny Explorers website with this address."),
    ]
    return RenderedEmail(subject, preheader, doc(esc(subject), esc(preheader), inner), "\n".join(text_lines))


# ---------- parent: admissions request confirmation ----------

ADMISSIONS_PARENT_FIELDS = [
    ("Name", "parent_name"),
    ("Email", "email"),
    ("Best way to connect", "connect"),
]
ADMISSIONS_CHILD_FIELDS = [
    ("Child", "child_name"),
    ("Age or stage", "child_age"),
    ("Program interest", "program"),
    ("Start timing", "start_timing"),
    ("What matters most", "child_focus"),
    ("Next step", "interest"),
]


def _child_phrase(sub: Mapping[str, Any]) -> Tuple[str, str]:
    """(html, text) naming the child when the optional child name was given."""
    name = clean(sub.get("child_name"))
    return (esc(name), name) if name else ("your child", "your child")


def admissions_confirmation(sub: Mapping[str, Any]) -> RenderedEmail:
    subject = "Your admissions request has been submitted"
    child_html, child_text = _child_phrase(sub)
    preheader = f"Thank you. Your request for {one_line(child_text, 60)} is now with the Tiny Explorers team."
    submitted = format_submitted(sub.get("created_at"))
    parent_rows = [(label, sub.get(key)) for label, key in ADMISSIONS_PARENT_FIELDS]
    child_rows = [(label, sub.get(key)) for label, key in ADMISSIONS_CHILD_FIELDS] + [("Submitted", submitted)]
    reason = ('You&rsquo;re receiving this one-time email because an Admissions Request was submitted on the Tiny Explorers '
              'website with this address.')

    inner = card_open() + hero('butter', 'request submitted',
        f'Your admissions request is {hand("in")}',
        'Thank you for submitting an admissions request to Tiny Explorers Nursery &amp; Preschool.', seal=True,
    ) + section(
        p(f'Dear {esc(sub.get("parent_name"))},', 17, 26, C['ink'], 500, 0, 12) +
        p(f'Thank you for choosing to take this next step with Tiny Explorers. Your admissions request for {child_html} has '
          'been submitted successfully, and it is now with our team.', mb=24) +
        divider('orange') + h2('Where your request is now', 28, 32, 16) +
        tracker([
            ('check', 'Request submitted', 'Done', 'done'),
            ('clipboard', 'Review by our team', 'Next', 'next'),
            ('mail', 'We contact you', 'Then', 'later'),
        ]),
        36, 28,
    ) + section(
        h2('Your request', 24, 28, 12, italic=False) +
        summary_card('Parent / guardian', html_rows(parent_rows)) +
        '<div style="height:12px;line-height:12px;font-size:0;">&nbsp;</div>' +
        summary_card('Child &amp; request', html_rows(child_rows, ("What matters most",)),
                     'Please keep this email for your records.'),
        0, 14,
    ) + section(help_card(line='Questions about your request, or need to update a detail? We&rsquo;re happy to help.'), 12, 0) + \
        section(signoff(), 28, 40) + card_close() + footer_parent(reason)

    text = "\n".join([
        "Your admissions request is in",
        "",
        f"Dear {clean(sub.get('parent_name'))},",
        "",
        f"Thank you for choosing to take this next step with Tiny Explorers. Your admissions request for {child_text} has "
        "been submitted successfully, and it is now with our team.",
        "",
        "WHERE YOUR REQUEST IS NOW",
        "Done: request submitted",
        "Next: review by our team",
        "Then: we contact you",
        "",
        "YOUR REQUEST",
        "Parent / guardian",
        text_rows(parent_rows),
        "",
        "Child & request",
        text_rows(child_rows),
        "",
        "Please keep this email for your records.",
        "",
        "Questions about your request, or need to update a detail? We're happy to help: " + EMAIL,
        "",
        "With warmth,",
        "The Tiny Explorers team",
        "",
        text_footer_parent("You're receiving this one-time email because an Admissions Request was submitted on the "
                           "Tiny Explorers website with this address."),
    ])
    return RenderedEmail(subject, preheader, doc(esc(subject), esc(preheader), inner), text)


# ---------- staff helpers (as in the design's build_emails.py) ----------

def staff_head(tag_html: str, title: str, sub_line: Optional[str], meta: str) -> str:
    sub_html = p(sub_line, 15, 22, C['ink_soft'], 400, 0, 10) if sub_line else '<div style="height:6px;line-height:6px;font-size:0;">&nbsp;</div>'
    return section(
        tag_html + '<div style="height:14px;line-height:14px;font-size:0;">&nbsp;</div>' +
        h1(title, 30, 35, cls='h1-staff', mb=4) + sub_html +
        f'<div>{mono(meta, C["gray"], 10, 1.5)}</div>',
        24, 18, 28)


def _first_name(name: str) -> str:
    """The pill button never wraps, so it carries the first name only (bounded)."""
    first = clean(name).split()[0] if clean(name) else "family"
    return first[:20]


def staff_reply(name: str, email: str, subject: str) -> str:
    mailto = "mailto:" + quote(clean(email), safe="@.+-_")
    return section(
        f'<table role="presentation" width="100%" cellspacing="0" cellpadding="0" border="0"><tr>'
        f'<td class="stack" valign="middle" width="1" style="padding-right:16px;">'
        f'{button("Reply to " + esc(_first_name(name)), escape(mailto + "?subject=" + quote(subject), quote=True), "primary")}</td>'
        f'<td class="stack stack-gap" valign="middle" style="clear:both;word-break:break-word;font-family:{SANS};font-size:14px;line-height:20px;color:{C["ink_soft"]};">'
        f'or write to {link(esc(email), escape(mailto, quote=True), C["ink"], True, 600)}</td></tr></table>',
        0, 20, 28)


def staff_groups(groups: List[Tuple[str, str, List[Tuple[str, str]]]]) -> str:
    """Group cards; a card with no rows is dropped (design rule)."""
    cards = [group_card(icon, title, rows) for icon, title, rows in groups if rows]
    return GAP.join(cards)


def staff_text(title: str, lines: List[str], source: str, privacy: bool = True) -> str:
    out = [title, ""] + lines + ["", "--", "Automated · staff only", source]
    if privacy:
        out.append("This email contains personal information about a family. Please handle it in line with the Tiny "
                   "Explorers Privacy & Confidentiality Policy and avoid forwarding it outside the team.")
    out.append("Tiny Explorers Nursery & Preschool · Hamilton, Bermuda")
    return "\n".join(out)


def _excerpt(message: str, limit: int = 90) -> str:
    flat = one_line(message, 1000)
    return flat if len(flat) <= limit else flat[:limit - 1].rstrip() + "…"


# ---------- staff: enrollment inquiry notification ----------

def enrollment_staff(sub: Mapping[str, Any], reference_id: str) -> RenderedEmail:
    parent, age, program = clean(sub.get("parent_name")), clean(sub.get("child_age")), clean(sub.get("program"))
    submitted = format_submitted(sub.get("created_at"))
    subject = one_line(f"New enrollment inquiry: {parent} ({age})" if age else f"New enrollment inquiry: {parent}", 150)
    preheader = one_line(" · ".join(x for x in (program, f"received {submitted}" if submitted else "") if x), 150)
    source = 'Sent automatically by the Tiny Explorers website when the Enrollment Inquiry form is submitted.'

    groups = [
        ('parent', 'Parent / guardian', html_rows([('Name', parent)])),
        ('child', 'Child', html_rows([("Child's age", age)])),
        ('calendar', 'Programme / enrollment', html_rows([('Program of interest', program), ('Ideal start date', sub.get('start_date'))])),
        ('mail', 'Contact', ([('Email', email_link(sub.get('email')))] if clean(sub.get('email')) else []) + html_rows([('Phone', sub.get('phone'))])),
        ('chat', 'Additional information', html_rows([('Anything we should know?', sub.get('message'))], ('Anything we should know?',))),
        ('clock', 'Submission', html_rows([('Submitted', submitted), ('Form', 'Enrollment Inquiry'), ('Reference', reference_id)])),
    ]
    facts = present([("Child's age", esc(age)), ('Program', esc(program)), ('Submitted', esc(submitted))])
    inner = card_open(22) + staff_band('Website form &middot; Enrollment') + accent_rule(C['green']) + staff_head(
        tag('New enrollment inquiry', C['t_green'], C['x_green'], C['green']),
        esc(parent), f'Enrollment inquiry &middot; {esc(program)}' if program else 'Enrollment inquiry',
        f'Received {esc(submitted)}' if submitted else 'Enrollment inquiry',
    ) + staff_reply(parent, clean(sub.get('email')), 'Your Tiny Explorers enrollment inquiry') + section(
        fact_tiles(facts), 0, 18, 28,
    ) + section(staff_groups(groups), 0, 28, 28) + card_close() + footer_staff(source)

    text = staff_text(f"NEW ENROLLMENT INQUIRY: {parent}", [
        text_rows([(label, sub.get(key)) for label, key in ENROLLMENT_FIELDS]),
        text_rows([("Submitted", submitted), ("Form", "Enrollment Inquiry"), ("Reference", reference_id)]),
        "",
        f"Reply to {parent}: {clean(sub.get('email'))}",
    ], "Sent automatically by the Tiny Explorers website when the Enrollment Inquiry form is submitted.")
    return RenderedEmail(subject, preheader, doc(esc(subject), esc(preheader), inner), text)


# ---------- staff: general inquiry notification ----------

INQUIRY_FIELDS = [
    ("Parent name", "parent_name"),
    ("Email", "email"),
    ("Phone number", "phone"),
    ("Child age", "child_age"),
    ("Preferred contact method", "contact_method"),
    ("Optional message", "message"),
]


def inquiry_staff(sub: Mapping[str, Any], reference_id: str) -> RenderedEmail:
    name, message = clean(sub.get("parent_name")), clean(sub.get("message"))
    submitted = format_submitted(sub.get("created_at"))
    subject = one_line(f"New message from {name}", 150)
    preheader = _excerpt(message) if message else one_line(f"General inquiry · child age {clean(sub.get('child_age'))}", 150)
    source = 'Sent automatically by the Tiny Explorers website when the General Inquiry form is submitted.'

    if message:
        panel = message_panel(esc(message), C['blue'], 'Their message', 17)
    else:
        panel = message_panel('<span style="color:#6B6B6B;font-style:italic;">No message was included with this inquiry.</span>',
                              C['blue'], 'Their message', 17)
    sender_rows = [('Name', esc(name))] + ([('Email', email_link(sub.get('email')))] if clean(sub.get('email')) else []) + html_rows([
        ('Phone number', sub.get('phone')),
        ('Child age', sub.get('child_age')),
        ('Preferred contact method', sub.get('contact_method')),
        ('Submitted', submitted),
        ('Form', 'General Inquiry'),
        ('Reference', reference_id),
    ])
    inner = card_open(22) + staff_band('Website form &middot; Contact') + accent_rule(C['blue']) + staff_head(
        tag('New general inquiry', C['t_blue'], C['x_blue'], C['blue']),
        esc(name), None, f'Received {esc(submitted)}' if submitted else 'General inquiry',
    ) + section(panel, 0, 18, 28) + staff_reply(name, clean(sub.get('email')), 'Re: Your message to Tiny Explorers') + section(
        group_card('parent', 'Sender', sender_rows), 0, 28, 28,
    ) + card_close() + footer_staff(source)

    text = staff_text(f"NEW GENERAL INQUIRY: {name}", [
        "THEIR MESSAGE",
        message or "(No message was included with this inquiry.)",
        "",
        text_rows([(label, sub.get(key)) for label, key in INQUIRY_FIELDS if key != "message"]),
        text_rows([("Submitted", submitted), ("Form", "General Inquiry"), ("Reference", reference_id)]),
        "",
        f"Reply to {name}: {clean(sub.get('email'))}",
    ], "Sent automatically by the Tiny Explorers website when the General Inquiry form is submitted.")
    return RenderedEmail(subject, preheader, doc(esc(subject), esc(preheader), inner), text)


# ---------- staff: admissions request notification ----------

def admissions_staff(sub: Mapping[str, Any], reference_id: str) -> RenderedEmail:
    parent, program = clean(sub.get("parent_name")), clean(sub.get("program"))
    child = clean(sub.get("child_name"))
    submitted = format_submitted(sub.get("created_at"))
    subject = one_line(f"New admissions request: {parent} ({child})" if child else f"New admissions request: {parent}", 150)
    preheader = one_line(" · ".join(x for x in ("Admissions request", program, f"received {submitted}" if submitted else "") if x), 150)
    source = 'Sent automatically by the Tiny Explorers website when the Admissions Request form is submitted.'

    groups = [
        ('parent', 'Parent / guardian',
         html_rows([('Name', parent)]) + ([('Email', email_link(sub.get('email')))] if clean(sub.get('email')) else []) +
         html_rows([('Best way to connect', sub.get('connect'))])),
        ('child', 'Child', html_rows([('Name', child), ('Age or stage', sub.get('child_age'))])),
        ('calendar', 'Request details', html_rows([('Program interest', program), ('Start timing', sub.get('start_timing')),
                                                   ('Next step', sub.get('interest'))])),
        ('chat', 'Additional information', html_rows([('What matters most', sub.get('child_focus'))], ('What matters most',))),
        ('clock', 'Submission', html_rows([('Submitted', submitted), ('Form', 'Admissions Request'), ('Reference', reference_id)])),
    ]
    facts = present([('Child', esc(child) or esc(sub.get('child_age'))), ('Program', esc(program)), ('Submitted', esc(submitted))])
    sub_line = 'Admissions request' + (f' for {esc(child)}' if child else '') + (f' &middot; {esc(program)}' if program else '')
    inner = card_open(22) + staff_band('Website form &middot; Admissions') + accent_rule(C['butter']) + staff_head(
        tag('New admissions request', C['t_butter'], C['x_butter'], C['butter']),
        esc(parent), sub_line, f'Received {esc(submitted)}' if submitted else 'Admissions request',
    ) + staff_reply(parent, clean(sub.get('email')), 'Your Tiny Explorers admissions request') + section(
        status_card('clipboard', 'Admissions request, not a general inquiry',
                    'The family has submitted the admissions form, a stronger step than an inquiry.', C['t_butter'], C['x_butter']) +
        '<div style="height:14px;line-height:14px;font-size:0;">&nbsp;</div>' + fact_tiles(facts),
        0, 18, 28,
    ) + section(staff_groups(groups), 0, 28, 28) + card_close() + footer_staff(source)

    text = staff_text(f"NEW ADMISSIONS REQUEST: {parent}", [
        "Admissions request, not a general inquiry.",
        "",
        text_rows([(label, sub.get(key)) for label, key in ADMISSIONS_PARENT_FIELDS + ADMISSIONS_CHILD_FIELDS]),
        text_rows([("Submitted", submitted), ("Form", "Admissions Request"), ("Reference", reference_id)]),
        "",
        f"Reply to {parent}: {clean(sub.get('email'))}",
    ], "Sent automatically by the Tiny Explorers website when the Admissions Request form is submitted.")
    return RenderedEmail(subject, preheader, doc(esc(subject), esc(preheader), inner), text)
