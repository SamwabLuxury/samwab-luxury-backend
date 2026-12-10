from django.db import models


class Party(models.TextChoices):
    BUYER = "buyer", "Buyer"
    SELLER = "seller", "Seller"


class OfferStatus(models.TextChoices):
    OPEN = "open", "Open"
    ACCEPTED = "accepted", "Accepted"
    COUNTERED = "countered", "Countered"
    DECLINED = "declined", "Declined"
    AUTO_DECLINED = "auto_declined", "Declined (below the lowest price)"
    EXPIRED = "expired", "Expired"
    WITHDRAWN = "withdrawn", "Withdrawn"


class MessageKind(models.TextChoices):
    TEXT = "text", "Text"
    OFFER_EVENT = "offer_event", "Offer"
    SYSTEM = "system", "Samwab"


class Moderation(models.TextChoices):
    ALLOWED = "allowed", "Allowed"
    WARNED = "warned", "Warned"
    BLOCKED = "blocked", "Blocked"
    PENDING_REVIEW = "pending_review", "Pending review"


class ReservationStatus(models.TextChoices):
    ACTIVE = "active", "Waiting for payment"
    PAID = "paid", "Paid"
    LAPSED = "lapsed", "Lapsed"
