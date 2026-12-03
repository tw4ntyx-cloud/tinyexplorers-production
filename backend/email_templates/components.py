# Tiny Explorers — automated email components (email-safe HTML).
#
# Ported from the approved Claude Design package (email-system/src/components.py).
# Keep tokens, structure and spacing in line with that design; see
# docs/email-design-system.md. Changes from the reference are limited to:
#   * images load from an absolute asset base (ASSET_BASE, see config below);
#   * the newsletter footer takes the real unsubscribe URL as an argument.
#   * mobile-only: help-card padding 24px -> 18px (a long unbroken address
#     overflowed by 3px at 375px), word-break on quoted messages;
#   * the lockup subtitle loses opacity:0.85 (4.0:1 on the blue hero -> 4.8:1, WCAG AA);
#   * the design annotation helper more_fields_note() is not used in real emails.
# Every value that comes from a form must be escaped by the caller (emails.py).
#
# Rules: tables for layout, inline styles, no background images, no JS,
# web fonts are progressive enhancement only (system fallbacks below).
import os

# Absolute base URL for images. Emails can only load public https images, so in
# production they are served by the API itself at /email-assets/ (server.py),
# whose URL does not change at the domain cutover. Override with
# EMAIL_ASSET_BASE_URL; the local preview script points it at the files on disk.
# (Empty values count as unset, so a copied .env.example cannot break images.)
_API = (os.environ.get('API_PUBLIC_URL') or 'https://tinyexplorers-production-784723417768.us-east1.run.app').rstrip('/')
ASSET_BASE = (os.environ.get('EMAIL_ASSET_BASE_URL') or f'{_API}/email-assets').rstrip('/') + '/'
EMAIL = 'hello@tinyexplorersbda.com'

# ── Tokens ───────────────────────────────────────────────────────────
C = dict(
    cream='#F8F2E9', paper='#FCF8F1', white='#FFFFFF', ink='#171717', ink_soft='#3A3A3A',
    gray='#6B6B6B', border='#E6DBC8', orange='#FF6B2C', green='#22C55E', blue='#4D7CFE',
    butter='#F4C95D', peach='#F6D7C3',
    # tints (card / tag backgrounds)
    t_green='#E6F7EC', t_blue='#E9EFFF', t_orange='#FFEDE3', t_butter='#FDF3D6', t_peach='#FBEBE0',
    # accessible text shades of each accent (≥4.5:1 on white and on their tint)
    x_green='#166534', x_blue='#2F5BD3', x_orange='#B8410F', x_butter='#8A5A00',
    staff_meta='#A9A9A9',
)
SERIF = "'Instrument Serif', Georgia, 'Times New Roman', serif"
SANS = "Geist, -apple-system, BlinkMacSystemFont, 'Segoe UI', Helvetica, Arial, sans-serif"
HAND = "Caveat, 'Bradley Hand', 'Segoe Print', Georgia, serif"
MONO = "'JetBrains Mono', SFMono-Regular, Menlo, Consolas, 'Courier New', monospace"

ACCENTS = {  # hero colour, tint, text shade, divider asset
    'orange': (C['orange'], C['t_orange'], C['x_orange'], 'orange'),
    'green': (C['green'], C['t_green'], C['x_green'], 'green'),
    'blue': (C['blue'], C['t_blue'], C['x_blue'], 'blue'),
    'butter': (C['butter'], C['t_butter'], C['x_butter'], 'orange'),
    'peach': (C['peach'], C['t_peach'], C['x_orange'], 'orange'),
}

# ── Document shell ───────────────────────────────────────────────────
HEAD_CSS = f"""
body,table,td,a{{-webkit-text-size-adjust:100%;-ms-text-size-adjust:100%}}
table,td{{mso-table-lspace:0pt;mso-table-rspace:0pt;border-collapse:collapse}}
img{{border:0;outline:none;text-decoration:none;-ms-interpolation-mode:bicubic;display:block}}
body{{margin:0!important;padding:0!important;width:100%!important;background:{C['cream']}}}
a{{color:{C['ink']}}}
a[x-apple-data-detectors]{{color:inherit!important;text-decoration:none!important}}
u + #body a{{color:inherit;text-decoration:none}}
@media only screen and (max-width:620px){{
  .container{{width:100%!important;max-width:100%!important}}
  .outer{{padding:12px 8px 24px!important}}
  .px{{padding-left:22px!important;padding-right:22px!important}}
  .hero-pad{{padding:26px 22px 30px!important}}
  .stack{{display:block!important;width:100%!important;max-width:100%!important;box-sizing:border-box}}
  .stack-gap{{padding-left:0!important;padding-right:0!important;padding-top:12px!important}}
  .tile-r{{padding:0 0 12px!important}}
  .stack-first{{padding-left:0!important;padding-right:0!important}}
  .hide-m{{display:none!important;max-height:0!important;overflow:hidden!important;mso-hide:all}}
  .h1{{font-size:36px!important;line-height:40px!important}}
  .h1-staff{{font-size:26px!important;line-height:31px!important}}
  .h2{{font-size:25px!important;line-height:30px!important}}
  .center-m{{text-align:center!important}}
  .center-m img{{margin:0 auto!important}}
  .btn-full,.btn-full td{{width:100%!important}}
  .btn-full a{{display:block!important;text-align:center!important}}
  .row-label{{display:block!important;width:100%!important;padding:12px 0 2px!important}}
  .row-value{{display:block!important;width:100%!important;padding:0 0 12px!important;border-top:0!important}}
  .art-m{{width:200px!important;height:auto!important}}
  .help-pad{{padding:20px 18px!important}}
  .wrap-m{{word-break:break-word!important}}
}}
"""

def doc(title, preheader, inner, lang='en'):
    pad = '&#847;&zwnj;&nbsp;' * 60
    return f"""<!DOCTYPE html>
<html lang="{lang}" xmlns="http://www.w3.org/1999/xhtml" xmlns:v="urn:schemas-microsoft-com:vml" xmlns:o="urn:schemas-microsoft-com:office:office">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="x-apple-disable-message-reformatting">
<meta name="format-detection" content="telephone=no, date=no, address=no, email=no">
<meta name="color-scheme" content="light">
<meta name="supported-color-schemes" content="light">
<title>{title}</title>
<!--[if mso]><noscript><xml><o:OfficeDocumentSettings><o:PixelsPerInch>96</o:PixelsPerInch></o:OfficeDocumentSettings></xml></noscript>
<style>td,th,p,a,span,h1,h2,h3{{font-family:Georgia,'Times New Roman',serif}} .sans{{font-family:Arial,Helvetica,sans-serif!important}}</style><![endif]-->
<!--[if !mso]><!-->
<link href="https://fonts.googleapis.com/css2?family=Caveat:wght@600&amp;family=Geist:wght@400;500;600&amp;family=Instrument+Serif:ital@0;1&amp;family=JetBrains+Mono:wght@500&amp;display=swap" rel="stylesheet">
<!--<![endif]-->
<style>{HEAD_CSS}</style>
</head>
<body id="body" style="margin:0;padding:0;background:{C['cream']};">
<div role="article" aria-roledescription="email" aria-label="{title}" lang="{lang}" style="background:{C['cream']};">
<div style="display:none;max-height:0;overflow:hidden;mso-hide:all;font-size:1px;line-height:1px;color:{C['cream']};">{preheader}{pad}</div>
<table role="presentation" width="100%" cellspacing="0" cellpadding="0" border="0" bgcolor="{C['cream']}" style="background:{C['cream']};">
<tr><td align="center" class="outer" style="padding:32px 12px 40px;">
<!--[if mso]><table role="presentation" width="600" cellspacing="0" cellpadding="0" border="0" align="center"><tr><td><![endif]-->
<table role="presentation" class="container" width="600" cellspacing="0" cellpadding="0" border="0" style="width:600px;max-width:600px;">
{inner}
</table>
<!--[if mso]></td></tr></table><![endif]-->
</td></tr></table>
</div>
</body>
</html>"""

# ── Primitives ───────────────────────────────────────────────────────
def img(name, w, h, alt='', style=''):
    return (f'<img src="{ASSET_BASE}{name}" width="{w}" height="{h}" alt="{alt}" '
            f'style="display:block;width:{w}px;height:{h}px;border:0;{style}">')

def tr(td_html):
    return f'<tr>{td_html}</tr>'

def spacer(h, bg=None):
    b = f' bgcolor="{bg}" style="background:{bg};' if bg else ' style="'
    return f'<tr><td{b}height:{h}px;line-height:{h}px;font-size:0;mso-line-height-rule:exactly;">&nbsp;</td></tr>'

def mono(text, color=None, size=11, ls=1.6, weight=500, extra=''):
    color = color or C['gray']
    return (f'<span style="font-family:{MONO};font-size:{size}px;line-height:{size+5}px;letter-spacing:{ls}px;'
            f'text-transform:uppercase;font-weight:{weight};color:{color};{extra}">{text}</span>')

def p(text, size=16, lh=26, color=None, weight=400, mt=0, mb=16, align='left', cls='', family=None):
    color = color or C['ink_soft']
    c = f' class="{cls}"' if cls else ''
    return (f'<p{c} style="margin:{mt}px 0 {mb}px;font-family:{family or SANS};font-size:{size}px;line-height:{lh}px;'
            f'font-weight:{weight};color:{color};text-align:{align};">{text}</p>')

def hand(word, color=None, scale=1.12):
    color = color or C['ink']
    return (f'<span style="font-family:{HAND};font-weight:600;font-style:normal;font-size:{scale}em;'
            f'line-height:0.9;color:{color};">{word}</span>')

def h1(html, size=44, lh=48, color=None, cls='h1', mb=14):
    return (f'<h1 class="{cls}" style="margin:0 0 {mb}px;font-family:{SERIF};font-weight:400;font-size:{size}px;'
            f'line-height:{lh}px;letter-spacing:-0.5px;color:{color or C["ink"]};">{html}</h1>')

def h2(html, size=28, lh=32, mb=10, align='left', italic=True):
    st = 'italic' if italic else 'normal'
    return (f'<h2 class="h2" style="margin:0 0 {mb}px;font-family:{SERIF};font-weight:400;font-style:{st};font-size:{size}px;'
            f'line-height:{lh}px;letter-spacing:-0.3px;color:{C["ink"]};text-align:{align};">{html}</h2>')

def h3(html, size=20, lh=25, mb=4):
    return (f'<h3 style="margin:0 0 {mb}px;font-family:{SERIF};font-weight:400;font-size:{size}px;line-height:{lh}px;'
            f'color:{C["ink"]};">{html}</h3>')

def link(text, href, color=None, underline=True, weight=500):
    d = 'underline' if underline else 'none'
    return (f'<a href="{href}" style="color:{color or C["ink"]};text-decoration:{d};text-underline-offset:3px;'
            f'font-weight:{weight};">{text}</a>')

# ── Buttons ──────────────────────────────────────────────────────────
def button(label, href, kind='primary', full_m=True, align='left'):
    """Pill CTA. 50px tall, ≥44px tap target. Outlook renders square corners."""
    if kind == 'primary':
        bg, fg, border = C['ink'], C['white'], C['ink']
    elif kind == 'accent':
        bg, fg, border = C['orange'], C['ink'], C['orange']
    else:  # secondary
        bg, fg, border = C['white'], C['ink'], C['ink']
    cls = ' class="btn-full"' if full_m else ''
    return f"""<table role="presentation"{cls} cellspacing="0" cellpadding="0" border="0" align="{align}" style="margin:0;border-collapse:separate;">
<tr><td align="center" bgcolor="{bg}" style="border-radius:999px;border:2px solid {border};background:{bg};mso-padding-alt:13px 26px;">
<a href="{href}" style="display:inline-block;padding:13px 26px;font-family:{SANS};font-size:15px;line-height:20px;font-weight:600;color:{fg};text-decoration:none;border-radius:999px;letter-spacing:0.2px;white-space:nowrap;">{label}&nbsp;&nbsp;&rarr;</a>
</td></tr></table>"""

def button_pair(b1, b2):
    return f"""<table role="presentation" width="100%" cellspacing="0" cellpadding="0" border="0"><tr>
<td class="stack" valign="top" style="padding-right:10px;" width="1">{b1}</td>
<td class="stack stack-gap" valign="top" align="left">{b2}</td></tr></table>"""

# ── Pills, tags, badges ──────────────────────────────────────────────
def pill(text, color=None, sparkle='orange', bg=None):
    color = color or C['x_orange']
    bg = bg or C['white']
    return f"""<table role="presentation" cellspacing="0" cellpadding="0" border="0" style="margin:0 0 16px;">
<tr><td bgcolor="{bg}" style="background:{bg};border-radius:999px;padding:6px 16px 6px 12px;">
<table role="presentation" cellspacing="0" cellpadding="0" border="0"><tr>
<td valign="middle" style="padding-right:8px;">{img(f'sparkle-{sparkle}.png', 14, 14)}</td>
<td valign="middle" style="font-family:{HAND};font-weight:600;font-size:21px;line-height:24px;color:{color};">{text}</td>
</tr></table></td></tr></table>"""

def tag(text, tint, fg, dot):
    """Staff type tag: tinted pill, coloured dot + mono label (meaning never colour-only)."""
    return f"""<table role="presentation" cellspacing="0" cellpadding="0" border="0"><tr>
<td bgcolor="{tint}" style="background:{tint};border-radius:999px;padding:6px 14px 6px 12px;">
<table role="presentation" cellspacing="0" cellpadding="0" border="0"><tr>
<td valign="middle" style="padding-right:8px;"><table role="presentation" cellspacing="0" cellpadding="0" border="0"><tr><td width="8" height="8" bgcolor="{dot}" style="width:8px;height:8px;border-radius:8px;background:{dot};font-size:0;line-height:0;">&nbsp;</td></tr></table></td>
<td valign="middle">{mono(text, fg, 11, 1.6, 600)}</td></tr></table>
</td></tr></table>"""

# ── Brand header (lockup) ────────────────────────────────────────────
def lockup(on='light', size=56):
    """Logo chip + wordmark. on='dark' for the staff ink band."""
    word = C['white'] if on == 'dark' else C['ink']
    sub = C['staff_meta'] if on == 'dark' else C['ink']
    logo = 'logo-48.png' if size <= 40 else 'logo-88.png'
    h = round(size * 1.125)
    return f"""<table role="presentation" cellspacing="0" cellpadding="0" border="0"><tr>
<td valign="middle" bgcolor="#FFFFFF" style="background:#FFFFFF;border-radius:16px;padding:6px 8px;">{img(logo, size, h, 'Tiny Explorers Nursery & Preschool logo')}</td>
<td valign="middle" style="padding-left:12px;">
<div style="font-family:{SERIF};font-size:{22 if size > 40 else 19}px;line-height:24px;color:{word};">Tiny Explorers</div>
<div style="padding-top:3px;">{mono('Nursery &amp; Preschool', sub, 10, 1.6, 500)}</div>
</td></tr></table>"""

# ── Card shell ───────────────────────────────────────────────────────
def card_open(radius=28):
    return (f'<tr><td><table role="presentation" width="100%" cellspacing="0" cellpadding="0" border="0" bgcolor="#FFFFFF" '
            f'style="background:#FFFFFF;border-radius:{radius}px;border:1px solid {C["border"]};border-collapse:separate;overflow:hidden;">')

def card_close():
    return '</table></td></tr>'

def section(inner, top=0, bottom=0, x=44, bg=None):
    b = f' bgcolor="{bg}"' if bg else ''
    bs = f'background:{bg};' if bg else ''
    return f'<tr><td class="px"{b} style="{bs}padding:{top}px {x}px {bottom}px;">{inner}</td></tr>'

# ── Parent hero ──────────────────────────────────────────────────────
def hero(accent, eyebrow, title_html, lead, seal=False, art='doodle'):
    bg = ACCENTS[accent][0]
    seal_html = f'<div style="padding-bottom:10px;">{img("seal-success.png", 72, 72, "")}</div>' if seal else ''
    return f"""<tr><td class="hero-pad" bgcolor="{bg}" style="background:{bg};border-radius:27px 27px 0 0;padding:32px 40px 40px 44px;">
<table role="presentation" width="100%" cellspacing="0" cellpadding="0" border="0"><tr>
<td valign="top" class="stack" style="padding-bottom:26px;">{lockup()}</td></tr></table>
<table role="presentation" width="100%" cellspacing="0" cellpadding="0" border="0"><tr>
<td valign="top" class="stack">
{seal_html}{pill(eyebrow)}
{h1(title_html)}
{p(lead, 17, 27, C['ink'], 400, 0, 0)}
</td>
<td valign="bottom" class="hide-m" width="180" style="width:180px;padding-left:16px;">{img('hero-doodle.png', 180, 150, '')}</td>
</tr></table>
</td></tr>"""

def hero_welcome(title_html, lead):
    """Most celebratory hero: peach field, logo in an arch with sun + sparkles.
    dir=rtl puts the art on the right on desktop and on top when stacked on mobile."""
    bg = C['peach']
    return f"""<tr><td class="hero-pad" bgcolor="{bg}" style="background:{bg};border-radius:27px 27px 0 0;padding:36px 36px 36px 44px;">
<table role="presentation" width="100%" cellspacing="0" cellpadding="0" border="0" dir="rtl"><tr>
<td dir="ltr" valign="middle" class="stack center-m" width="240" style="width:240px;">{img('welcome-hero-art.png', 240, 270, 'Tiny Explorers Nursery & Preschool logo: children with books, a globe and stars', 'margin:0 auto;')}</td>
<td dir="ltr" valign="middle" class="stack stack-first" style="padding-right:20px;">
<div style="padding-bottom:16px;">{mono('Hamilton &middot; Bermuda', C['ink'], 10, 1.8)}</div>
{pill("you're subscribed!")}
{h1(title_html)}
{p(lead, 17, 27, C['ink'], 400, 0, 0)}
</td></tr></table>
</td></tr>"""

# ── Content blocks ───────────────────────────────────────────────────
def status_card(icon, title, body, tint, fg):
    """Success / info / attention card: tinted, icon + bold line + support text."""
    return f"""<table role="presentation" width="100%" cellspacing="0" cellpadding="0" border="0" bgcolor="{tint}" style="background:{tint};border-radius:18px;border-collapse:separate;">
<tr><td style="padding:18px 20px;">
<table role="presentation" width="100%" cellspacing="0" cellpadding="0" border="0"><tr>
<td valign="top" width="44" style="width:44px;padding-right:14px;">{img(f'icon-{icon}.png', 44, 44, '')}</td>
<td valign="middle">
<div style="font-family:{SANS};font-size:16px;line-height:22px;font-weight:600;color:{fg};">{title}</div>
<div style="font-family:{SANS};font-size:14px;line-height:21px;color:{C['ink_soft']};padding-top:2px;">{body}</div>
</td></tr></table></td></tr></table>"""

def info_card(inner, bg=None, pad='22px 24px', border=True):
    bg = bg or C['paper']
    bd = f'border:1px solid {C["border"]};' if border else ''
    return (f'<table role="presentation" width="100%" cellspacing="0" cellpadding="0" border="0" bgcolor="{bg}" '
            f'style="background:{bg};border-radius:18px;{bd}border-collapse:separate;"><tr><td style="padding:{pad};">{inner}</td></tr></table>')

def divider(color='orange', align='left'):
    return f'<table role="presentation" cellspacing="0" cellpadding="0" border="0" align="{align}" style="margin:0 0 14px;"><tr><td>{img(f"divider-squiggle-{color}.png", 120, 17, "")}</td></tr></table><div style="clear:both;"></div>'

def data_rows(rows, label_w='38%'):
    """Submitted-data rows. rows: [(label, value)]. value None → optional row (hide when empty)."""
    out = []
    for i, (label, value) in enumerate(rows):
        bt = f'border-top:1px dashed {C["border"]};' if i else ''
        out.append(f"""<tr>
<td class="row-label" valign="top" width="{label_w}" style="width:{label_w};{bt}padding:12px 16px 12px 0;">{mono(label, C['gray'], 11, 1.4)}</td>
<td class="row-value" valign="top" style="{bt}padding:11px 0 12px;font-family:{SANS};font-size:15px;line-height:22px;color:{C['ink']};word-break:break-word;">{value}</td></tr>""")
    return f'<table role="presentation" width="100%" cellspacing="0" cellpadding="0" border="0">{"".join(out)}</table>'

def summary_card(title, rows, note=None):
    n = p(note, 13, 20, C['gray'], 400, 12, 0) if note else ''
    return info_card(f'<div style="padding-bottom:8px;">{mono(title, C["ink"], 11, 1.8, 600)}</div>{data_rows(rows)}{n}')

def steps(items, accent='green'):
    """Numbered next steps. items: [(title, body, done)]."""
    _, tint, fg, _ = ACCENTS[accent]
    rows = []
    for i, (t, b, done) in enumerate(items, 1):
        if done:
            badge = f'<td width="36" height="36" align="center" valign="middle" bgcolor="{ACCENTS[accent][0]}" style="width:36px;height:36px;border-radius:36px;background:{ACCENTS[accent][0]};font-family:{SANS};font-size:16px;font-weight:700;color:{C["ink"]};">&#10003;</td>'
        else:
            badge = f'<td width="34" height="34" align="center" valign="middle" style="width:34px;height:34px;border-radius:36px;border:1px solid {C["border"]};background:#FFFFFF;font-family:{SERIF};font-style:italic;font-size:18px;color:{C["ink"]};">{i}</td>'
        status = mono('Done', fg, 10, 1.6, 600) if done else ''
        last = i == len(items)
        line = '' if last else f'<tr><td align="center" style="padding:4px 0;"><table role="presentation" cellspacing="0" cellpadding="0" border="0"><tr><td width="2" height="22" bgcolor="{C["border"]}" style="width:2px;height:22px;background:{C["border"]};font-size:0;line-height:0;">&nbsp;</td></tr></table></td></tr>'
        rows.append(f"""<tr><td valign="top" width="36" style="width:36px;">
<table role="presentation" cellspacing="0" cellpadding="0" border="0"><tr>{badge}</tr>{line}</table></td>
<td valign="top" style="padding:5px 0 0 16px;">
<div style="font-family:{SANS};font-size:16px;line-height:22px;font-weight:600;color:{C['ink']};">{t}&nbsp;&nbsp;{status}</div>
<div style="font-family:{SANS};font-size:14px;line-height:21px;color:{C['ink_soft']};padding:2px 0 {0 if last else 10}px;">{b}</div></td></tr>""")
    return f'<table role="presentation" width="100%" cellspacing="0" cellpadding="0" border="0">{"".join(rows)}</table>'

def tracker(stages):
    """Horizontal status tracker (stacks on mobile). stages: [(icon, label, state_text, state)] state: done|next|later"""
    cells = []
    for i, (icon, label, st, state) in enumerate(stages):
        if state == 'done':
            bg, bd, stc = C['t_green'], C['green'], C['x_green']
        elif state == 'next':
            bg, bd, stc = C['t_butter'], C['butter'], C['x_butter']
        else:
            bg, bd, stc = C['paper'], C['border'], C['gray']
        pad = 'padding-left:6px;padding-right:6px;' if 0 < i < len(stages) - 1 else ('padding-right:6px;' if i == 0 else 'padding-left:6px;')
        cls = 'stack' + (' stack-gap' if i else ' stack-first')
        cells.append(f"""<td class="{cls}" valign="top" width="33%" style="width:33%;{pad}">
<table role="presentation" width="100%" cellspacing="0" cellpadding="0" border="0" bgcolor="{bg}" style="background:{bg};border-radius:16px;border-top:4px solid {bd};border-collapse:separate;">
<tr><td valign="top" height="112" style="padding:14px 14px 16px;height:112px;">
{img(f'icon-{icon}.png', 36, 36, '')}
<div style="padding-top:10px;">{mono(st, stc, 10, 1.6, 600)}</div>
<div style="font-family:{SERIF};font-size:19px;line-height:23px;color:{C['ink']};padding-top:3px;">{label}</div>
</td></tr></table></td>""")
    return f'<table role="presentation" width="100%" cellspacing="0" cellpadding="0" border="0"><tr>{"".join(cells)}</tr></table>'

def tiles2x2(items):
    """Expectation tiles. items: [(icon, title, body)] → 2 columns desktop, 1 column mobile."""
    def tile(it):
        icon, t, b = it
        return info_card(f"""{img(f'icon-{icon}.png', 44, 44, '')}
<div style="padding-top:12px;">{h3(t, 20, 24, 4)}</div>
<div style="font-family:{SANS};font-size:14px;line-height:21px;color:{C['ink_soft']};">{b}</div>""", C['cream'], '20px 20px 22px', False)
    rows = []
    for i in range(0, len(items), 2):
        a, b = items[i], items[i + 1]
        rows.append(f"""<tr><td class="stack stack-first" valign="top" width="50%" style="width:50%;padding:0 6px 12px 0;">{tile(a)}</td>
<td class="stack tile-r" valign="top" width="50%" style="width:50%;padding:0 0 12px 6px;">{tile(b)}</td></tr>""")
    return f'<table role="presentation" width="100%" cellspacing="0" cellpadding="0" border="0">{"".join(rows)}</table>'

def quote_block(subject, message, accent='blue'):
    _, tint, fg, _ = ACCENTS[accent]
    s = f'<div style="padding-bottom:6px;">{mono("Subject", C["gray"], 10, 1.6)}</div><div style="font-family:{SANS};font-size:16px;line-height:23px;font-weight:600;color:{C["ink"]};padding-bottom:14px;">{subject}</div>' if subject else ''
    return f"""<table role="presentation" width="100%" cellspacing="0" cellpadding="0" border="0" bgcolor="{C['paper']}" style="background:{C['paper']};border-radius:4px 18px 18px 4px;border-left:4px solid {ACCENTS[accent][0]};border-collapse:separate;">
<tr><td style="padding:20px 22px 22px;">{s}
<div style="padding-bottom:6px;">{mono('Your message', C['gray'], 10, 1.6)}</div>
<div style="font-family:{SANS};font-size:16px;line-height:26px;color:{C['ink']};white-space:pre-line;word-break:break-word;">{message}</div>
</td></tr></table>"""

def help_card(accent='peach', line="Have a question, or something to add? We&rsquo;d love to hear from you."):
    tint = C['t_peach']
    return f"""<table role="presentation" width="100%" cellspacing="0" cellpadding="0" border="0" bgcolor="{tint}" style="background:{tint};border-radius:20px;border-collapse:separate;">
<tr><td class="help-pad" style="padding:22px 24px;">
<table role="presentation" width="100%" cellspacing="0" cellpadding="0" border="0"><tr>
<td valign="top" width="44" style="width:44px;padding-right:16px;">{img('icon-mail.png', 44, 44, '')}</td>
<td valign="top">
{h3('Here to help', 21, 26, 4)}
{p(line, 15, 23, C['ink_soft'], 400, 0, 10)}
<div style="font-family:{SANS};font-size:15px;line-height:22px;">{link(EMAIL, 'mailto:' + EMAIL, C['ink'], True, 600)}</div>
<div style="padding-top:4px;">{mono('Hamilton, Bermuda', C['gray'], 10, 1.6)}</div>
</td></tr></table></td></tr></table>"""

def signoff(line='With warmth,'):
    return f"""<div style="font-family:{SERIF};font-style:italic;font-size:21px;line-height:26px;color:{C['ink']};">{line}</div>
<div style="font-family:{SANS};font-size:15px;line-height:22px;color:{C['ink_soft']};padding-top:2px;">The Tiny Explorers team</div>"""

# ── Footers ──────────────────────────────────────────────────────────
def footer_parent(reason, unsubscribe_url=None):
    """Parent footer. unsubscribe_url (newsletter emails only) must already be attribute-safe."""
    unsub = ''
    if unsubscribe_url:
        unsub = f"""<tr><td align="center" style="padding:6px 0 0;">
<a href="{unsubscribe_url}" style="display:inline-block;padding:10px 14px;font-family:{SANS};font-size:13px;line-height:18px;font-weight:600;color:{C['ink']};text-decoration:underline;text-underline-offset:3px;">Unsubscribe</a>
</td></tr>"""
    return f"""<tr><td class="px" align="center" style="padding:30px 32px 0;">
<table role="presentation" width="100%" cellspacing="0" cellpadding="0" border="0">
<tr><td align="center" style="padding-bottom:12px;">{img('footer-sparkles.png', 64, 20, '', 'margin:0 auto;')}</td></tr>
<tr><td align="center" style="font-family:{SERIF};font-style:italic;font-size:19px;line-height:25px;color:{C['ink']};padding-bottom:10px;">Where Learning Blossoms, and Adventures Begin.</td></tr>
<tr><td align="center" style="font-family:{SANS};font-size:13px;line-height:20px;color:{C['gray']};">Tiny Explorers Nursery &amp; Preschool<br>Hamilton, Bermuda<br>{link(EMAIL, 'mailto:' + EMAIL, C['gray'], True, 400)}</td></tr>
<tr><td align="center" style="padding:18px 0 0;"><table role="presentation" width="120" cellspacing="0" cellpadding="0" border="0"><tr><td style="border-top:1px dashed {C['border']};font-size:0;line-height:0;">&nbsp;</td></tr></table></td></tr>
<tr><td align="center" style="padding:14px 10px 0;font-family:{SANS};font-size:12px;line-height:19px;color:{C['gray']};">{reason}</td></tr>
{unsub}
</table></td></tr>"""

def footer_staff(source, privacy=True):
    priv = (f'<div style="padding-top:8px;">This email contains personal information about a family. Please handle it in line with the '
            f'Tiny Explorers Privacy &amp; Confidentiality Policy and avoid forwarding it outside the team.</div>') if privacy else ''
    return f"""<tr><td class="px" style="padding:22px 28px 0;">
<table role="presentation" width="100%" cellspacing="0" cellpadding="0" border="0"><tr><td style="font-family:{SANS};font-size:12px;line-height:19px;color:{C['gray']};">
<div>{mono('Automated &middot; staff only', C['gray'], 10, 1.6, 600)}</div>
<div style="padding-top:8px;">{source}</div>{priv}
<div style="padding-top:8px;">Tiny Explorers Nursery &amp; Preschool &middot; Hamilton, Bermuda</div>
</td></tr></table></td></tr>"""

# ── Staff building blocks ────────────────────────────────────────────
def staff_band(right='Staff notification'):
    return f"""<tr><td bgcolor="{C['ink']}" style="background:{C['ink']};border-radius:21px 21px 0 0;padding:16px 28px;" class="px">
<table role="presentation" width="100%" cellspacing="0" cellpadding="0" border="0"><tr>
<td valign="middle">{lockup('dark', 34)}</td>
<td valign="middle" align="right" class="hide-m">{mono(right, C['staff_meta'], 10, 1.8, 600)}</td>
</tr></table></td></tr>"""

def accent_rule(color):
    return f'<tr><td height="5" bgcolor="{color}" style="height:5px;background:{color};font-size:0;line-height:0;">&nbsp;</td></tr>'

def fact_tiles(facts):
    """Key facts strip: [(label, value)] → 3 columns desktop, stacked on mobile."""
    n = len(facts)
    cells = []
    for i, (l, v) in enumerate(facts):
        pad = 'padding:0 4px;' if 0 < i < n - 1 else ('padding:0 4px 0 0;' if i == 0 else 'padding:0 0 0 4px;')
        cls = 'stack' + (' stack-gap' if i else ' stack-first')
        cells.append(f"""<td class="{cls}" valign="top" width="{100//n}%" style="width:{100//n}%;{pad}">
<table role="presentation" width="100%" cellspacing="0" cellpadding="0" border="0" bgcolor="{C['cream']}" style="background:{C['cream']};border-radius:14px;border-collapse:separate;"><tr><td style="padding:12px 14px 13px;">
<div>{mono(l, C['gray'], 10, 1.5)}</div>
<div style="font-family:{SANS};font-size:15px;line-height:21px;font-weight:600;color:{C['ink']};padding-top:4px;word-break:break-word;">{v}</div>
</td></tr></table></td>""")
    return f'<table role="presentation" width="100%" cellspacing="0" cellpadding="0" border="0"><tr>{"".join(cells)}</tr></table>'

def group_card(icon, title, rows, extra_note=None):
    note = (f'<div style="padding-top:10px;font-family:{SANS};font-size:12px;line-height:18px;color:{C["gray"]};font-style:italic;">{extra_note}</div>'
            if extra_note else '')
    return f"""<table role="presentation" width="100%" cellspacing="0" cellpadding="0" border="0" bgcolor="#FFFFFF" style="background:#FFFFFF;border:1px solid {C['border']};border-radius:16px;border-collapse:separate;">
<tr><td style="padding:14px 18px 6px;">
<table role="presentation" cellspacing="0" cellpadding="0" border="0"><tr>
<td valign="middle" style="padding-right:10px;">{img(f'icon-{icon}.png', 28, 28, '')}</td>
<td valign="middle">{mono(title, C['ink'], 11, 1.8, 600)}</td></tr></table>
</td></tr>
<tr><td style="padding:2px 18px 8px;">{data_rows(rows, '36%')}{note}</td></tr></table>"""

def message_panel(message, accent_color, label='Message', size=17):
    return f"""<table role="presentation" width="100%" cellspacing="0" cellpadding="0" border="0" bgcolor="{C['paper']}" style="background:{C['paper']};border-radius:4px 16px 16px 4px;border-left:4px solid {accent_color};border-collapse:separate;">
<tr><td style="padding:18px 20px 20px;">
<div style="padding-bottom:8px;">{mono(label, C['gray'], 10, 1.6, 600)}</div>
<div style="font-family:{SANS};font-size:{size}px;line-height:{round(size*1.6)}px;color:{C['ink']};white-space:pre-line;word-break:break-word;">{message}</div>
</td></tr></table>"""
