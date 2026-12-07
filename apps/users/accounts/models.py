from typing import ClassVar

from django.contrib.auth.base_user import AbstractBaseUser
from django.contrib.auth.models import PermissionsMixin
from django.core.validators import RegexValidator
from django.db import models
from django.db.models.functions import Lower

from apps.platform.core.models import BaseModel
from apps.users.accounts.enums import SignupIntent
from apps.users.accounts.managers import UserManager, normalise_email


class User(AbstractBaseUser, PermissionsMixin, BaseModel):
    """One person's account. Buyers, owners, dealers and staff are all users.

    People log in with their email address; there is no username.

    Every account can buy. Other roles (owner, dealer and the staff roles) are
    Django groups, added when the person has earned them; see ``roles.py``.
    One account can therefore buy, sell and bid.
    """

    email = models.EmailField(unique=True, max_length=254)
    first_name = models.CharField(max_length=150, blank=True)
    last_name = models.CharField(max_length=150, blank=True)
    country = models.CharField(
        max_length=2,
        blank=True,
        validators=[RegexValidator(r"^[A-Z]{2}$", "Use a two-letter country code, such as US.")],
        help_text="Two-letter country code (ISO 3166-1), such as NG or US.",
    )
    locale = models.CharField(max_length=10, default="en")
    timezone = models.CharField(max_length=64, default="UTC")

    is_active = models.BooleanField(
        default=True, help_text="Untick to block this account without deleting it."
    )
    is_staff = models.BooleanField(default=False, help_text="Can log in to the admin site.")
    is_house_account = models.BooleanField(
        default=False, help_text="Samwab's own account, which owns house stock."
    )
    verification_tier = models.PositiveSmallIntegerField(
        default=0, help_text="How far this person's identity has been checked. 0 means not yet."
    )
    signup_intent = models.CharField(
        max_length=10,
        choices=SignupIntent.choices,
        default=SignupIntent.BUYER,
        help_text="The sign-up page she came through. It starts her onboarding; it grants no role.",
    )
    anonymised_at = models.DateTimeField(
        null=True, blank=True, help_text="Set when personal details were removed on request."
    )
    # Profile (build E35, Figma 06 "Profile + edit profile").
    whatsapp_number = models.CharField(
        max_length=16,
        blank=True,
        validators=[
            RegexValidator(r"^\+[1-9]\d{6,14}$", "Use the international form, e.g. +13125550142.")
        ],
        help_text="For order updates on WhatsApp, in international form (+1…). Optional.",
    )
    receipt_name = models.CharField(
        max_length=150,
        blank=True,
        help_text="The name printed on receipts, if not her own name (a business, say).",
    )
    billing_address = models.ForeignKey(
        "addresses.Address",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="+",
        help_text="One of her saved addresses, printed on receipts.",
    )

    objects: ClassVar[UserManager] = UserManager()

    USERNAME_FIELD = "email"
    REQUIRED_FIELDS: ClassVar[list[str]] = []

    class Meta:
        db_table = "users"
        verbose_name = "account"  # buyers and staff alike (admin, E16)
        constraints = (
            # Emails are stored in lowercase only. Together with the unique rule on
            # the column, "Ada@x.com" and "ada@x.com" can never be two accounts.
            models.CheckConstraint(
                condition=models.Q(email=Lower("email")), name="users_email_is_lowercase"
            ),
            models.CheckConstraint(
                condition=models.Q(signup_intent__in=SignupIntent.values),
                name="users_signup_intent_is_known",
            ),
        )

    def __str__(self) -> str:
        return self.email

    @property
    def followed_house_slugs(self) -> list[str]:
        """The houses she follows, by brand slug, A to Z (build E35)."""
        return list(
            self.followed_houses.order_by("brand__name").values_list("brand__slug", flat=True)
        )

    def clean(self) -> None:
        """Runs whenever a user is checked before saving (forms, the admin, the manager)."""
        super().clean()
        self.email = normalise_email(self.email)


class EmailCode(BaseModel):
    """A 6-digit code emailed to verify her sign-in email (build E26).

    Only a keyed hash of the code is kept (``email_codes.digest``). A code works for
    15 minutes and 3 tries; sending a new one marks the older ones used, so "the old
    code stops working" (Figma). Rows stay, so the hourly limit can count them.
    """

    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name="email_codes")
    email = models.EmailField(max_length=254)
    code_hash = models.CharField(max_length=64)
    expires_at = models.DateTimeField()
    attempts = models.PositiveSmallIntegerField(default=0)
    used_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        db_table = "email_codes"
        indexes = (models.Index(fields=("user", "created_at"), name="email_codes_user_created"),)

    def __str__(self) -> str:
        return f"Email code for {self.email}"


class FollowedHouse(BaseModel):
    """A house (brand) she follows: "We tell you when these come in" (build E35).

    Only the choice is stored here; the alerts themselves wait for the owners' answer
    on what is sent and when (open question 10, 7 Dec).
    """

    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name="followed_houses")
    brand = models.ForeignKey("catalog.Brand", on_delete=models.CASCADE, related_name="+")

    class Meta:
        db_table = "followed_houses"
        constraints = (
            models.UniqueConstraint(fields=("user", "brand"), name="followed_houses_once_each"),
        )

    def __str__(self) -> str:
        return f"{self.user_id} follows {self.brand_id}"
