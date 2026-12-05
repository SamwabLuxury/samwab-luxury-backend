from django.apps import AppConfig


class OrdersConfig(AppConfig):
    """Orders: a buyer buying one piece from one listing."""

    default_auto_field = "django.db.models.BigAutoField"
    name = "apps.shop.orders"
    label = "orders"

    def ready(self) -> None:
        from apps.money.payments import services as payments
        from apps.shop.orders import services

        payments.listen(services.on_payment_update)

        from apps.shop.orders import refunds

        payments.listen_to_refunds(refunds.on_refund_update)

        from apps.platform.core import jobs
        from apps.shop.orders import jobs as order_jobs

        jobs.register("check_waiting_payments", order_jobs.check_waiting_payments)
        jobs.register("free_expired_holds", order_jobs.free_expired_holds)
        jobs.register("send_waiting_confirmations", order_jobs.send_waiting_confirmations)
        jobs.register("send_waiting_shipped_emails", order_jobs.send_waiting_shipped_emails)
        jobs.register("send_waiting_refund_emails", order_jobs.send_waiting_refund_emails)
        jobs.register("complete_after_return_window", order_jobs.complete_after_return_window)
        jobs.register("send_waiting_return_emails", order_jobs.send_waiting_return_emails)

        from apps.shop.orders.permissions import ROLE_PERMISSIONS
        from apps.users.accounts.permissions import connect_role_permissions

        connect_role_permissions(self, ROLE_PERMISSIONS)
