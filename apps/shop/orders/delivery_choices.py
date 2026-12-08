"""Which delivery choices checkout offers now (build E37).

Checkout refuses any choice not in ``settings.DELIVERY_CHOICES_OFFERED`` (build E9,
422 ``delivery_choice_not_available``). Until E37 the web app had no way to know
which those were, so it hid "Collect in person" by hand. This lists them, in the
setting's order, with the words to show.

"Collect in person" is offered only when the vault's address is set (build E34).
The public answer names only the vault's city and state: the street address is
given to the buyer on her order once she has paid, never to everyone.
"""

from typing import TypedDict

from django.conf import settings

from apps.shop.orders.enums import DeliveryChoice

WORDS: dict[str, tuple[str, str]] = {
    DeliveryChoice.BUYER_COURIER: (
        "Send your own courier",
        "Once you've paid, book a courier to collect it from our Illinois vault. "
        "We check their name and ID before we hand it over.",
    ),
    DeliveryChoice.COLLECT_IN_PERSON: (
        "Collect in person",
        "Once you've paid, book a time and collect it at our vault. Bring photo ID.",
    ),
    DeliveryChoice.KEEP_IN_VAULT: (
        "Keep it in the vault",
        "We keep it safe in our vault until you want it.",
    ),
}


class Choice(TypedDict):
    code: str
    name: str
    detail: str
    needs_address: bool


class Where(TypedDict):
    city: str
    region: str


class Offered(TypedDict):
    choices: list[Choice]
    collect_in_person_at: Where | None


def offered() -> Offered:
    codes = [code for code in settings.DELIVERY_CHOICES_OFFERED if code in WORDS]
    choices: list[Choice] = [
        {
            "code": code,
            "name": WORDS[code][0],
            "detail": WORDS[code][1],
            "needs_address": code == DeliveryChoice.BUYER_COURIER,
        }
        for code in codes
    ]
    vault = settings.VAULT_ADDRESS
    where: Where | None = None
    if DeliveryChoice.COLLECT_IN_PERSON in codes:
        where = {"city": vault["city"], "region": vault["region"]}
    return {"choices": choices, "collect_in_person_at": where}
