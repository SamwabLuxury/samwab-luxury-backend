from apps.platform.core.exceptions import (
    AppError,
    ConflictError,
    NotFoundError,
    PermissionDeniedError,
)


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


class ReviewDesignNeededError(AppError):
    code = "review_design_needed"
    message = (
        "Choose the bag's design before accepting: the seller typed a model that isn't in our "
        "list. Add it to the catalog first if it's missing."
    )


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


# ---------- live camera (build E54) ----------


class LiveCameraOnlyError(ConflictError):
    code = "live_camera_only"
    message = "Photos are taken live with the Samwab camera on your phone. Uploads aren't used."


class LivePhotosNeededError(AppError):
    code = "live_photos_needed"


class CameraLinkInvalidError(NotFoundError):
    code = "camera_link_invalid"
    message = "This camera link isn't valid. Scan the code on your computer again."


class CameraAlreadyPairedError(ConflictError):
    code = "camera_already_paired"
    message = (
        "This link has already been used. Open the camera again from your bag's photos page, "
        "or tap “Reconnect my phone” on your computer."
    )


class CameraSessionNotOpenError(ConflictError):
    code = "camera_session_not_open"
    message = "There's no camera session open for this bag. Start a new one."


class CameraSessionOverError(AppError):
    status_code = 410
    code = "camera_session_over"
    message = "This camera session has ended. Start a new one on your computer."


class CameraKeyInvalidError(PermissionDeniedError):
    code = "camera_key_invalid"
    message = (
        "This phone isn't the camera any more: the session was reconnected or ended. Open "
        "the camera again from your bag's photos page."
    )


class CodePhotoFirstError(ConflictError):
    code = "code_photo_first"


class PoseCheckDueError(ConflictError):
    code = "pose_check_due"
    message = "Take the random check first. It's on your screen now."


class PoseCheckNotAskedError(ConflictError):
    code = "pose_check_not_asked"
    message = "There's no random check to take right now."


class PoseCheckMissedError(ConflictError):
    code = "pose_check_missed"
    message = "That took too long, so we'll ask for a new check. Take it as soon as it appears."


# ---------- authenticate first (build E55) ----------


class AuthenticateFirstRequiredError(ConflictError):
    code = "authenticate_first_required"
    message = "This bag needs to be authenticated by LegitApp before we can list it."


class AuthenticateFirstUnavailableError(ConflictError):
    code = "authenticate_first_unavailable"
    message = (
        "Authenticate first isn’t available for this model yet. You can list it now; LegitApp "
        "authenticates it before it reaches the buyer."
    )


class AuthenticationRouteLockedError(ConflictError):
    code = "authentication_route_locked"
    message = "Your bag is already with LegitApp, so this can’t change now."


class AuthenticateNowUnavailableError(ConflictError):
    """Build E64: "Authenticate now" (S15) is only for her live bag, listed without it."""

    code = "authenticate_now_unavailable"
    message = "This bag can’t be sent for authentication now."


class FirstCheckNotPassedError(ConflictError):
    code = "authentication_first_pending"
    message = "Your bag can be listed once LegitApp has authenticated it. We’ll email you."


class FirstCheckStepError(AppError):
    """Staff only: a LegitApp step out of order (shown in the admin)."""

    code = "first_check_step"
