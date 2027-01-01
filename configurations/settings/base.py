"""Settings shared by every environment.

Do not point Django at this file. Use local, test, staging or production,
which all start from here and change only what differs.
"""

import tempfile
from pathlib import Path
from typing import Any

import environ

# Repo root: configurations/settings/base.py -> three levels up.
BASE_DIR = Path(__file__).resolve().parent.parent.parent

# Values come from environment variables. Locally they are read from .env.
env = environ.Env()
environ.Env.read_env(BASE_DIR / ".env")

SECRET_KEY = env("DJANGO_SECRET_KEY")

# Keys for encrypted columns such as addresses (apps/platform/core/encryption.py), comma-separated.
# The first key encrypts; every key decrypts. Separate from SECRET_KEY on purpose.
FIELD_ENCRYPTION_KEYS = env.list("DJANGO_FIELD_ENCRYPTION_KEYS", default=[])

# Payments (apps/money/payments). "stripe", or "fake" in tests. Keys from the Stripe
# dashboard: the secret key (sk_test_ in the sandbox) and the webhook signing
# secret (whsec_). Never in Git.
PAYMENT_PROVIDER = env("DJANGO_PAYMENT_PROVIDER", default="stripe")
STRIPE_SECRET_KEY = env("STRIPE_SECRET_KEY", default="")
STRIPE_WEBHOOK_SECRET = env("STRIPE_WEBHOOK_SECRET", default="")
DEBUG = False
ALLOWED_HOSTS: list[str] = []

DJANGO_APPS = [
    "unfold",  # the admin's look; must come before django.contrib.admin
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
]
THIRD_PARTY_APPS = [
    "rest_framework",
    "drf_spectacular",
    "allauth",
    "apps.users.accounts.allauth_config.EmailAddressesConfig",  # allauth.account, renamed
    "allauth.headless",
    "allauth.mfa",  # two-step login: authenticator app codes and recovery codes (build 06)
    "allauth.usersessions",  # "Where you're signed in" and signing out other devices (E35)
]
LOCAL_APPS = [
    "apps.platform.core",
    "apps.users.accounts",
    "apps.platform.audit",
    "apps.platform.idempotency",
    "apps.inventory.catalog",
    "apps.inventory.pieces",
    "apps.inventory.passports",
    "apps.shop.listings",
    "apps.users.addresses",
    "apps.users.mailing_list",
    "apps.users.legal",
    "apps.money.payments",
    "apps.shop.orders",
    "apps.inventory.submissions",
    "apps.intelligence.ml",
    "apps.shop.pricing",
    "apps.shop.offers",
]
INSTALLED_APPS = DJANGO_APPS + THIRD_PARTY_APPS + LOCAL_APPS

# Who the caller is behind the proxies (build E33, apps/platform/core/client_ip.py).
# Hops of X-Forwarded-For written by our own proxies (1 on Render); 0 trusts none.
TRUSTED_PROXY_COUNT = env.int("DJANGO_TRUSTED_PROXY_COUNT", default=0)
# Shared with the shop's Cloudflare Worker, which then sends the visitor's address.
PROXY_SECRET = env("DJANGO_PROXY_SECRET", default="")

MIDDLEWARE = [
    # First in the list, so the request ID exists before anything else runs.
    "apps.platform.core.request_id.RequestIdMiddleware",
    # The caller's IP address (behind Cloudflare and Render: build E33), before
    # anything reads REMOTE_ADDR.
    "apps.platform.core.client_ip.ClientIpMiddleware",
    "django.middleware.security.SecurityMiddleware",
    # Serves the admin's CSS and JavaScript on the live site (WhiteNoise docs: right here).
    "whitenoise.middleware.WhiteNoiseMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
    "allauth.account.middleware.AccountMiddleware",
    # Every staff member passes the second step before any admin page (build 06).
    "apps.users.accounts.middleware.AdminTwoStepMiddleware",
    # Words for allauth's wordless "code expired" and "too fast" answers (build E26).
    "apps.users.accounts.middleware.AuthWordsMiddleware",
]

ROOT_URLCONF = "configurations.urls"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        # Our own templates. Today: the wording of allauth's emails.
        "DIRS": [BASE_DIR / "templates"],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
            ],
        },
    },
]

WSGI_APPLICATION = "configurations.wsgi.application"

# Local database for now. Build 01 decides the real database setup.
DATABASES = {
    "default": {
        "ENGINE": "django.db.backends.sqlite3",
        "NAME": BASE_DIR / "db.sqlite3",
    }
}

# Our own user model: people log in with their email. See apps/users/accounts/models.py.
AUTH_USER_MODEL = "accounts.User"

AUTHENTICATION_BACKENDS = [
    # The admin site logs in with Django's own backend.
    "django.contrib.auth.backends.ModelBackend",
    # Sign-up and login for the web app go through django-allauth.
    "allauth.account.auth_backends.AuthenticationBackend",
]

# Argon2 is the password hash the data model specifies. The others stay listed
# so that any password saved with them can still be checked, then upgraded.
PASSWORD_HASHERS = [
    # Build E66: Argon2id at OWASP's minimum (19 MiB a sign-in, not Django's 100 MiB).
    # It also reads every hash made before E66 (same "argon2" name; the settings are in the
    # hash) and re-hashes it at the next sign-in. Django's own Argon2 hasher must not be listed
    # too: with the same name, Django would read with it and re-hash at every sign-in.
    "apps.users.accounts.hashers.SamwabArgon2PasswordHasher",
    "django.contrib.auth.hashers.PBKDF2PasswordHasher",
    "django.contrib.auth.hashers.PBKDF2SHA1PasswordHasher",
    "django.contrib.auth.hashers.ScryptPasswordHasher",
]

# A CSRF failure on an API path answers in the API's error format.
CSRF_FAILURE_VIEW = "apps.platform.core.api.errors.csrf_failure"

# ---------- Sign-up and login (django-allauth, headless) ----------
# The web app calls allauth's JSON API under /_allauth/browser/v1/. allauth
# serves no pages of its own. Its responses and errors use allauth's format.
HEADLESS_ONLY = True
HEADLESS_CLIENTS = ("browser",)
HEADLESS_SERVE_SPECIFICATION = True  # allauth's own API description at /_allauth/openapi.html

ACCOUNT_ADAPTER = "apps.users.accounts.adapter.AccountAdapter"
ACCOUNT_SIGNUP_FORM_CLASS = "apps.users.accounts.forms.SignupForm"
ACCOUNT_USER_MODEL_USERNAME_FIELD = None
ACCOUNT_LOGIN_METHODS = {"email"}
ACCOUNT_SIGNUP_FIELDS = ["email*"]

# Sign-up as on the Figma screens (build E26, read 1 Dec): 1 the email only, and she is
# signed in; 2 a 6-digit code by email, which she can enter now or "Verify later"
# (checkout waits for it: orders.services); 3 she creates a password while signed in
# (allauth's password change, which asks no current password the first time).
# allauth sends codes only with mandatory verification (its start-up check), so
# verification is "optional" here and the email codes are ours: apps/users/accounts/
# email_codes.py, sent through the adapter, checked at POST /api/v1/me/email/verify/.
# Password reset stays allauth's 6-digit code, valid 10 minutes; she is signed in
# after it and Django signs out her other devices (the password changed).
# ALLAUTH_USER_CODE_FORMAT is the documented setting for every code allauth sends.
# PREVENT_ENUMERATION stays on: the reset never says whether an account exists. With
# optional verification allauth still answers "email_taken" at sign-up (its docs:
# "email uniqueness takes precedence"), which is what the screen shows, and our adapter
# says "no account" at sign-in (the lead's choice, 1 Dec).
ALLAUTH_USER_CODE_FORMAT = {"numeric": True, "length": 6, "dashed": False}
ACCOUNT_EMAIL_VERIFICATION = "optional"
ACCOUNT_PREVENT_ENUMERATION = True
ACCOUNT_PASSWORD_RESET_BY_CODE_ENABLED = True
ACCOUNT_PASSWORD_RESET_BY_CODE_TIMEOUT = 600
ACCOUNT_LOGIN_ON_PASSWORD_RESET = True

# Account emails write their own full subjects ("Your Samwab sign-up code"), build E32a.
# An empty prefix (not None, which would add the server's address) adds nothing.
ACCOUNT_EMAIL_SUBJECT_PREFIX = ""

# ---------- Two-step login (allauth.mfa, build 06) ----------
# An authenticator app's 6-digit code (TOTP) or one of 10 one-time recovery codes,
# after the password. Passkeys stay off until the team asks for them.
# Staff must use it: apps/users/accounts/middleware.py guards every admin page.
MFA_ADAPTER = "apps.users.accounts.mfa_adapter.MFAAdapter"  # stores app keys encrypted
MFA_SUPPORTED_TYPES = ["totp", "recovery_codes"]
MFA_TOTP_ISSUER = "Samwab"  # the name shown in the authenticator app
# How late an authenticator code may be typed (the lead, 14 Dec: "too short"). Apps such as
# Google Authenticator show a new code every 30 seconds and can't be told otherwise, so instead
# we accept a few 30-second steps either side of the current one. 2 = a code still works up to
# a minute after it leaves the screen (and a minute early, for a phone whose clock runs fast).
# Each code still works only once. Change it on Render with DJANGO_MFA_TOTP_TOLERANCE
# (0 = only the code on screen now; 4 = two minutes); keep it small, since a bigger window gives
# a guessed or stolen code longer to work.
MFA_TOTP_TOLERANCE = env.int("DJANGO_MFA_TOTP_TOLERANCE", default=2)

# ---------- Signed-in devices (allauth.usersessions, build E35) ----------
# GET /_allauth/browser/v1/auth/sessions lists them; DELETE signs chosen ones out
# (Figma 07 "Where you're signed in", "Sign out of other devices").
# Each device is recorded when it signs in (when, where, which browser). Tracking
# "last seen" on every request is off: it costs a database write per page.
USERSESSIONS_TRACK_ACTIVITY = False
# Build E56: "New sign-in to your Samwab account" for a device her account hasn't used.
SIGN_IN_ALERTS = env.bool("DJANGO_SIGN_IN_ALERTS", default=True)

# Links inside allauth's emails point at these web-app pages.
FRONTEND_URL = env("DJANGO_FRONTEND_URL", default="http://localhost:3000")
HEADLESS_FRONTEND_URLS = {
    "account_confirm_email": f"{FRONTEND_URL}/account/verify-email/{{key}}",
    "account_reset_password": f"{FRONTEND_URL}/account/password/reset",
    "account_reset_password_from_key": f"{FRONTEND_URL}/account/password/reset/key/{{key}}",
    "account_signup": f"{FRONTEND_URL}/account/signup",
}
# The web app's pages for the mailing list's emailed links (build E12). The page
# sends the token to POST /api/v1/mailing-list/confirm/ or .../unsubscribe/.
MAILING_LIST_CONFIRM_URL = f"{FRONTEND_URL}/mailing-list/confirm/{{token}}"
MAILING_LIST_UNSUBSCRIBE_URL = f"{FRONTEND_URL}/mailing-list/unsubscribe/{{token}}"
# One-click unsubscribe (RFC 8058) for list emails, build E32b: mail apps POST to it, so
# it is the API's own address through the site's forwarding (not a web page).
MAILING_LIST_ONE_CLICK_URL = f"{FRONTEND_URL}/api/v1/mailing-list/one-click/{{token}}/"
# Footer links in every email (build E32b): shown only once the page exists.
# The buyer's My Vault page: the "refund sent" email's button (build E33).
MY_VAULT_URL = env("DJANGO_MY_VAULT_URL", default=f"{FRONTEND_URL}/my-vault")
RETURNS_PAGE_URL = env("DJANGO_RETURNS_PAGE_URL", default="")
CONCIERGE_WHATSAPP_URL = env("DJANGO_CONCIERGE_WHATSAPP_URL", default="")
# The order confirmation email (E21): its "Track your order" link (the web app's order
# page; {order_id} and {order_number} are filled in) and the company's legal name
# (the lead, 26 Nov: "SAMWAB Luxury, LLC", Illinois).
ORDER_PAGE_URL = env("DJANGO_ORDER_PAGE_URL", default=f"{FRONTEND_URL}/account/orders/{{order_id}}")
COMPANY_LEGAL_NAME = env("DJANGO_COMPANY_LEGAL_NAME", default="SAMWAB Luxury, LLC")
# The company's address in every email's footer, so receipts carry it (D119; the lead, 11 Dec:
# the LLC's principal place of business on the Illinois filing, not the registered agent's).
COMPANY_ADDRESS = env("DJANGO_COMPANY_ADDRESS", default="1086 Sapphire Ln, Pingree Grove, IL 60140")
# Sales tax (build E22; D46, D67, D69): Stripe Tax works it out from the delivery
# address and adds it on top of the price. Off until Stripe Tax is set up in the
# Stripe dashboard (head office address, Illinois registration); then set
# DJANGO_SALES_TAX_ENABLED=true. The tax code tells Stripe what is sold:
# txcd_99999999 is "General - Tangible Goods".
SALES_TAX_ENABLED = env.bool("DJANGO_SALES_TAX_ENABLED", default=False)
SALES_TAX_CODE = env("DJANGO_SALES_TAX_CODE", default="txcd_99999999")
# Where buyers' replies to order emails go. Empty: emails come from no-reply only and
# ask buyers to write in from their account instead.
SUPPORT_EMAIL = env("DJANGO_SUPPORT_EMAIL", default="")
MAILING_LIST_CONFIRM_DAYS = 7
DROP_PAGE_URL = f"{FRONTEND_URL}/drops/{{number}}"
# Sell-flow emails (build E45): her sell page, a live piece and the review queue.
SELL_PAGE_URL = env("DJANGO_SELL_PAGE_URL", default=f"{FRONTEND_URL}/sell")
PIECE_PAGE_URL = env("DJANGO_PIECE_PAGE_URL", default=f"{FRONTEND_URL}/piece/{{listing_id}}")
ADMIN_SITE_URL = env("DJANGO_ADMIN_SITE_URL", default="https://api.samwabluxury.com/admin")
# Offer emails (build E44): the conversation page on the site.
CONVERSATION_PAGE_URL = env(
    "DJANGO_CONVERSATION_PAGE_URL", default=f"{FRONTEND_URL}/messages/{{conversation_id}}"
)

# ---------- Email ----------
# Django 6.1 sends email through MAILERS. Servers use SMTP with these variables;
# a developer's machine prints emails in the terminal (see local.py).
MAILERS = {
    "default": {
        "BACKEND": "django.core.mail.backends.smtp.EmailBackend",
        "OPTIONS": {
            "host": env("DJANGO_EMAIL_HOST", default="localhost"),
            "port": env.int("DJANGO_EMAIL_PORT", default=587),
            "username": env("DJANGO_EMAIL_USER", default=""),
            "password": env("DJANGO_EMAIL_PASSWORD", default=""),
            "use_tls": env.bool("DJANGO_EMAIL_USE_TLS", default=True),
        },
    },
}
DEFAULT_FROM_EMAIL = env("DJANGO_DEFAULT_FROM_EMAIL", default="Samwab <no-reply@samwab.local>")
# Resend's API key (build E14). In Render and .env only, never in Git. On the live
# site it switches sending to Resend (production.py); `check_email` uses it anywhere.
RESEND_API_KEY = env("RESEND_API_KEY", default="")

# The Figma screens' rules and words (build E26): apps/users/accounts/passwords.py.
AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "apps.users.accounts.passwords.AtLeastEightCharacters"},
    {"NAME": "apps.users.accounts.passwords.ALetterAndANumber"},
    {"NAME": "apps.users.accounts.passwords.NotLikeYourEmail"},
    {"NAME": "apps.users.accounts.passwords.NotTooEasyToGuess"},
]

LANGUAGE_CODE = "en-us"
TIME_ZONE = "UTC"
USE_I18N = True
USE_TZ = True

STATIC_URL = "static/"
# `collectstatic` copies every static file here at deploy time; WhiteNoise serves them.
STATIC_ROOT = BASE_DIR / "staticfiles"

# Uploaded files (piece photos). With CLOUDINARY_URL set (in .env), they go to
# Cloudinary, in PHOTO_FOLDER; without it, to the media/ folder on your machine.
# The live site always uses Cloudinary (production.py).
MEDIA_URL = "media/"
MEDIA_ROOT = BASE_DIR / "media"
CLOUDINARY_URL = env("CLOUDINARY_URL", default="")
PHOTO_FOLDER = env("DJANGO_PHOTO_FOLDER", default="samwab/local")
STORAGES = {
    "default": {
        "BACKEND": "apps.platform.core.storage.CloudinaryStorage"
        if CLOUDINARY_URL
        else "django.core.files.storage.FileSystemStorage"
    },
    "staticfiles": {"BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage"},
}
# The largest photo staff may upload, in bytes.
PHOTO_MAX_BYTES = 20 * 1024 * 1024
# Build E68 (the lead, 22 Dec): starting payment holds the pieces for this long; anyone else
# sees when it comes back on sale. Adding to the bag holds nothing. Unpaid by then, the next
# buyer can have it at once (no job needed: an expired hold is released when someone buys).
# How long the status page's answer is kept (build E69), in seconds. It lives in the
# "local" cache below, so a visitor to the status page never wakes the database.
STATUS_SECONDS = env.int("DJANGO_STATUS_SECONDS", default=60)

# ---------- Caches (build E74, pre-launch check 12 Dec, item 2) ----------
# "default" is shared by every server process and survives restarts and deploys: a table
# in PostgreSQL (Django's database cache; the table comes from migration core.0001). It
# holds what must be the same everywhere: allauth's sign-in and sign-up limits, the
# two-step wrong-code count and used codes, the admin's reset limit and the API's rate
# limits. Before E74 each process kept its own copy, so limits loosened with every worker
# and reset on every deploy. MAX_ENTRIES: Django's default of 300 would drop live counts
# early under load. "local" is one process's memory, for answers that may differ a little
# between processes and must not touch the database (the status page).
CACHES = {
    "default": {
        "BACKEND": "django.core.cache.backends.db.DatabaseCache",
        "LOCATION": "django_cache",
        "OPTIONS": {"MAX_ENTRIES": 20000},
    },
    "local": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache"},
}

# ---------- Error alerts (build E74, pre-launch check 12 Dec, item 1) ----------
# Every logged error (a crash in a request, a failed job, a failed webhook) emails this
# address, at most once per kind of error per ERROR_ALERT_EVERY_SECONDS. The email holds
# no personal data: where it happened, the kind of error and the request ID to find it
# in Render's logs. Empty: no alerts (local machines, tests).
ERROR_ALERT_EMAIL = env("DJANGO_ERROR_ALERT_EMAIL", default="")
ERROR_ALERT_EVERY_SECONDS = env.int("DJANGO_ERROR_ALERT_EVERY_SECONDS", default=3600)
# Chargebacks (build E74) go to finance; until a finance address is set, to the alert address.
FINANCE_ALERT_EMAIL = env("DJANGO_FINANCE_ALERT_EMAIL", default="") or ERROR_ALERT_EMAIL
CHECKOUT_HOLD_MINUTES = env.int("DJANGO_CHECKOUT_HOLD_MINUTES", default=10)
# Photos are kept at most this many pixels on their long side (build E63, memory):
# above the zoom size below and the 2000 px the sell flow asks for.
PHOTO_MAX_SIDE = env.int("DJANGO_PHOTO_MAX_SIDE", default=4096)
# The sizes the API sends for every photo (E7): each fits inside a square of this
# many pixels, never enlarged. thumb: shop cards; medium: the piece page; zoom:
# the "Look closer" viewer. Only on Cloudinary; elsewhere each is the photo itself.
PHOTO_SIZES = {"thumb": 400, "medium": 1200, "zoom": 2400}

# The stock import (apps/shop/listings/stock_import.py, build E24). The admin page
# stops starting new rows after STOCK_IMPORT_SECONDS (the live site ends a request
# at 30 s; staff press Continue for the rest) and keeps the two uploaded files in
# STOCK_IMPORT_DIR until the import is finished. A zip may hold at most
# STOCK_IMPORT_MAX_FILES files.
STOCK_IMPORT_SECONDS = env.float("DJANGO_STOCK_IMPORT_SECONDS", default=15.0)
STOCK_IMPORT_DIR = Path(
    env(
        "DJANGO_STOCK_IMPORT_DIR", default=str(Path(tempfile.gettempdir()) / "samwab-stock-imports")
    )
)
STOCK_IMPORT_MAX_FILES = 2000

# The piece page's "recent sales" (apps/shop/listings/price_explainer.py, build E8):
# comparable sales of the same design and grade from the last COMPARABLE_SALES_DAYS
# days, newest first, at most COMPARABLE_SALES_SHOWN of them.
COMPARABLE_SALES_DAYS = 365
COMPARABLE_SALES_SHOWN = 10

# Samwab's consignment fee in basis points (ML handoff: 25% = 2,500). The seller's
# price screen shows what she receives at her price (apps/shop/pricing, build E42).
CONSIGNMENT_FEE_BPS = env.int("DJANGO_CONSIGNMENT_FEE_BPS", default=2500)

# Sellers' listed bags stay with them until sold (build E43). Buying one needs the
# seller-ships flow (ML handoff step 7), so checkout refuses them until this is on.
SELLER_HELD_SALES_OPEN = env.bool("DJANGO_SELLER_HELD_SALES_OPEN", default=False)
# Build E75: after a sale she sends the bag herself, within this many working days
# (Monday to Friday, Chicago time; the day ends at 23:59). Missed: the buyer is refunded.
SELLER_SHIP_WORKING_DAYS = env.int("DJANGO_SELLER_SHIP_WORKING_DAYS", default=3)

# Delivery choices a buyer may pick at checkout (apps/shop/orders, D49 option A).
# For now only the buyer's own courier; add "keep_in_vault" here to switch it on.
DELIVERY_CHOICES_OFFERED = ["buyer_courier"]

# The vault's address (build E34): shown to a buyer collecting in person once she has
# paid, and used for her sales tax. Collecting in person is offered only when the
# street, city and ZIP are all set (the owners: the vault is in Illinois).
VAULT_ADDRESS = {
    "line1": env("DJANGO_VAULT_ADDRESS_LINE1", default=""),
    "line2": env("DJANGO_VAULT_ADDRESS_LINE2", default=""),
    "city": env("DJANGO_VAULT_ADDRESS_CITY", default=""),
    "region": env("DJANGO_VAULT_ADDRESS_STATE", default="IL"),
    "postal_code": env("DJANGO_VAULT_ADDRESS_ZIP", default=""),
    "country": "US",
}
# Opening hours shown with the address, such as "Mon to Fri, 10:00 to 17:00". Empty:
# the hand-over hours below are shown instead.
VAULT_HOURS = env("DJANGO_VAULT_HOURS", default="")
# When the vault hands pieces to couriers (build E46; the Figma "Book your courier",
# D130): day -> [opens, closes] in VAULT_TIMEZONE, or null when closed. A courier
# pickup must fall inside them. Set DJANGO_VAULT_HANDOVER_HOURS to JSON to change
# them, or to "{}" to allow any future time.
VAULT_TIMEZONE = env("DJANGO_VAULT_TIMEZONE", default="America/Chicago")
VAULT_HANDOVER_HOURS = env.json(
    "DJANGO_VAULT_HANDOVER_HOURS",
    default={
        "mon": ["10:00", "18:00"],
        "tue": ["10:00", "18:00"],
        "wed": ["10:00", "18:00"],
        "thu": ["10:00", "18:00"],
        "fri": ["10:00", "18:00"],
        "sat": ["10:00", "14:00"],
        "sun": None,
    },
)
if VAULT_ADDRESS["line1"] and VAULT_ADDRESS["city"] and VAULT_ADDRESS["postal_code"]:
    DELIVERY_CHOICES_OFFERED.append("collect_in_person")
# Build E75: buying a seller's bag (it goes from her home to the buyer's address).
if SELLER_HELD_SALES_OPEN:
    DELIVERY_CHOICES_OFFERED.append("seller_ships")

# Jobs that run every few minutes (apps/platform/core/jobs.py, build E30). Render's
# free plan has no scheduler, so a monitor calls GET /api/v1/jobs/run/<JOBS_SECRET>/
# every 5 minutes. Empty (the default) switches the address off. The secret must be
# at least 32 letters, digits, "-" or "_" (check core.E002). Each call stops starting
# new work after JOBS_SECONDS, under the live site's 30-second limit per request.
JOBS_SECRET = env("DJANGO_JOBS_SECRET", default="")
JOBS_SECONDS = env.float("DJANGO_JOBS_SECONDS", default=20.0)

# Where the vault is, as the shop card says it: "Custody · Illinois, USA" (E28, the
# lead on 2 Dec). Shown for pieces in the vault only.
VAULT_PLACE = env("DJANGO_VAULT_PLACE", default="Illinois, USA")
# The photo service (build E38; ML contract). Jobs go to ML_SERVICE_URL + /v1/jobs and
# results come back to ML_CALLBACK_URL (this backend's /webhooks/ml/), both signed
# with ML_WEBHOOK_SECRET (the service keeps the same value). Unset: photos are saved
# and wait as "checking"; jobs are sent once it is set.
ML_SERVICE_URL = env("DJANGO_ML_SERVICE_URL", default="")
ML_WEBHOOK_SECRET = env("DJANGO_ML_WEBHOOK_SECRET", default="")
ML_CALLBACK_URL = env("DJANGO_ML_CALLBACK_URL", default="")
# The real embedder's vector length (ML contract Part A6). Vectors of any other
# length, such as fake mode's 8 numbers, are not stored (build E40).
ML_EMBEDDING_DIMENSIONS = env.int("DJANGO_ML_EMBEDDING_DIMENSIONS", default=768)
# Build E53 (the ML team, 17 Dec 2026): an accepted bag's price range comes from the
# service's price job (live eBay asking prices, its own model as backup); our past-sales
# range (comparables_v1) is the fallback when the job fails or is late. Off: past sales only.
ML_PRICE_JOBS = env.bool("DJANGO_ML_PRICE_JOBS", default=True)

# Build E54 (the Figma's S3.1, agreed on a call): sellers' photos come only from the live
# Samwab camera (a session with a code, random checks, a stamp). Off until the camera
# screens are live (F20); then uploads are refused and the check needs camera photos.
SELL_LIVE_CAMERA_ONLY = env.bool("DJANGO_SELL_LIVE_CAMERA_ONLY", default=False)
# Build E58 (the Figma's S13): a seller lists only once her payout account (Stripe Connect)
# can be paid and her card for the failed-sale fee is saved. Off until payouts are tried
# in the Stripe sandbox (Connect turned on there); the screens work either way.
SELL_PAYOUTS_REQUIRED = env.bool("DJANGO_SELL_PAYOUTS_REQUIRED", default=False)
# Build E59 (S1.3): a seller lists only once Stripe Identity has confirmed her ID. Off until
# tried in the Stripe sandbox (Identity turned on there); the screens work either way.
SELL_IDENTITY_REQUIRED = env.bool("DJANGO_SELL_IDENTITY_REQUIRED", default=False)
# Build E60 (Hassan's stolen-phone case): an order to an address she has never had an
# order delivered to needs her password or two-step code within the last 10 minutes.
NEW_ADDRESS_NEEDS_PROOF = env.bool("DJANGO_NEW_ADDRESS_NEEDS_PROOF", default=True)
NEW_ADDRESS_PROOF_SECONDS = 600
# Build E60: a migration waits at most this long for a table lock, then fails with a
# clear error, instead of hanging the deploy (PostgreSQL only).
MIGRATE_LOCK_TIMEOUT = env.str("DJANGO_MIGRATE_LOCK_TIMEOUT", default="10s")
# The vault's name, for "Vault 1 · shelf 14-B" on the piece page and My Vault (E33).
VAULT_NAME = env("DJANGO_VAULT_NAME", default="Vault 1")

# Legal texts (apps/users/legal, build 11). A text asks for nothing until staff publish
# it in the admin. Sign-up's "I agree" box accepts the first list, and ``next_steps``
# shows ``accept_terms`` while one of them is not accepted; checkout needs the second.
LEGAL_SIGNUP_DOCUMENTS = ["terms_of_service", "privacy_policy"]
LEGAL_CHECKOUT_DOCUMENTS = ["terms_of_service", "returns_policy"]

# Save for later (apps/shop/listings, build E11): the most pieces one account may save.
MAX_SAVED_LISTINGS = 200

# Drops (build E13): confirmed mailing-list members see and buy a drop this many hours
# before everyone else.
DROP_EARLY_HOURS = 24

DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

# The API speaks JSON only, and every endpoint needs a logged-in user
# unless the view says otherwise.
REST_FRAMEWORK: dict[str, Any] = {
    "DEFAULT_RENDERER_CLASSES": ["rest_framework.renderers.JSONRenderer"],
    "DEFAULT_PARSER_CLASSES": ["rest_framework.parsers.JSONParser"],
    "DEFAULT_AUTHENTICATION_CLASSES": ["rest_framework.authentication.SessionAuthentication"],
    "DEFAULT_PERMISSION_CLASSES": ["rest_framework.permissions.IsAuthenticated"],
    # Every error uses one format. See apps/platform/core/api/errors.py.
    "EXCEPTION_HANDLER": "apps.platform.core.api.errors.exception_handler",
    # Every list is paged the same way. See apps/platform/core/api/pagination.py.
    "DEFAULT_PAGINATION_CLASS": "apps.platform.core.api.pagination.CursorPagination",
    # Builds the OpenAPI file from the code.
    "DEFAULT_SCHEMA_CLASS": "drf_spectacular.openapi.AutoSchema",
    "TEST_REQUEST_DEFAULT_FORMAT": "json",
    # Rate limits (build E74, pre-launch check item 2) on the endpoints anyone can call.
    # Only views that name a ``throttle_scope`` are limited. Counts live in the shared cache.
    # NUM_PROXIES 0: the address is REMOTE_ADDR, which ClientIpMiddleware has already set to
    # the visitor's (core/client_ip.py), so DRF must not read X-Forwarded-For itself.
    "DEFAULT_THROTTLE_CLASSES": [
        "rest_framework.throttling.ScopedRateThrottle",
        # Build E80: what a signed-in person changes, per account (core/throttles.py).
        "apps.platform.core.throttles.ChangeRateThrottle",
    ],
    "DEFAULT_THROTTLE_RATES": {
        # Join, confirm and leave the mailing list: sends emails.
        "mailing_list": env("DJANGO_RATE_MAILING_LIST", default="20/hour"),
        # Passport look-ups (Verify, QR codes): stops anyone trying codes one after another.
        # Generous, because the website's server renders Verify and piece pages from a few
        # Cloudflare addresses.
        "passport": env("DJANGO_RATE_PASSPORT", default="120/min"),
        # Waking the photo service: harmless, but each call starts a request to it.
        "wake": env("DJANGO_RATE_WAKE", default="30/min"),
        # Build E80, per account, changes only. Far above what a person does.
        "offers": env("DJANGO_RATE_OFFERS", default="30/hour"),
        "messages": env("DJANGO_RATE_MESSAGES", default="60/hour"),
        "checkout": env("DJANGO_RATE_CHECKOUT", default="20/hour"),
        "sell_start": env("DJANGO_RATE_SELL_START", default="20/day"),
        "sell_photos": env("DJANGO_RATE_SELL_PHOTOS", default="300/hour"),
        "addresses": env("DJANGO_RATE_ADDRESSES", default="30/hour"),
    },
    "NUM_PROXIES": 0,
}

SPECTACULAR_SETTINGS: dict[str, Any] = {
    "TITLE": "Samwab API",
    "DESCRIPTION": "Back end for Samwab Luxury.",
    "VERSION": "1.0.0",
    "SCHEMA_PATH_PREFIX": "/api/v1",
    # Several models have a "status"; give each list of statuses its own name.
    "ENUM_NAME_OVERRIDES": {
        "OrderStatusEnum": "apps.shop.orders.enums.OrderStatus",
        "ListingStatusEnum": "apps.shop.listings.enums.ListingStatus",
        # Buyer or seller, in offers and conversations (build E44).
        "PartyEnum": "apps.shop.offers.enums.Party",
        # One grade list for pieces, filters and the price explainer (build E8).
        "ConditionGradeEnum": "apps.inventory.catalog.enums.ConditionGrade",
        "SaleSourceEnum": "apps.inventory.catalog.enums.SaleSource",
        "AdjustmentDirectionEnum": "apps.shop.listings.enums.AdjustmentDirection",
        # Legal texts and consents (build 11): "kind" is also a photo's and a payment's field.
        "LegalDocumentKindEnum": "apps.users.legal.enums.DocumentKind",
        "ConsentKindEnum": "apps.users.legal.enums.ConsentKind",
        # Build E34: a return's reason, beside a refund's and a cancellation's.
        "ReturnReasonEnum": "apps.shop.orders.enums.ReturnReason",
        "ReasonEnum": "apps.shop.orders.enums.RefundReason",  # E33 name, kept
        # Build E37: the delivery choices list names it as an order and checkout do.
        "DeliveryChoiceEnum": "apps.shop.orders.enums.DeliveryChoice",
        # Build E38: the sell flow.
        "SubmissionStatusEnum": "apps.inventory.submissions.enums.SubmissionStatus",
        "QualityStatusEnum": "apps.inventory.submissions.enums.QualityStatus",
        "QualityReasonEnum": "apps.inventory.submissions.enums.QualityReason",
        "CompletenessEnum": "apps.inventory.submissions.enums.Completeness",
        # Build E54: the live camera session's state on her computer.
        "CameraStateEnum": "apps.inventory.submissions.camera.STATES",
    },
    "SERVE_INCLUDE_SCHEMA": False,
    # Anyone can read the API description for now. Reviewed in the security build.
    "SERVE_PERMISSIONS": ["rest_framework.permissions.AllowAny"],
}

# Logs go to the console as one JSON object per line, each with the request ID.
LOGGING: dict[str, Any] = {
    "version": 1,
    "disable_existing_loggers": False,
    "filters": {
        "request_id": {"()": "apps.platform.core.logs.RequestIdFilter"},
    },
    "formatters": {
        "json": {"()": "apps.platform.core.logs.JsonFormatter"},
        "plain": {
            "format": "{levelname} {name} [{request_id}] {message}",
            "style": "{",
        },
    },
    "handlers": {
        "console": {
            "class": "logging.StreamHandler",
            "filters": ["request_id"],
            "formatter": "json",
        },
        # Build E74: errors also email ERROR_ALERT_EMAIL (apps/platform/core/alerts.py).
        "alert": {
            "class": "apps.platform.core.alerts.ErrorAlertHandler",
            "level": "ERROR",
            "filters": ["request_id"],
        },
    },
    "root": {"handlers": ["console", "alert"], "level": "INFO"},
    "loggers": {
        "django": {"handlers": ["console", "alert"], "level": "INFO", "propagate": False},
        # Stripe's library logs every request at INFO; keep only its warnings.
        "stripe": {"handlers": ["console", "alert"], "level": "WARNING", "propagate": False},
    },
}


# ---------- Admin site (django-unfold; build E16) ----------
# A plain-words admin for non-developers: a home page with the day's numbers and each
# person's tasks, and a menu grouped by task in which each role sees its own screens.
from django.templatetags.static import static  # noqa: E402

from apps.platform.core.admin_menu import NAVIGATION as _ADMIN_NAVIGATION  # noqa: E402

# Colours from the Figma design (PDF export, 24 Nov; build E17). The admin stays light
# because the design has no dark version.
_ESPRESSO, _CREAM, _SAND, _LINE, _GOLD = "#2b1712", "#f7f2ea", "#e8e0d2", "#d9d0c1", "#b08a4e"

UNFOLD = {
    "SITE_TITLE": "Samwab admin",
    "SITE_HEADER": "Samwab",
    "SITE_SUBHEADER": "Shop admin",
    "SITE_SYMBOL": "diamond",
    "SITE_ICON": lambda request: static("samwab_admin/monogram.svg"),
    "SITE_URL": None,
    "THEME": "light",
    "STYLES": [lambda request: static("samwab_admin/samwab.css")],
    # Build A1: list rows readable on a phone (each cell gets its column's name).
    "SCRIPTS": [lambda request: static("samwab_admin/admin.js")],
    "COLORS": {
        # Warm greys, from white through cream and sand to espresso.
        "base": {
            "50": "#fcfaf6",
            "100": _CREAM,
            "200": _SAND,
            "300": _LINE,
            "400": "#b3ab9e",
            "500": "#6b615b",  # muted text (A1: was #8c857a, 3.3:1 on cream; now 5.4:1)
            "600": "#4f4e49",  # body text
            "700": "#3e3530",
            "800": "#33231d",
            "900": _ESPRESSO,  # headings
            "950": "#1a0f03",
        },
        # Gold for highlights, espresso for buttons, the action bar and links.
        "primary": {
            "50": "#faf6ef",
            "100": "#f3ebdd",
            "200": "#e6d6b8",
            "300": "#d4b98a",
            "400": "#c4a26a",
            "500": _GOLD,
            "600": _ESPRESSO,
            "700": "#24130f",
            "800": "#1f100c",
            "900": "#1a0f03",
            "950": "#120a02",
        },
    },
    "DASHBOARD_CALLBACK": "apps.platform.core.admin_home.home",
    "SIDEBAR": {
        "show_search": False,
        "show_all_applications": False,
        "navigation": _ADMIN_NAVIGATION,
    },
}
