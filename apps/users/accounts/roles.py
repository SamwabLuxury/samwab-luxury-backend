"""Roles a user can hold. Each role is a Django group with the same name.

Every account can buy, so there is no buyer role. The other roles are earned:

- ``owner``: added when Stripe enables her payouts.
- ``dealer``: added when an admin approves her dealer application.
- the staff roles: given by an admin.

Never grant a role because of what someone chose at sign-up. The sign-up
choice (``User.signup_intent``) only decides which onboarding she sees.
"""

from typing import Final

OWNER: Final = "owner"
DEALER: Final = "dealer"
INTAKE_STAFF: Final = "intake_staff"
REVIEWER: Final = "reviewer"
CATALOG_EDITOR: Final = "catalog_editor"
PARTNER: Final = "partner"
SUPPORT: Final = "support"
FINANCE: Final = "finance"
ADMIN: Final = "admin"

# Every role, in the order the API lists them.
ALL_ROLES: Final = (
    OWNER,
    DEALER,
    INTAKE_STAFF,
    REVIEWER,
    CATALOG_EDITOR,
    PARTNER,
    SUPPORT,
    FINANCE,
    ADMIN,
)

# What each role does, in plain words, for the account page's roles checklist (E23).
ROLE_DESCRIPTIONS: Final = {
    OWNER: "Owner: has a payout account and can consign pieces",
    DEALER: "Dealer: approved to place standing bids",
    INTAKE_STAFF: "Intake staff: books pieces in, adds photos, condition reports and listings",
    REVIEWER: "Reviewer: checks whether pieces are authentic, which issues their passport",
    CATALOG_EDITOR: "Catalog editor: brands, designs, materials, past sales and drops",
    PARTNER: "Partner: a partner site (not used yet)",
    SUPPORT: "Support: reads orders, payments and the mailing list to help buyers",
    FINANCE: "Finance: reads orders, payments and prices",
    ADMIN: "Admin: reserved for the owners (not used yet)",
}
