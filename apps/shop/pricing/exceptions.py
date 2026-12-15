"""Pricing errors (build E52)."""

from apps.platform.core.exceptions import AppError


class CandidatesNotUnderstoodError(AppError):
    """The batch itself is unreadable. Only this and a bad signature refuse a batch:
    any refusal stops the ML team's run for the week."""

    status_code = 400
    code = "candidates_not_understood"
    message = 'Send {"candidates": [ … ]}: a list of up to 500 objects.'


class CandidateNotApprovableError(AppError):
    status_code = 409
    code = "candidate_not_approvable"
