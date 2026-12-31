from django.db import models


class OrderStatus(models.TextChoices):
    """The contract's order statuses (S0 board). This build uses the first four moves."""

    PENDING_PAYMENT = "pending_payment", "Waiting for payment"
    RESERVED = "reserved", "Reserved"
    PAID = "paid", "Paid"
    AWAITING_INTAKE = "awaiting_intake", "Awaiting intake"
    AUTHENTICATING = "authenticating", "Authenticating"
    VERIFIED = "verified", "Verified"
    BUYER_DECIDING = "buyer_deciding", "Buyer deciding"
    STORED = "stored", "Stored"
    SHIPPED = "shipped", "Shipped"
    DELIVERED = "delivered", "Delivered"
    BUYER_CONFIRMING = "buyer_confirming", "Buyer confirming"
    RETURN_REQUESTED = "return_requested", "Return requested"
    COMPLETED = "completed", "Completed"
    CANCELLED = "cancelled", "Cancelled"
    REFUNDED = "refunded", "Refunded"
    RETURNED = "returned", "Returned"


class OrderKind(models.TextChoices):
    HOUSE_SALE = "house_sale", "House sale"
    CONSIGNMENT_SALE = "consignment_sale", "Consignment sale"
    VAULT_TRADE = "vault_trade", "Vault trade"


class Channel(models.TextChoices):
    BUY_NOW = "buy_now", "Buy now"
    BID = "bid", "Bid"
    EBAY = "ebay", "eBay"


class DeliveryChoice(models.TextChoices):
    BUYER_COURIER = "buyer_courier", "The buyer's courier collects it"
    KEEP_IN_VAULT = "keep_in_vault", "Keep it in the vault"
    # Build E34 (the owners, 5 Dec): she comes to the Illinois vault herself.
    COLLECT_IN_PERSON = "collect_in_person", "She collects it at the vault in person"
    # Build E75 (ML handoff step 7): a seller's bag goes from her home to the buyer's address.
    SELLER_SHIPS = "seller_ships", "The seller sends it to the buyer"


class CancelReason(models.TextChoices):
    BUYER_CANCELLED = "buyer_cancelled", "The buyer cancelled"
    HOLD_EXPIRED = "hold_expired", "Not paid in time"
    LISTING_UNAVAILABLE = "listing_unavailable", "The listing closed before payment arrived"


class BuyerSource(models.TextChoices):
    """Checkout's "One question": how did you hear about us? (Figma, 1 Dec)."""

    INSTAGRAM = "instagram", "Instagram"
    TIKTOK = "tiktok", "TikTok"
    EBAY = "ebay", "eBay"
    WHATNOT = "whatnot", "Whatnot"
    WHATSAPP = "whatsapp", "WhatsApp"
    FRIEND = "friend", "A friend"
    SEARCH = "search", "Search"
    OTHER = "other", "Other"


class ShipmentDirection(models.TextChoices):
    """The data model's directions. Build E31 uses the first: to the buyer's courier."""

    VAULT_TO_BUYER = "vault_to_buyer", "From the vault to the buyer"
    OWNER_TO_VAULT = "owner_to_vault", "From the owner to the vault"
    BUYER_TO_VAULT = "buyer_to_vault", "From the buyer back to the vault"
    VAULT_TO_OWNER = "vault_to_owner", "From the vault back to the owner"
    VAULT_TO_VAULT = "vault_to_vault", "Between vaults"
    # Build E75: the seller sends her sold bag straight to the buyer.
    OWNER_TO_BUYER = "owner_to_buyer", "From the seller to the buyer"


class ShipmentStatus(models.TextChoices):
    """The data model's shipment statuses. Build E31 uses the first two."""

    AWAITING_COLLECTION = "awaiting_collection", "Waiting for the courier"
    IN_TRANSIT = "in_transit", "With the courier"
    CREATED = "created", "Created"
    LABEL_BOUGHT = "label_bought", "Label bought"
    DELIVERED = "delivered", "Delivered"
    EXCEPTION = "exception", "Problem in transit"
    RETURNED = "returned", "Returned"


class RefundScope(models.TextChoices):
    """What finance staff refund (build E33)."""

    WHOLE = "whole", "The whole order (what is left of it)"
    PIECES = "pieces", "Chosen pieces, with their share of the sales tax"
    AMOUNT = "amount", "An amount, such as a goodwill gesture"


class RefundReason(models.TextChoices):
    """Why the money went back (build E33). Shown to the buyer as written here."""

    CHANGED_MIND = "changed_mind", "Changed her mind"
    NOT_AS_DESCRIBED = "not_as_described", "Not as described"
    DAMAGED = "damaged", "Damaged"
    CANNOT_SUPPLY = "cannot_supply", "We could not supply it"
    GOODWILL = "goodwill", "A goodwill gesture"
    # Build E53 (the ML team): the bag failed LegitApp / Entrupy authentication.
    FAILED_AUTHENTICATION = "failed_authentication", "It failed authentication"
    # Build E75: the seller didn't send the bag within 3 working days of the sale.
    SELLER_DID_NOT_SHIP = "seller_did_not_ship", "The seller didn't send it in time"
    OTHER = "other", "Other"


class ReturnReason(models.TextChoices):
    """Why she sends it back (build E34, Figma "10 · Returns")."""

    CHANGED_MIND = "changed_mind", "I\u2019ve changed my mind"
    NOT_AS_DESCRIBED = "not_as_described", "It isn\u2019t as described"


class ReturnStatus(models.TextChoices):
    """Where a return is (build E34). A change of mind starts at once; a claim that it
    isn't as described waits for a person to decide."""

    STARTED = "started", "Return started: she sends it back"
    CLAIM_SENT = "claim_sent", "Claim sent: a person is reading it"
    DECLINED = "declined", "Claim declined: the piece stays hers"
    CHECKED = "checked", "Back and checked at the vault: refund it"
