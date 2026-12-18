"""Sell submissions in the admin: reviewers and intake staff look; nobody edits them there.

Sellers change their own submissions through the API. Staff decisions on a bag
come with the review queue (build E41).
"""

from apps.users.accounts import roles
from apps.users.accounts.permissions import Grants

ROLE_PERMISSIONS: Grants = {
    # Build E41: reviewers decide bags in the review queue.
    roles.REVIEWER: {
        "sellsubmission": ("view", "review"),
        "bagtoreview": ("view",),
        "submissionphoto": ("view",),
        # Build E54: her live camera sessions and their random checks.
        "capturesession": ("view",),
        "captureposecheck": ("view",),
        # Build E55: the designs authenticated before listing.
        "authenticatefirstrule": ("view", "add", "change"),
    },
    roles.INTAKE_STAFF: {
        "authenticatefirstrule": ("view",),
        "sellsubmission": ("view",),
        "submissionphoto": ("view",),
        "capturesession": ("view",),
        "captureposecheck": ("view",),
    },
}
