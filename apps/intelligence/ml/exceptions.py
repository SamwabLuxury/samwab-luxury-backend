from apps.platform.core.exceptions import AppError, NotFoundError


class MlSignatureInvalidError(AppError):
    """401 stops the service's retries: a bad signature will not get better."""

    status_code = 401
    code = "ml_signature_invalid"
    message = "The signature on this result is missing or wrong."


class MlResultNotUnderstoodError(AppError):
    status_code = 400
    code = "ml_result_not_understood"
    message = "This result has no run_id, or its status is not done or failed."


class MlRunUnknownError(NotFoundError):
    code = "ml_run_unknown"
    message = "No job with this run_id."
