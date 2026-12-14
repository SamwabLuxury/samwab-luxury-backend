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


class OutcomeSource(models.TextChoices):
    """Who knows the truth an outcome reports (the guide, section 7)."""

    SELLER_CONFIRMED = "seller_confirmed", "Seller confirmed"
    STAFF = "staff", "Staff"
    LEGITAPP = "legitapp", "LegitApp"
    ENTRUPY = "entrupy", "Entrupy"
    BUYER_DISPUTE = "buyer_dispute", "Buyer dispute"


class Authenticity(models.TextChoices):
    AUTHENTIC = "authentic", "Authentic"
    NOT_AUTHENTIC = "not_authentic", "Not authentic"
    INCONCLUSIVE = "inconclusive", "Inconclusive"


class VersionStatus(models.TextChoices):
    SHADOW = "shadow", "Shadow"
    LIVE = "live", "Live"
    RETIRED = "retired", "Retired"
