import re
from zoneinfo import available_timezones

from drf_spectacular.utils import extend_schema_field
from rest_framework import serializers

from apps.inventory.catalog.models import Brand
from apps.users.accounts import selectors
from apps.users.accounts.enums import NextStep
from apps.users.accounts.models import User
from apps.users.accounts.roles import ALL_ROLES
from apps.users.addresses.models import Address

LOCALE_PATTERN = re.compile(r"^[a-z]{2}(-[A-Z]{2})?$")


class MeSerializer(serializers.ModelSerializer[User]):
    """The logged-in user, as ``GET`` and ``PATCH /api/v1/me/`` show her.

    She can change her names, country, locale, timezone, WhatsApp number, name on
    receipts, billing address and the houses she follows here (E35). Her email
    changes with a code sent to the new address (``/api/v1/me/email/change/``).
    """

    roles = serializers.SerializerMethodField(
        help_text="Every account can buy, so there is no buyer role."
    )
    next_steps = serializers.SerializerMethodField(
        help_text="What she still has to do for her onboarding; empty when nothing is waiting."
    )
    mfa_enabled = serializers.SerializerMethodField(help_text="Whether two-step login is on.")
    billing_address = serializers.PrimaryKeyRelatedField(
        queryset=Address.objects.all(),
        allow_null=True,
        error_messages={"does_not_exist": "Choose one of your saved addresses."},
        required=False,
        help_text="One of her saved addresses (its id), printed on receipts; null for none.",
    )
    followed_houses = serializers.ListField(
        child=serializers.SlugField(),
        source="followed_house_slugs",
        required=False,
        max_length=50,
        help_text="The houses she follows, by brand slug (from /api/v1/brands/). "
        "Sending the list replaces it.",
    )
    date_joined = serializers.DateTimeField(
        source="created_at",
        read_only=True,
        help_text='When she joined, for "Member since" on her profile (build E37).',
    )
    email_verified = serializers.SerializerMethodField(
        help_text='Whether her email is verified (build E26). False: show "Your email isn\u2019t '
        'verified yet" and the code card; checkout waits for it.'
    )

    class Meta:
        model = User
        fields = (
            "id",
            "email",
            "first_name",
            "last_name",
            "country",
            "locale",
            "timezone",
            "roles",
            "signup_intent",
            "next_steps",
            "verification_tier",
            "mfa_enabled",
            "email_verified",
            "whatsapp_number",
            "receipt_name",
            "billing_address",
            "followed_houses",
            "date_joined",
        )
        read_only_fields = ("id", "email", "signup_intent", "verification_tier")

    def validate_billing_address(self, address: Address | None) -> Address | None:
        if address is not None and address.user_id != getattr(self.instance, "pk", None):
            # Same words as an unknown id: never say whether someone else's address exists.
            raise serializers.ValidationError(
                "Choose one of your saved addresses.", code="does_not_exist"
            )
        return address

    def validate_followed_houses(self, slugs: list[str]) -> list[str]:
        unique = list(dict.fromkeys(slugs))
        known = set(Brand.objects.filter(slug__in=unique).values_list("slug", flat=True))
        unknown = [slug for slug in unique if slug not in known]
        if unknown:
            raise serializers.ValidationError(f"Unknown houses: {', '.join(unknown)}.")
        return unique

    @extend_schema_field(serializers.ListField(child=serializers.ChoiceField(ALL_ROLES)))
    def get_roles(self, user: User) -> list[str]:
        return selectors.get_roles(user)

    @extend_schema_field(serializers.ListField(child=serializers.ChoiceField(NextStep.choices)))
    def get_next_steps(self, user: User) -> list[str]:
        return selectors.get_next_steps(user)

    def get_mfa_enabled(self, user: User) -> bool:
        return selectors.has_two_step_login(user)

    def validate_locale(self, value: str) -> str:
        if not LOCALE_PATTERN.match(value):
            raise serializers.ValidationError("Use a language code such as en or en-GB.")
        return value

    def validate_timezone(self, value: str) -> str:
        if value not in available_timezones():
            raise serializers.ValidationError("Use a time zone name such as America/Chicago.")
        return value

    def get_email_verified(self, user: User) -> bool:
        return selectors.has_verified_email(user)


class EmailCodeSerializer(serializers.Serializer[dict[str, str]]):
    """The 6 digits she typed from the email (build E26)."""

    code = serializers.RegexField(r"^\d{6}$", help_text="The 6-digit code from the email.")


class CodeSentSerializer(serializers.Serializer[dict[str, object]]):
    sent_to = serializers.EmailField()
    resend_after_seconds = serializers.IntegerField(
        help_text="How long before another code can be sent (the screen's countdown)."
    )


class EmailChangeSerializer(serializers.Serializer[dict[str, str]]):
    """The new sign-in email she wants (build E35)."""

    email = serializers.EmailField(max_length=254, help_text="The new address. The code goes here.")


class ActivitySerializer(serializers.Serializer[dict[str, object]]):
    """One line of "Recent activity" (build E35)."""

    kind = serializers.ChoiceField(
        choices=[
            "signed_in",
            "password_set",
            "password_changed",
            "password_reset",
            "two_step_on",
            "two_step_off",
            "recovery_codes_made",
            "email_changed",
        ]
    )
    at = serializers.DateTimeField()
    device = serializers.CharField(help_text="The browser's user agent; empty when unknown.")
