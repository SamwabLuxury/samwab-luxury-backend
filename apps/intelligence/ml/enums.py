from django.db import models


class RunStep(models.TextChoices):
    """What a job asks the photo service to do (ML contract)."""

    QUALITY = "quality", "Photo quality"
    IDENTIFY = "identify", "Identify the bag"
    ORIGINALITY = "originality", "Originality"
    PRICE = "price", "Price"


class RunStatus(models.TextChoices):
    QUEUED = "queued", "Queued"  # saved; not yet accepted by the service
    RUNNING = "running", "Running"  # the service answered 202
    DONE = "done", "Done"
    FAILED = "failed", "Failed"


FINISHED = (RunStatus.DONE, RunStatus.FAILED)


class VersionStatus(models.TextChoices):
    SHADOW = "shadow", "Shadow"
    LIVE = "live", "Live"
    RETIRED = "retired", "Retired"
