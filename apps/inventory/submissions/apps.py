from django.apps import AppConfig


class SubmissionsConfig(AppConfig):
    """Bags sellers send us to sell: their photos and details, before listing (E38)."""

    default_auto_field = "django.db.models.BigAutoField"
    name = "apps.inventory.submissions"
    label = "submissions"
    verbose_name = "Sell submissions"

    def ready(self) -> None:
        from apps.inventory.submissions.permissions import ROLE_PERMISSIONS
        from apps.users.accounts.permissions import connect_role_permissions

        connect_role_permissions(self, ROLE_PERMISSIONS)

        from apps.inventory.submissions.emails import send_waiting_sell_emails
        from apps.platform.core import jobs

        jobs.register("send_waiting_sell_emails", send_waiting_sell_emails)
