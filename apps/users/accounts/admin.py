from typing import Any

from allauth.mfa.models import Authenticator
from django import forms
from django.contrib import admin
from django.contrib.auth.admin import GroupAdmin as DjangoGroupAdmin
from django.contrib.auth.admin import UserAdmin as DjangoUserAdmin
from django.contrib.auth.models import Group
from django.http import HttpRequest
from django.urls import reverse
from django.utils.html import format_html
from django.utils.safestring import SafeString

from apps.platform.core.admin_look import (
    AdminPasswordChangeForm,
    CheckboxSelectMultiple,
    ModelAdmin,
    UserChangeForm,
    UserCreationForm,
)
from apps.users.accounts import roles, services
from apps.users.accounts.models import User

# allauth.mfa registers its authenticators in the admin. Removing one there would skip
# the audit log, so the screen is taken away: reset with `manage.py reset_two_step`.
admin.site.unregister(Authenticator)


class UserAddForm(UserCreationForm):  # type: ignore[type-arg]
    class Meta:
        model = User
        fields = ("email",)


class RoleChoices(forms.ModelMultipleChoiceField):  # type: ignore[type-arg]
    """Roles as a checklist, each with what it lets the person do (E23)."""

    def label_from_instance(self, obj: Any) -> str:
        return str(roles.ROLE_DESCRIPTIONS.get(obj.name, obj.name))


class UserEditForm(UserChangeForm):  # type: ignore[type-arg]
    groups = RoleChoices(
        queryset=Group.objects.order_by("name"),
        required=False,
        widget=CheckboxSelectMultiple,
        label="Roles",
        help_text='Staff also need "Is staff" switched on. Each role sees only its own screens.',
    )

    class Meta:
        model = User
        fields = "__all__"


@admin.register(User)
class UserAdmin(DjangoUserAdmin, ModelAdmin):  # type: ignore[type-arg]
    """Django's user admin, adjusted for login by email.

    Every add or change is audited, roles (groups) included. Roles are saved after
    the account itself (in ``save_related``), so the event is written there.
    """

    add_form = UserAddForm
    form = UserEditForm
    change_password_form = AdminPasswordChangeForm

    ordering = ("-id",)
    list_display = ("email", "first_name", "last_name", "country", "is_staff", "is_active")
    list_filter = ("signup_intent", "is_staff", "is_superuser", "is_active", "is_house_account")
    search_fields = ("email", "first_name", "last_name")
    readonly_fields = (
        "id",
        "password_action",
        "signup_intent",
        "last_login",
        "created_at",
        "updated_at",
    )

    @admin.display(description="Password")
    def password_action(self, user: User) -> SafeString:
        """No password hash on screen: only whether there is one, and how to set it."""
        page = reverse("admin:auth_user_password_change", args=[user.pk])
        state = "Set" if user.has_usable_password() else "No password (signs in by email code)"
        return format_html(
            '{} · <a class="text-link" href="{}">Set a new password</a>', state, page
        )

    fieldsets = (
        (None, {"fields": ("email", "password_action")}),
        (
            "Personal details",
            {"fields": ("first_name", "last_name", "country", "locale", "timezone")},
        ),
        (
            "Account",
            {
                "fields": (
                    "is_active",
                    "signup_intent",
                    "is_house_account",
                    "verification_tier",
                    "anonymised_at",
                )
            },
        ),
        (
            "Staff access",
            {"fields": ("is_staff", "groups", "is_superuser")},
        ),
        ("Dates", {"fields": ("last_login", "created_at", "updated_at")}),
        ("Technical", {"classes": ("collapse",), "fields": ("id",)}),
    )
    add_fieldsets = (
        (
            None,
            {
                "classes": ("wide",),
                "fields": ("email", "usable_password", "password1", "password2"),
            },
        ),
    )

    def save_model(self, request: HttpRequest, obj: Any, form: Any, change: bool) -> None:
        stored = User.objects.get(pk=obj.pk) if change else None
        obj._audit_before = None if stored is None else services.staff_view_of(stored)
        super().save_model(request, obj, form, change)

    def save_related(self, request: HttpRequest, form: Any, formsets: Any, change: bool) -> None:
        super().save_related(request, form, formsets, change)
        staff: User = request.user  # type: ignore[assignment]
        services.record_staff_edit(form.instance, before=form.instance._audit_before, by=staff)


# Roles are Django groups; show their screen in the same look. Their permissions are
# set in code after every migrate (``apps/<app>/permissions.py``), so edits here are undone.
admin.site.unregister(Group)


@admin.register(Group)
class RoleAdmin(DjangoGroupAdmin, ModelAdmin):  # type: ignore[type-arg]
    pass
