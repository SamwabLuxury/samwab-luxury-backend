"""Every customer email in one frame: the Figma "Emails" design (build E32b).

The frame (``templates/emails/base.html`` and ``base.txt``): the S monogram and
SAMWAB wordmark, an optional photo of the piece, a small gold label, a serif heading,
the message, an optional dark button, optional rows of label and value, and the sand
footer (Track an order · Returns · Concierge on WhatsApp, the passports line, the
company and its address). Each email template extends the frame and fills ``content``; the values
below come from ``site_context`` and the caller's context:

- ``preheader``: the inbox preview line; ``eyebrow``: the gold label;
  ``heading``: the serif heading (ends with a full stop, as in Figma);
- ``hero_url``: a photo with a full web address, or empty (no photo);
- ``button_url`` and ``button_label``; ``rows``: ``[{"label", "value"}]``;
- ``unsubscribe_url``: list emails only, shown in the footer.

Links point at the site (``FRONTEND_URL``), never at the API server. The footer's
Returns and Concierge links show only once their pages exist (settings).
"""

from typing import Any
from urllib.parse import urlsplit

from django.conf import settings
from django.core.mail import EmailMultiAlternatives
from django.template.loader import render_to_string

from apps.platform.core.storage import photo_links


def site_context() -> dict[str, Any]:
    """What every email's frame needs: the site's address, our name, footer links."""
    site_url = settings.FRONTEND_URL.rstrip("/")
    return {
        "site_url": site_url,
        "site_name": urlsplit(site_url).netloc or site_url,
        "company": settings.COMPANY_LEGAL_NAME,
        "company_address": settings.COMPANY_ADDRESS,
        "support_email": settings.SUPPORT_EMAIL,
        "orders_url": f"{site_url}/account/orders",
        "returns_url": settings.RETURNS_PAGE_URL,
        "concierge_url": settings.CONCIERGE_WHATSAPP_URL,
    }


def photo_url(piece: Any) -> str:
    """The piece's first listing photo at page size, if it has a full web address
    (Cloudinary on the live site); otherwise empty, and the email has no photo."""
    photo = piece.photos.filter(kind="listing").order_by("sort_order", "id").first()
    if photo is None:
        photo = piece.photos.order_by("sort_order", "id").first()
    return media_url(photo)


def media_url(photo: Any) -> str:
    """One photo at page size, if it has a full web address; otherwise empty."""
    if photo is None:
        return ""
    link = photo_links(photo.file.name)["medium"]
    return link if link.startswith("https://") else ""


def render(template_prefix: str, context: dict[str, Any]) -> tuple[str, str]:
    """Plain text and HTML of ``<prefix>.txt`` and ``<prefix>.html`` in the frame."""
    full = {**site_context(), **context}
    return (
        render_to_string(f"{template_prefix}.txt", full).strip() + "\n",
        render_to_string(f"{template_prefix}.html", full),
    )


def compose(
    subject: str,
    template_prefix: str,
    context: dict[str, Any],
    to: list[str],
    *,
    headers: dict[str, str] | None = None,
) -> EmailMultiAlternatives:
    """A ready-to-send email: text, HTML, our sender and, if set, our reply address."""
    text, html = render(template_prefix, context)
    message = EmailMultiAlternatives(
        subject,
        text,
        settings.DEFAULT_FROM_EMAIL,
        to,
        headers=headers,
        reply_to=[settings.SUPPORT_EMAIL] if settings.SUPPORT_EMAIL else None,
    )
    message.attach_alternative(html, "text/html")
    return message
