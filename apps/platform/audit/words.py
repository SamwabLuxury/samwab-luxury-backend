"""The audit log in words (build E23): "Piece: check result recorded", not
``pieces.piece.verification_set``.

``action`` is ``<app>.<model>.<verb>``. The model part becomes the model's own plain
name (its ``verbose_name``); the verb becomes the phrase in ``VERBS``, or the verb
with spaces when it has none.
"""

from django.apps import apps
from django.contrib import admin
from django.db.models import Model
from django.urls import NoReverseMatch, reverse

VERBS = {
    "created": "added",
    "changed": "changed",
    "deleted": "deleted",
    "retired": "retired",
    "restored": "brought back",
    "activated": "made active",
    "drafted": "new draft made",
    "custody_moved": "moved",
    "verification_set": "check result recorded",
    "materials_changed": "materials changed",
    "published": "published",
    "withdrawn": "withdrawn",
    "issued": "issued",
    "announced": "emailed to the list",
    "two_step_enabled": "two-step login turned on",
    "two_step_reset": "two-step login reset",
    "two_step_recovery_code_used": "recovery code used",
}


def model_of(object_type: str) -> type[Model] | None:
    try:
        return apps.get_model(object_type)
    except (LookupError, ValueError):
        return None


def describe(action: str) -> str:
    """``pieces.piece.verification_set`` -> "Piece: check result recorded"."""
    object_type, _, verb = action.rpartition(".")
    model = model_of(object_type)
    name = str(model._meta.verbose_name) if model else object_type.rpartition(".")[2]
    return f"{name[:1].upper()}{name[1:]}: {VERBS.get(verb, verb.replace('_', ' '))}"


def change_page(object_type: str, object_id: object) -> str | None:
    """The admin page of the row, when the admin shows that kind of row."""
    model = model_of(object_type)
    if model is None or object_id is None or model not in admin.site._registry:
        return None
    meta = model._meta
    try:
        return reverse(f"admin:{meta.app_label}_{meta.model_name}_change", args=[object_id])
    except NoReverseMatch:  # pragma: no cover - every registered model has a change page
        return None
