"""The admin site's menu, grouped by task in plain words (build E16).

Each item shows only to people allowed to open it (their role's ``view``
permission), so a role's menu lists exactly its own screens. The Technical group
(audit log, request keys, Stripe events, login emails) is for superusers.

Imported by the settings, so it must not import models: links are lazy.
"""

from collections.abc import Callable
from typing import Any

from django.http import HttpRequest
from django.urls import reverse_lazy

Allowed = Callable[[HttpRequest], bool]


def can_view(app_label: str, model: str) -> Allowed:
    def allowed(request: HttpRequest) -> bool:
        user = request.user
        return bool(
            user.is_active
            and user.is_staff
            and (
                user.has_perm(f"{app_label}.view_{model}")
                or user.has_perm(f"{app_label}.change_{model}")
            )
        )

    return allowed


def can_import(request: HttpRequest) -> bool:
    """The stock import (E24) adds pieces and listings, so it needs both."""
    user = request.user
    return bool(user.is_staff and user.has_perms(("pieces.add_piece", "listings.add_listing")))


def superuser_only(request: HttpRequest) -> bool:
    return bool(request.user.is_superuser)


def item(
    title: str, icon: str, app_label: str, model: str, *, technical: bool = False
) -> dict[str, Any]:
    return {
        "title": title,
        "icon": icon,
        "link": reverse_lazy(f"admin:{app_label}_{model}_changelist"),
        "permission": superuser_only if technical else can_view(app_label, model),
    }


# Build A2 (`admin-design-plan.md`): grouped by the job staff are doing, not by where
# the code lives. Home first, then Intake (the vault), Catalog (what is for sale and
# how it is described), Orders, Money, People, Technical. A group shows only if one
# of its items does.
NAVIGATION: list[dict[str, Any]] = [
    {
        "title": "Samwab",
        "items": [{"title": "Home", "icon": "home", "link": reverse_lazy("admin:index")}],
    },
    {
        "title": "Intake",
        "separator": True,
        "items": [
            item("Pieces", "diamond", "pieces", "piece"),
            {
                "title": "Import stock",
                "icon": "upload_file",
                "link": reverse_lazy("admin:listings_listing_import_stock"),
                "permission": can_import,
            },
            item("Passports", "badge", "passports", "passport"),
            item("Condition reports", "fact_check", "passports", "conditionreport"),
            item("Restorations", "build", "passports", "restoration"),
            item("Review queue", "fact_check", "submissions", "bagtoreview"),
            item("Seller prices", "sell", "pricing", "pricerecommendation"),
            item("Offers", "handshake", "offers", "offer"),
            item("Conversations", "forum", "offers", "conversation"),
            item("Sell submissions", "add_a_photo", "submissions", "sellsubmission"),
            item("Authenticate-first designs", "verified", "submissions", "authenticatefirstrule"),
        ],
    },
    {
        "title": "Catalog",
        "separator": True,
        "items": [
            item("Pieces for sale", "sell", "listings", "listing"),
            item("Drops", "event", "listings", "drop"),
            item("Brands", "workspace_premium", "catalog", "brand"),
            item("Designs", "styler", "catalog", "productmodel"),
            item("Categories", "category", "catalog", "category"),
            item("Materials", "texture", "catalog", "material"),
            item("Photo checklists", "photo_camera", "catalog", "captureprotocol"),
        ],
    },
    {
        "title": "Orders",
        "separator": True,
        "items": [item("Orders", "shopping_bag", "orders", "order")],
    },
    {
        "title": "Money",
        "separator": True,
        "items": [
            item("Refunds", "currency_exchange", "orders", "orderrefund"),
            item("Chargebacks", "gpp_maybe", "payments", "dispute"),
            item("Past sales (price research)", "query_stats", "catalog", "comparablesale"),
            item("Price candidates (to approve)", "fact_check", "pricing", "comparablecandidate"),
        ],
    },
    {
        "title": "People",
        "separator": True,
        "collapsible": True,
        "items": [
            item("Accounts", "person", "accounts", "user"),
            item("Mailing list", "mail", "mailing_list", "listmember"),
            item("Legal texts", "gavel", "legal", "legaldocument"),
            item("Terms accepted", "task_alt", "legal", "termsacceptance"),
            item("Consents", "verified_user", "legal", "consent"),
            item("Staff roles", "badge", "auth", "group", technical=True),
        ],
    },
    {
        "title": "Technical",
        "separator": True,
        "collapsible": True,
        "items": [
            item("Audit log", "history", "audit", "auditevent", technical=True),
            item("Stripe events", "receipt_long", "payments", "stripeevent", technical=True),
            item("Photo service jobs", "smart_toy", "ml", "mlrun", technical=True),
            item("Model versions", "model_training", "ml", "mlmodelversion", technical=True),
            item("Photo fingerprints", "fingerprint", "ml", "imageembedding", technical=True),
            item("Originality thresholds", "tune", "ml", "originalitythresholdset", technical=True),
            item("Originality decisions", "rule", "ml", "originalityassessment", technical=True),
            item("Price rules", "price_change", "pricing", "priceadjustmentrules", technical=True),
            item("Sell-flow emails", "mail", "submissions", "sellemail", technical=True),
            item("Saved request keys", "key", "idempotency", "idempotencykey", technical=True),
            item(
                "Login email addresses",
                "alternate_email",
                "account",
                "emailaddress",
                technical=True,
            ),
        ],
    },
]
