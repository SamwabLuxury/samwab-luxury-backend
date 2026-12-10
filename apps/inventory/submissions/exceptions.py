from apps.platform.core.exceptions import AppError, ConflictError


class EmailNotVerifiedError(AppError):
    code = "email_not_verified"
    message = (
        "Verify your email before you sell. Enter the 6-digit code we sent you, or send a "
        "new code from your account."
    )


class CategoryNotOfferedError(AppError):
    code = "category_not_offered"
    message = "We don't take this category yet. Bags only for now."


class DesignNotInCategoryError(AppError):
    code = "design_not_in_category"
    message = "This design isn't in the category you chose, or isn't made by that house."


class SubmissionLockedError(ConflictError):
    code = "submission_locked"
    message = "Your bag is being checked, so its photos and details can't change now."


class UnknownSlotError(AppError):
    code = "unknown_slot"
    message = "This photo slot isn't on your bag's photo list."


class PhotoTooSmallError(AppError):
    code = "photo_too_small"


class RequiredShotsMissingError(AppError):
    code = "required_shots_missing"


class PhotosStillCheckingError(ConflictError):
    code = "photos_still_checking"
    message = "We're still checking some of your photos. Try again in a moment."


class ReviewNotOpenError(ConflictError):
    code = "review_not_open"
    message = "This bag isn't waiting for a decision: it has been decided, or it isn't checked yet."


class ReviewSlotsError(AppError):
    code = "review_slots_needed"
    message = "Choose the photos the seller should take again."


class PriceNotReadyError(ConflictError):
    code = "price_not_ready"
    message = "Your bag needs to pass our check before you set a price."


class PriceNotValidError(AppError):
    code = "price_not_valid"
    message = "Enter a price in whole cents from $1 to $1,000,000."


class NotReadyToListError(ConflictError):
    code = "not_ready_to_list"
    message = "Your bag can be listed once it has passed our check."


class FloorAboveAskError(AppError):
    code = "floor_above_ask"
    message = "The lowest price you'd accept can't be above your asking price."


class AgreementPointsMissingError(AppError):
    code = "agreement_points_missing"
    message = "Please tick each point of the agreement to list your bag."
