from django.apps import AppConfig


class OffersConfig(AppConfig):
    """Offers and the buyer-seller conversation on a seller's listing (build E44,
    the ML engineer's Part B, chosen by the lead on 10 Dec: D128)."""

    default_auto_field = "django.db.models.BigAutoField"
    name = "apps.shop.offers"
    label = "offers"
    verbose_name = "Offers"

    def ready(self) -> None:
        from apps.platform.core import jobs
        from apps.shop.offers import services
        from apps.shop.offers.permissions import ROLE_PERMISSIONS
        from apps.users.accounts.permissions import connect_role_permissions

        connect_role_permissions(self, ROLE_PERMISSIONS)
        jobs.register("expire_offers", services.expire_offers)
        jobs.register("lapse_unpaid_reservations", services.lapse_unpaid_reservations)
