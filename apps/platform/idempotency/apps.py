from django.apps import AppConfig


class IdempotencyConfig(AppConfig):
    """Idempotency keys: a request sent twice does its work once."""

    default_auto_field = "django.db.models.BigAutoField"
    name = "apps.platform.idempotency"
    label = "idempotency"

    def ready(self) -> None:
        from apps.platform.core import jobs
        from apps.platform.idempotency import services

        # Every 5 minutes (build E30): keys past their 24-hour lifetime go.
        jobs.register(
            "delete_old_request_keys", lambda until: {"deleted": services.delete_expired()}
        )
