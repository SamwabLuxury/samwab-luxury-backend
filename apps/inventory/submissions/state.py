"""The moves a sell submission may make (ML handoff, "sell_submissions").

Build E38 uses the first part: draft and retakes, then ``checking`` once the
seller asks for the check. The check's outcomes (in review, accepted, declined,
more photos) come with the originality step (E41); listing with E43.
"""

from apps.inventory.submissions.enums import SubmissionStatus as S
from apps.platform.core.state_machine import StateMachine

SUBMISSION = StateMachine(
    "sell submission",
    {
        S.DRAFT: {S.RETAKE_NEEDED, S.CHECKING, S.WITHDRAWN},
        S.RETAKE_NEEDED: {S.DRAFT, S.CHECKING, S.WITHDRAWN},
        S.MORE_PHOTOS_NEEDED: {S.RETAKE_NEEDED, S.CHECKING, S.WITHDRAWN},
        S.CHECKING: {S.IN_REVIEW, S.ACCEPTED, S.DECLINED, S.MORE_PHOTOS_NEEDED, S.WITHDRAWN},
        S.IN_REVIEW: {S.ACCEPTED, S.DECLINED, S.MORE_PHOTOS_NEEDED, S.WITHDRAWN},
        # Build E55: an authenticate-first bag that fails LegitApp is declined, never listed.
        S.ACCEPTED: {S.LISTED, S.DECLINED, S.WITHDRAWN},
        S.DECLINED: set(),
        # Build E64: a live bag sent to LegitApp with "Authenticate now" (S15) that fails is
        # taken off sale and declined.
        S.LISTED: {S.DECLINED},
        S.WITHDRAWN: set(),
    },
)
