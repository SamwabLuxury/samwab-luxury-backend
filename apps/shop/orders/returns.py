"""Returns within the 12-hour window (build E34, Figma "10 · Returns").

- **Change of mind** (``changed_mind``): she confirms it hasn't been worn or used, its
  Samwab tag is still on, and everything it came with is going back. The return
  starts at once; she sends it back to the vault with her own courier, quoting the
  return reference (the "Your return has started" email gives both).
- **Not as described** (``not_as_described``): she says what is different. A person
  reads it (``claim_sent``) and accepts (she sends it back) or declines (the sale
  stands, the order is ``completed``).

When the pieces are back, staff open them on camera, check them against their
passport and photographs, and record it (``checked``): the pieces are back in the
vault and the order is ``returned``. Finance then refund it with "Refund…" (E33),
choosing whether each piece goes back on sale. Who pays return shipping is not yet
settled by the owners: the emails say it is to be confirmed.
"""

from functools import partial
from typing import Any

from django.db import transaction
from django.utils import timezone

from apps.inventory.pieces import services as pieces
from apps.inventory.pieces.enums import CustodyStatus
from apps.platform.audit import services as audit
from apps.shop.orders import emails
from apps.shop.orders.enums import OrderStatus, ReturnReason, ReturnStatus
from apps.shop.orders.exceptions import (
    NotDeliveredYetError,
    ReturnAlreadyAskedError,
    ReturnChecksError,
    ReturnNoteRequiredError,
    ReturnNotWaitingError,
    ReturnWindowClosedError,
)
from apps.shop.orders.models import Order, OrderReturn
from apps.shop.orders.services import _locked, _move
from apps.users.accounts.models import User

CHECKS = ("not_worn", "tag_attached", "all_included")
NOTE_LIMIT = 2000


@transaction.atomic
def ask(
    order: Order,
    *,
    by: User,
    reason: str,
    note: str = "",
    answers: dict[str, Any] | None = None,
) -> OrderReturn:
    """She asks to return the order (``POST /api/v1/orders/{id}/returns/``)."""
    order = _locked(order)
    if hasattr(order, "sent_back"):
        raise ReturnAlreadyAskedError()
    if order.status in (OrderStatus.PAID, OrderStatus.SHIPPED):
        raise NotDeliveredYetError()
    if order.status != OrderStatus.DELIVERED:
        raise ReturnWindowClosedError()
    if not order.return_window_ends_at or timezone.now() >= order.return_window_ends_at:
        raise ReturnWindowClosedError()
    note = note.strip()[:NOTE_LIMIT]
    given = {name: bool((answers or {}).get(name)) for name in CHECKS}
    if reason == ReturnReason.CHANGED_MIND:
        if not all(given.values()):
            raise ReturnChecksError()
        status = ReturnStatus.STARTED
    else:
        if not note:
            raise ReturnNoteRequiredError()
        status = ReturnStatus.CLAIM_SENT
    made = OrderReturn.objects.create(
        order=order,
        reason=reason,
        status=status,
        note=note,
        answers=given,
        reference=f"R-{order.order_number}",
        requested_by=by,
    )
    _move(order, OrderStatus.RETURN_REQUESTED, verb="return_requested", by=by)
    audit.record("asked", made, by=by, changes={"reason": reason, "status": status})
    transaction.on_commit(partial(emails.send_return_notice, made.pk))
    return made


@transaction.atomic
def decide(made: OrderReturn, *, by: User, accept: bool, message: str = "") -> OrderReturn:
    """A person decides a not-as-described claim. Accepted: she sends it back.
    Declined: the sale stands and the order is completed. She is emailed either way."""
    made = OrderReturn.objects.select_for_update().get(pk=made.pk)
    if made.status != ReturnStatus.CLAIM_SENT:
        raise ReturnNotWaitingError()
    message = message.strip()
    if not accept and not message:
        raise ReturnNoteRequiredError("Tell her why, in a sentence or two.")
    made.claim_accepted = accept
    made.decided_by = by
    made.decided_at = timezone.now()
    made.message = message
    made.status = ReturnStatus.STARTED if accept else ReturnStatus.DECLINED
    made.notice_sent_at = None  # a new email: the decision
    made.save()
    if not accept:
        order = _locked(made.order)
        order.completed_at = timezone.now()
        order.save(update_fields=["completed_at", "updated_at"])
        _move(order, OrderStatus.COMPLETED, verb="completed", by=by)
    audit.record("decided", made, by=by, changes={"accepted": accept})
    transaction.on_commit(partial(emails.send_return_notice, made.pk))
    return made


@transaction.atomic
def checked(made: OrderReturn, *, by: User, note: str = "") -> OrderReturn:
    """Staff opened the returned pieces on camera and checked them against their
    passports: back in the vault, the order ``returned``, ready to refund."""
    made = OrderReturn.objects.select_for_update().get(pk=made.pk)
    if made.status != ReturnStatus.STARTED:
        raise ReturnNotWaitingError()
    order = _locked(made.order)
    for item in order.items.select_related("piece"):
        piece = item.piece
        if piece.custody_status == CustodyStatus.WITH_BUYER:
            piece = pieces.move_custody(piece, to=CustodyStatus.AT_INTAKE, by=by)
        if piece.custody_status == CustodyStatus.AT_INTAKE:
            pieces.move_custody(piece, to=CustodyStatus.IN_VAULT, by=by)
    made.status = ReturnStatus.CHECKED
    made.checked_by = by
    made.checked_at = timezone.now()
    made.check_note = note.strip()
    made.save()
    _move(order, OrderStatus.RETURNED, verb="returned", by=by)
    audit.record("checked", made, by=by, changes={"note": made.check_note})
    return made
