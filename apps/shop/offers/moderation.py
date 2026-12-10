"""Chat safety until the ML engineer's moderation exists (Part B, B6; D128).

Buyers and sellers must deal through Samwab: a message that shares a way to reach
someone or pay outside Samwab is blocked (not delivered; the sender is told why).
This is a deliberately simple Django check; the ML service's
``/v1/moderate/message`` replaces it when it is built. Prices ("$12,500.00",
"7200 dollars") and years are fine.
"""

import re
from dataclasses import dataclass, field

from apps.shop.offers.enums import Moderation

_MONEY = re.compile(
    r"\$\s?\d[\d,]*(?:\.\d{1,2})?|\d[\d,]*(?:\.\d{1,2})?\s?(?:usd|dollars?)\b", re.I
)
_EMAIL = re.compile(
    r"[\w.+-]+\s*(?:@|\(at\)|\[at\]|\sat\s)\s*[\w-]+\s*(?:\.|\(dot\)|\[dot\]|\sdot\s)\s*[a-z]{2,}",
    re.I,
)
_PHONE = re.compile(r"(?:\+?\d[\s().\-]*){7,}")
_LINK = re.compile(
    r"https?://|www\.|\b[\w-]+\.(?:com|net|org|io|co|me|ly|link|app|shop|store|ng|uk|us)\b",
    re.I,
)
_HANDLE = re.compile(r"(?<![\w.])@[a-z0-9_.]{3,}", re.I)
_OFF_PLATFORM = re.compile(
    r"\b(?:whats\s?app|wa\.me|telegram|signal|instagram|insta|snap(?:chat)?|wechat|"
    r"facebook|messenger|tiktok|dm me|text me|call me)\b",
    re.I,
)
_OFF_PLATFORM_PAYMENT = re.compile(
    r"\b(?:cash\s?app|venmo|zelle|paypal|bank transfer|wire (?:me|it)|crypto|bitcoin|usdt)\b",
    re.I,
)

WARNING = (
    "For your safety, keep contact and payment on Samwab. We didn't send this message "
    "because it looks like it shares a phone number, email, link or another way to "
    "deal outside Samwab."
)


@dataclass
class Decision:
    status: str = Moderation.ALLOWED
    reasons: list[str] = field(default_factory=list)


def check(text: str) -> Decision:
    without_prices = _MONEY.sub(" ", text)
    reasons = [
        code
        for code, pattern in (
            ("email_address", _EMAIL),
            ("phone_number", _PHONE),
            ("link", _LINK),
            ("social_handle", _HANDLE),
            ("off_platform_contact", _OFF_PLATFORM),
            ("off_platform_payment", _OFF_PLATFORM_PAYMENT),
        )
        if pattern.search(without_prices)
    ]
    if reasons:
        return Decision(Moderation.BLOCKED, reasons)
    return Decision()
