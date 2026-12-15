"""Who sees and sets seller prices in the admin (build E42).

Reviewers already decide each bag, so they also set the price when there are too
few past sales. Catalog editors keep the past sales, so they own the adjustment
rules, and they approve the price job's candidates as past sales (E52). Finance can
read the rules.
"""

from apps.users.accounts import roles
from apps.users.accounts.permissions import Grants

ROLE_PERMISSIONS: Grants = {
    roles.REVIEWER: {
        "pricerecommendation": ("view", "change"),
        "priceadjustmentrules": ("view",),
        "comparablecandidate": ("view",),
    },
    roles.CATALOG_EDITOR: {
        "pricerecommendation": ("view",),
        "priceadjustmentrules": ("view", "add", "change"),
        "comparablecandidate": ("view", "change"),
    },
    roles.FINANCE: {"priceadjustmentrules": ("view",)},
    roles.INTAKE_STAFF: {"pricerecommendation": ("view",)},
}
