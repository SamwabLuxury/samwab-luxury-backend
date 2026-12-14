from django.apps import AppConfig


class MlConfig(AppConfig):
    """The link to the photo service: the jobs we send it and what it answers (E38)."""

    default_auto_field = "django.db.models.BigAutoField"
    name = "apps.intelligence.ml"
    label = "ml"
    verbose_name = "Photo service"

    def ready(self) -> None:
        from apps.intelligence.ml import jobs as ml_jobs
        from apps.platform.core import jobs

        jobs.register("resend_stuck_ml_runs", ml_jobs.resend_stuck_runs)
        jobs.register("send_ml_outcomes", ml_jobs.send_outcomes)
