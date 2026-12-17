from django.apps import AppConfig


class PricingConfig(AppConfig):
    """Recommended price ranges for bags sellers send us (ML handoff step 5; build E42)."""

    default_auto_field = "django.db.models.BigAutoField"
    name = "apps.shop.pricing"
    label = "pricing"
    verbose_name = "Pricing"

    def ready(self) -> None:
        from apps.shop.pricing.permissions import ROLE_PERMISSIONS
        from apps.users.accounts.permissions import connect_role_permissions

        connect_role_permissions(self, ROLE_PERMISSIONS)

        from apps.platform.core import jobs
        from apps.shop.pricing import price_job

        # Build E53: past-sales ranges for bags the price job left waiting.
        jobs.register("settle_late_prices", price_job.settle_late)
