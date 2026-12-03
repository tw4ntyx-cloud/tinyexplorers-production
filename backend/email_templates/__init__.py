"""Tiny Explorers automated email templates (approved Claude Design system).

components.py  design tokens and email-safe building blocks (ported from the design package)
emails.py      one builder per automated email, mapped to the real form fields
assets/        images, served publicly by the API at /email-assets/
"""
from .emails import (  # noqa: F401
    RenderedEmail,
    admissions_confirmation,
    admissions_staff,
    enrollment_confirmation,
    enrollment_staff,
    inquiry_confirmation,
    inquiry_staff,
    newsletter_welcome,
)

ASSETS_DIR = __import__("pathlib").Path(__file__).resolve().parent / "assets"
