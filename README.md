# Samwab API

Back end for Samwab Luxury, a vault for vintage luxury. Pieces are verified once,
stored near buyers, and can change owner without moving. This repository holds the
Django API. The front ends live in their own repository.

## Stack

| Tool | Version |
|---|---|
| Python | 3.13 |
| Django | 6.1 |
| Django REST Framework | 3.18 |
| API description | drf-spectacular (OpenAPI 3) |
| Sign-up and login | django-allauth 65 (headless API) |
| Password hashing | Argon2 |
| Piece attribute rules | jsonschema 4.26 (JSON Schema draft 2020-12) |
| Tests | pytest, pytest-django |
| Code quality | Ruff (lint and format), mypy |

## Contents

1. [Set up your machine](#set-up-your-machine) (first time only, about 15 minutes)
2. [Run the app](#run-the-app)
3. [Try it](#try-it): the admin site, staff roles and the audit log, sign-up from the command line
4. [Everyday commands](#everyday-commands)
5. [How we write code](#how-we-write-code): layers, test-driven development, test rules
6. [Checks to run before you push](#checks-to-run-before-you-push)
7. [Git and build scripts](#git-and-build-scripts)
8. [When something goes wrong](#when-something-goes-wrong)
9. Reference: [project structure](#project-structure), [apps](#apps), [shared building blocks](#shared-building-blocks), [API](#api), [staff roles and the audit log](#staff-roles-and-the-audit-log), [safe retries](#safe-retries-the-idempotency-key-header), [deploying to Render](#deploying-to-render-and-neon), [settings](#settings-and-environment-variables), [build history](#build-history)

## Set up your machine

Do this once per computer. Every command below is typed in a terminal: on Windows
use **Git Bash** (it comes with Git), on macOS or Linux use the normal terminal.

### 1. Install the tools

| Tool | Why | Get it |
|---|---|---|
| Git | Get the code, save your work | https://git-scm.com/downloads (on Windows this also installs Git Bash) |
| Python 3.13 | Runs the app | https://www.python.org/downloads/ (choose 3.13.x). On Windows, tick **"Add python.exe to PATH"** in the installer |
| A code editor | Read and change the code | VS Code is what the team uses: https://code.visualstudio.com/ |

Check them. Each command should print a version:

```bash
git --version
py -3.13 --version        # Windows
python3.13 --version      # macOS and Linux
```

You do not need to install a database, Docker or Redis yet. The local database is
a single file that Django creates for you.

### 2. Get the code

```bash
cd ~/Desktop
git clone https://github.com/SamwabLuxury/samwab-luxury-backend.git samwab
cd samwab
git checkout dev                           # all work starts from dev (GitHub's default branch)
```

### 3. Make the virtual environment

A virtual environment (`.venv`) keeps this project's packages apart from the rest
of your computer. Create it once, inside the project folder:

```bash
py -3.13 -m venv .venv            # Windows
python3.13 -m venv .venv          # macOS and Linux
```

Then **activate it**. Do this in every new terminal window, before any `python` or
`pip` command:

```bash
source .venv/Scripts/activate     # Windows (Git Bash)
source .venv/bin/activate         # macOS and Linux
```

Your prompt now starts with `(.venv)`. Check that it is the right Python:

```bash
python --version                  # must say Python 3.13.x
```

### 4. Install the packages

```bash
python -m pip install --upgrade pip
python -m pip install -r requirements/dev.txt
```

`requirements/base.txt` is what the app needs everywhere; `dev.txt` adds the test
and code-quality tools; `prod.txt` adds the web server used on servers. Versions are
pinned, so everyone gets exactly the same packages.

### 5. Create your `.env` file

The app reads its secret settings from a file called `.env`, which Git ignores.

```bash
cp .env.example .env
python -c "import secrets; print(secrets.token_urlsafe(50))"
```

Open `.env` in your editor and replace `change-me` with the long text the second
command printed. Nothing else is needed on your machine.

### 6. Create the database and your admin login

```bash
python manage.py migrate            # creates db.sqlite3 with every table
python manage.py createsuperuser    # asks for your email and a password
```

The superuser is your own login for the admin site. Use your real email; there is
no username. The first time you open the admin it asks you to set up two-step login
with an authenticator app on your phone (Try it, "Two-step login for staff").

### 7. Turn on the pre-commit checks (optional, recommended)

```bash
pre-commit install
```

From now on, every `git commit` first runs the linter and formatter on the files
you changed, so badly formatted code never reaches a commit.

## Run the app

```bash
cd ~/Desktop/samwab
source .venv/Scripts/activate       # macOS and Linux: source .venv/bin/activate
python manage.py runserver
```

Leave that terminal open; the app runs until you press `Ctrl+C`. Open a second
terminal for anything else (and activate the virtual environment there too).

| Open | What you see |
|---|---|
| http://127.0.0.1:8000/api/v1/health/ | `{"status": "ok"}`: the API is running |
| http://127.0.0.1:8000/admin/ | The admin site. Log in with your superuser email and password |
| http://127.0.0.1:8000/api/v1/docs/ | Every endpoint of our API, with a "Try it out" button |
| http://127.0.0.1:8000/_allauth/openapi.html | The sign-up and login endpoints (django-allauth) |
| http://127.0.0.1:8000/api/v1/schema/ | The OpenAPI file. Import it into Postman |

On your machine:

- `manage.py` uses `configurations.settings.local`: debug pages are on and DRF's
  browsable pages are shown.
- Emails, such as sign-up codes, are **printed in the `runserver` terminal**.
  Nothing is sent.
- The database is the file `db.sqlite3`. It is yours alone; Git ignores it.
  It moves to PostgreSQL (Neon) in build 01.

## Try it

### The catalog, in the admin site

1. Open http://127.0.0.1:8000/admin/catalog/brand/add/, type `Hermès` and save.
   The slug (`hermes`) fills itself in.
2. Add a category (`Bags`) and a design (`Kelly 28`, brand Hermès, category Bags).
3. Open http://127.0.0.1:8000/api/v1/brands/ and
   http://127.0.0.1:8000/api/v1/product-models/?brand=hermes to see them in the API.

### Photos of a piece

1. Open a piece in the admin site (http://127.0.0.1:8000/admin/pieces/piece/).
2. In **Photos** at the bottom, choose a JPEG, PNG or WebP file, pick its kind
   (listing photo, condition photo or flaw close-up) and save. Optionally give it a
   **name** (what it shows, such as `Stamp`, up to 60 characters) and a **note**
   (one line on what to look for, up to 300). The piece page's "Look closer"
   viewer shows them; leave them empty and the photo shows without them.
3. The photo shows as a small preview, stored under a new name with its location
   data removed: on Cloudinary if your `.env` has `CLOUDINARY_URL` (folder
   `samwab/local`), otherwise in the `media/pieces/` folder.

### Import stock from the stock sheet (build E24)

Staff keep stock in a Google Sheet (one row per item on its **Stock** tab, each with
an item code such as `SW-0006`) and the photos in one folder per item, named with
the code (`SW-0006/SW-0006-1.jpg`, `-2.jpg`…; photo 1 is the front).

1. In Google Sheets: **File → Download → Microsoft Excel (.xlsx)**. Zip the photo
   folders.
2. Admin: **Shop → Import stock** (intake staff and owners). Choose the two files
   and press **Check the files**: a table shows each row and what will happen, with
   the reason when a row is skipped (no condition, a brand not in the admin yet, no
   photos…). Nothing is saved yet.
3. Press **Import**. Each ready row (Status **Draft**) becomes a piece with its
   photos in number order and a **draft** listing at the asking price. The page
   imports for about 15 seconds at a time (the live site ends a request at 30);
   press **Continue** until it says it is done.
4. As usual: move the new pieces into the vault, verify them and publish them (tick
   many at once on Pieces and Pieces for sale).

Rules: brands and categories are matched (any case; "Bag" finds "Bags"), never
created. Prices must be in USD. Consigned rows are skipped (owners list those in a
later build). Each piece keeps its item code (**Stock sheet code**, staff only), so
a row is never imported twice: import again after fixing the sheet and only the new
rows come in. A piece added by hand before the import gets its code typed into that
box first, or the import would add it a second time.

From a terminal (no time limit; for the live site, with its `DATABASE_URL` and
`CLOUDINARY_URL` in your `.env`):

```bash
python manage.py import_stock stock.xlsx photos.zip --by you@samwabluxury.com --check
python manage.py import_stock stock.xlsx photos.zip --by you@samwabluxury.com
```

### Send email through Resend

Emails (sign-up codes, password resets, mailing-list emails) go through Resend's
HTTPS API. Render's free plan blocks the usual email (SMTP) ports, so SMTP is not
used there.

1. In Resend, **Domains** > **Add Domain**: add Samwab's domain and put the DNS
   records it shows at the domain's DNS provider. Wait until Resend says
   **Verified**. Until then Resend sends only to your own address.
2. **API Keys** > **Create API Key** with sending access. Copy it once.
3. On your machine, put in `.env` (never in Git or chat):
   `RESEND_API_KEY=re_...` and
   `DJANGO_DEFAULT_FROM_EMAIL="Samwab <no-reply@your-verified-domain>"`.
4. Run `python manage.py check_email you@example.com`. It sends one test email and
   says `Email is working`; if Resend refuses, it shows Resend's reason (a wrong
   key, or a sending address not on the verified domain). If it says
   `Could not reach Resend`, the request timed out or the connection dropped: nothing
   was tested, so check your internet connection and run it again in a minute.
5. In Render, **Environment**: add the same two variables and remove
   `DJANGO_EMAIL_TO_LOGS`. After the deploy, sign up with a new address on the web
   app (or join the mailing list) and check the inbox.

On your machine, emails from the app itself still print in the `runserver`
terminal (local settings); only `check_email` uses Resend there.

### Check the Cloudinary keys

1. In the Cloudinary console, open **Settings → API Keys** and copy the
   **API environment variable** (`cloudinary://<api key>:<api secret>@<cloud name>`,
   with your secret filled in).
2. Add it to `.env` (never to Git or chat): `CLOUDINARY_URL=cloudinary://...`
3. Run `python manage.py check_photo_storage`. It uploads a tiny picture, prints its
   link (open it: a small brown square), deletes it, and says
   `Photo storage is working (Cloudinary, folder samwab/local).`

Photos you added before setting `CLOUDINARY_URL` stay in `media/` and their previews
break (their links now point at Cloudinary). Delete those photo rows and add them
again, or remove `CLOUDINARY_URL` from `.env` to go back to `media/`.

### List a piece for sale

Log in to the admin site as a superuser or as a member of `intake_staff`. Every
step is an admin screen, so it works the same on the live site (no shell needed).

1. **House account (once):** house stock belongs to Samwab's house account. Add a
   user at `/admin/accounts/user/add/` (for example `house@samwabluxury.com`), then
   on its page tick **Is house account** and save.
2. **The piece:** `/admin/pieces/piece/add/`, source **House stock**, owner the house
   account, brand, category, title; in **Photos** add at least one photo of kind
   **Listing photo** (Photos of a piece, above).
3. **Into the vault:** on the piece list, tick the piece, choose
   **Mark on its way to the vault** and press **Go**; then **Received at intake**;
   then **Put in the vault**. Each step is checked (a step out of order is refused
   with the step needed first) and recorded in the audit log. A piece already in the
   vault cannot be sent out from here: a sale does that. (Build E7a; the custody
   build will replace these with custody events that also record the shelf.)
   **Faster (build E25):** tick any number of pieces, choose **Run several steps…**
   and press **Go**; tick the steps (the three above and, for reviewers, **Verified
   authentic**) and press **Run the ticked steps**. They run in that order on every
   piece, one record each; steps a piece has passed are skipped, and a step that
   cannot happen stops that piece only, with the reason.
4. Open http://127.0.0.1:8000/admin/listings/listing/add/, pick the piece, choose
   **From the vault**, type the price in dollars (`12,500.00`) and save.
5. On the list page, tick it, choose **Publish the selected drafts** and press **Go**.
6. Open http://127.0.0.1:8000/api/v1/listings/ to see it in the browse API.
7. **Price explainer (optional):** give the piece a condition grade, and add past
   sales of the same design at that grade at `/admin/catalog/comparablesale/add/`;
   they appear under `price_explainer.recent_sales` on
   `/api/v1/listings/<id>/`. On the listing's page, **Price explainer: adjustments**
   takes lines such as "Complete set", **Add**, `300.00`.

### Verify a piece and issue its passport

1. Give a staff member the `reviewer` role (or log in as a superuser). On the piece
   list (`/admin/pieces/piece/`), tick the piece and choose
   **Verified authentic: issue the passport** (or **Not authentic**). The result is
   recorded once and cannot change. Verifying issues the passport at the same moment:
   a number printed on the card (`Nº 0000 01`) and a 10-character code for the QR link.
2. **Condition report** (`intake_staff`): `/admin/passports/conditionreport/add/`, pick
   the piece, the grade and a summary, and type the flaws one per line:
   `corner_rub | minor | Base, front left | Light rubbing.` The report's grade becomes
   the piece's grade. Reports are never edited: a new look is a new report.
3. **Restoration** (optional): `/admin/passports/restoration/add/`, what was done, by
   whom, when and what it cost (the cost stays with staff).
4. Open `http://127.0.0.1:8000/api/v1/passports/<code>/` (the code is on
   **Passports**, `/admin/passports/passport/`). The piece's listing now shows
   `passport_code` and `passport_number` too. Untick **Shown to the public** on the
   passport's page to hide it.

### Staff roles and the audit log

1. Open http://127.0.0.1:8000/admin/audit/auditevent/. Every change you just made
   is there, in words ("Piece: check result recorded"), with who did it, an **Open**
   link to the row and what changed; open an event for the old and new values, your
   IP address and the request ID. Nothing on this screen can be changed or deleted.
2. Add a staff member: http://127.0.0.1:8000/admin/accounts/user/add/, any email and
   password. On the next page switch on **Is staff**, tick **Catalog editor** under
   **Roles** and save. The audit log now shows "Account: changed" with the role given.
3. Log in as that person in a private browser window. They see the catalog screens
   only. Add them to `intake_staff` instead and they see pieces, with the catalog
   read only.

### The admin's sign-in pages (build E32c)

`/admin/login/`, forgot password and the two-step pages are pages of their own in
the Figma design ("05 · Sign in", "05 · Forgot password", the mobile sign-in), in the
emails' colours: the espresso bar, a photo of the pieces (on a phone, on top with
"Every piece here has a passport."), the S logo and SAMWAB, and a cream card. They
are in `templates/admin/sign_in/` and `templates/admin/two_step/`, styled by
`samwab_admin/sign-in.css`; `sign-in.js` adds the eye button, one box per code digit,
the password checks and the "Send a new code in 0:38" countdown. Every page works
without it. The code is in `apps/users/accounts/admin_sign_in.py`.

- **Wrong passwords:** the shop's words ("That email and password don't match. Try
  again, or reset your password."). Five wrong for one email lock that email out of
  the admin for 15 minutes (answer 429, "Too many tries. Wait 15 minutes, or reset
  your password."); a good sign-in or a reset clears the count. A customer's own
  password is told the admin is for staff, and where to sign in instead.
- **Forgot password?** Three steps, as on the main site and through the same allauth
  reset: `/admin/reset-password/` (the email), `code/` (the 6-digit code from the
  same designed email, "Your Samwab password reset code"; 10 minutes, 3 tries, a new
  code after a minute) and `new/` (the new password, with the same password rules).
  Saving signs out every other device. A staff member is then signed in and goes on to
  the second step, with "Password changed. You're signed in, and other devices were
  signed out."; anyone else is sent to the shop.
- **The second step:** "One more step." with six code boxes; "Use a recovery code"
  switches to one field for an 8-digit recovery code.

### Two-step login for staff

Every staff account (superusers too) passes a second step before any admin page.

1. Install an authenticator app on your phone: Google Authenticator, Microsoft
   Authenticator, 1Password or similar.
2. Log in at http://127.0.0.1:8000/admin/ with your email and password. The admin
   sends you to **Set up two-step login**: scan the QR code with the app (or type the
   key under it), then type the 6-digit code the app shows.
3. The next page shows 10 **recovery codes**, once. Save them in your password
   manager. Each works once instead of the app's code, for a lost phone.
4. From now on, every admin login asks for the app's code after the password.

Five wrong codes lock the second step for 15 minutes. Lost the phone and the codes?
Another developer (or you, on your machine) runs
`python manage.py reset_two_step <email>`; the person sets it up again at the next
admin page. On the live site, run it as a one-off command (Deploying, "One-off commands").

### Add a delivery address

Log in at http://127.0.0.1:8000/admin/ first (the API uses the same login), then
open http://127.0.0.1:8000/api/v1/me/addresses/. At the bottom of the page, send:

```json
{"recipient_name": "Adaeze Obi", "line1": "12 Admiralty Way", "city": "Lagos", "country": "NG"}
```

The answer has `"is_default": true` (your first address). In the database the name
and street are unreadable; only the city is plain:

```bash
python manage.py shell -c "from django.db import connection; c = connection.cursor(); c.execute('SELECT recipient_name_enc, line1_enc, city FROM addresses'); print(c.fetchall())"
```

### Check the Stripe sandbox keys

1. In the Stripe dashboard, check the **Sandbox** banner, open **Developers** →
   **API keys** and copy the **secret key** (`sk_test_...`).
2. Add it to your `.env` (never to Git or chat):
   ```
   STRIPE_SECRET_KEY=sk_test_...
   ```
3. Run `python manage.py check_payments`. It makes a $1.00 test payment and
   cancels it, then says `Payments are working with stripe.` In the dashboard,
   **Payments** shows the cancelled $1.00. It refuses live keys.

### Buy a piece, end to end (Stripe sandbox)

You need a live listing (above) and your sandbox key in `.env`. The buyer must be
a different account from the admin (an admin cannot buy the house's own stock).

1. Sign up and log in a buyer with the commands in the next section, "Sign up and
   log in from the command line" (steps 1 to 3). Keep that terminal: `API`,
   `TOKEN` and `cookies.txt` are used below.
2. Give the buyer an address for her courier, and copy its `id` from the answer:
   ```bash
   curl -s -b cookies.txt -H "X-CSRFToken: $TOKEN" -H "Content-Type: application/json" \
     -d '{"recipient_name": "Adaeze Obi", "line1": "12 Admiralty Way", "city": "Lagos", "region": "Lagos", "postal_code": "106104", "country": "NG"}' \
     $API/api/v1/me/addresses/
   ```
   Copy one or two listings' `id` from `curl -s $API/api/v1/listings/`, then pay for
   them as one bag (for now the buyer's own courier is the only delivery choice):
   ```bash
   curl -s -b cookies.txt -H "X-CSRFToken: $TOKEN" -H "Idempotency-Key: try-1" \
     -H "Content-Type: application/json" \
     -d '{"listing_ids": ["<a listing id>", "<another listing id>"], "payment_option": "pay_in_full", "delivery_choice": "buyer_courier", "shipping_address_id": "<the address id>"}' \
     $API/api/v1/orders/
   ```
   The answer has the order (`pending_payment`, `pay_by` 15 minutes ahead, one
   `items` entry per piece, `subtotal` and `total` for all of them) and one
   `payment` whose `client_secret` starts with the Stripe payment's id (`pi_...`).
   Sending it again with the same `Idempotency-Key` gives the same answer.
3. Pay it as a buyer would, with Stripe's test card, in the Stripe sandbox's
   **Workbench → Shell**:
   ```
   stripe payment_intents confirm pi_... -d payment_method=pm_card_visa -d return_url=https://example.com
   ```
   (`return_url` is needed because the payment accepts every method switched on in
   the dashboard, and some of those leave the page.)
4. Stripe cannot reach your machine, so ask it: `python manage.py reconcile_payments`.
   `curl -s -b cookies.txt $API/api/v1/orders/` now shows `paid`, and the listing
   is `sold`. (On the live site the webhook does this by itself.)

To see a decline, confirm with `-d payment_method=pm_card_chargeDeclined` instead:
the order stays `pending_payment` and the admin shows the reason on its payment.

### A seller's sold bag, sent by the seller (build E75)
- Off until `DJANGO_SELLER_HELD_SALES_OPEN=true`: until then a seller's listed bag can't be bought. Turn it on only once sellers can be paid (Stripe Connect), because the money waits with Samwab.
- A seller's bag is bought on its own (never with vault pieces) and sent by her to the buyer's address (delivery `seller_ships`).
- When the payment arrives she is emailed "You've sold it": send it by the end (11:59 pm Chicago time) of the third working day, Monday to Friday (`DJANGO_SELLER_SHIP_WORKING_DAYS`, default 3; US holidays aren't counted). A day before, a reminder.
- She books her own courier (UPS, FedEx, USPS or another), declares the full value, and enters the courier and tracking number on the website's "Ship it" page (`POST /api/v1/sell/sales/{id}/sent/`). The buyer is emailed the tracking number; she presses "It arrived", then 12 hours to ask for a return, then the sale is final.
- Not sent in time: the jobs refund the buyer in full (reason "The seller didn't send it in time", no staff name) and email the seller that the sale was cancelled. The bag isn't put back on sale.
- In the admin, the order shows "Ship by" (staff can move it) and when the seller emails went.

### Error alerts, the shared cache and rate limits (build E74)
- **Error alerts.** Set `DJANGO_ERROR_ALERT_EMAIL` (for example `dev@samwabluxury.com`) on Render. Every error the backend logs then emails that address, at most once an hour for each kind of error (`DJANGO_ERROR_ALERT_EVERY_SECONDS`, default 3600). The email says where it happened, the kind of error and the request ID; it never holds the error's text, a buyer's details or an address with IDs. Search Render's logs for the request ID to see the rest. Empty (the default): no alerts.
- **Chargebacks.** Set `DJANGO_FINANCE_ALERT_EMAIL` for the email when a buyer's bank opens or decides a chargeback (default: the alert address). In Stripe, add the events `charge.dispute.created`, `charge.dispute.updated` and `charge.dispute.closed` to the webhook endpoint. Staff see them in the admin under Money, Chargebacks, and answer them in Stripe's dashboard before the deadline.
- **Shared cache.** Sign-in limits, two-step wrong-code counts and the API's rate limits are kept in a table in the database (`django_cache`, made by `migrate`), so they are the same in every worker and survive deploys. Nothing to set.
- **Rate limits.** Per visitor: joining, confirming and leaving the mailing list 20 an hour (`DJANGO_RATE_MAILING_LIST`), passport look-ups 120 a minute (`DJANGO_RATE_PASSPORT`), waking the photo service 30 a minute (`DJANGO_RATE_WAKE`). Over the limit, the API answers 429 `throttled` with `Retry-After`. Rates are written like `20/hour` or `120/min`.
- **Limits on what a signed-in person changes (build E80).** Per account, and only for changes (reading is never counted): offers and offer answers 30 an hour (`DJANGO_RATE_OFFERS`), messages 60 an hour (`DJANGO_RATE_MESSAGES`), checkout 20 an hour (`DJANGO_RATE_CHECKOUT`), new bags for sale 20 a day (`DJANGO_RATE_SELL_START`), photos 300 an hour (`DJANGO_RATE_SELL_PHOTOS`), addresses 30 an hour (`DJANGO_RATE_ADDRESSES`). A view opts in with `change_throttle_scope` (`apps/platform/core/throttles.py`).
- **Nobody reaches another person's things (build E80).** `apps/platform/core/tests/test_access_everywhere.py` signs in as a stranger and calls every signed-in API route that takes an id, with every method, using another person's ids: each call must be refused (403 or 404) and nothing may change. A new private route fails that test until it is added to its `OWNED` list (only the owner or the two parties) or its `SHARED` list (with the reason anyone signed in may use it). The same file checks that list pages hold nothing of anyone else's.

### Run a drop

In the admin site, **Drops** > **Add drop**: a number, a name, when it opens to
everyone and when it closes. Under **Lots**, pick listings (draft or live) and give
each a lot number. Confirmed mailing-list members see and buy the lots 24 hours
before it opens. On the drop list, tick it and choose **Email the list about the
selected drops** to send one email to every confirmed member (once per drop).
Then open http://127.0.0.1:8000/api/v1/drops/ and `/api/v1/drops/<number>/`.

### Join the mailing list

With `runserver` running, in a second terminal:

```bash
curl -s -H "Content-Type: application/json" -d '{"email": "you@example.com", "source": "footer"}' \
  http://127.0.0.1:8000/api/v1/mailing-list/
```

The answer is `{"status": "check_your_email"}`. The confirmation email is printed in
the `runserver` terminal. Its links are long, so the terminal shows them broken
over two lines with a `=` at the end of the first: join the two parts and drop the
`=` (a mail app does this for you). Take the part after `/mailing-list/confirm/`
and send it:

```bash
curl -s -H "Content-Type: application/json" -d '{"token": "<the token>"}' \
  http://127.0.0.1:8000/api/v1/mailing-list/confirm/
```

The admin site lists members at `/admin/mailing_list/listmember/` (read-only).

### Publish the legal texts

The terms of service, privacy policy and returns policy start as placeholder drafts.
Nothing is asked of anyone until a text is published.

1. Open **People → Legal texts** in the admin site (superusers for now).
2. Open a draft (such as *Terms of service, version 1 (draft)*), replace the whole
   placeholder with the owners' wording, and **Save**. Leave a blank line between
   paragraphs.
3. Back on the list, tick it and choose **Publish the selected drafts now**. A text
   that still says `[PLACEHOLDER` is refused.

From then on its words never change. To change them, tick it, choose **Make a new
draft version of the selected texts**, edit the copy and publish it: the old version
is retired at that moment, and everyone is asked to accept the new one.

With `runserver` running and the terms published, read them and accept them (log in
first as in [Sign up and log in from the command line](#sign-up-and-log-in-from-the-command-line),
so `cookies.txt` and `TOKEN` exist):

```bash
curl -s http://127.0.0.1:8000/api/v1/legal-documents/terms_of_service/
curl -s -b cookies.txt -H "X-CSRFToken: $TOKEN" -H "Content-Type: application/json" \
  -d '{"document_kind": "terms_of_service", "version": "1"}' \
  http://127.0.0.1:8000/api/v1/me/legal-acceptances/
```

**People → Terms accepted** lists every acceptance with its time and IP address
(read-only).

### Sign up and log in from the command line

The web app does exactly this. Run it in a second terminal while `runserver` is
running (Git Bash on Windows includes `curl`):

```bash
API=http://127.0.0.1:8000

# 1. Get the CSRF cookie. The web app calls this once when it loads.
curl -s -c cookies.txt $API/_allauth/browser/v1/config > /dev/null
TOKEN=$(grep csrftoken cookies.txt | awk '{print $7}')

# 2. Sign up with the email only (build E26). The answer is 200: you are signed in,
#    and a 6-digit code is emailed (printed in the runserver terminal).
curl -s -b cookies.txt -c cookies.txt -H "X-CSRFToken: $TOKEN" \
  -H "Content-Type: application/json" -d '{"email": "you@example.com"}' \
  $API/_allauth/browser/v1/auth/signup

# 3. Enter the code (or skip it: "Verify later"), then create a password:
curl -s -b cookies.txt -c cookies.txt -H "X-CSRFToken: $TOKEN" \
  -H "Content-Type: application/json" -d '{"code": "123456"}' \
  $API/api/v1/me/email/verify/
curl -s -b cookies.txt -c cookies.txt -H "X-CSRFToken: $TOKEN" \
  -H "Content-Type: application/json" -d '{"new_password": "Lagos2026you"}' \
  $API/_allauth/browser/v1/account/password/change

# 4. You are logged in. See your own account:
curl -s -b cookies.txt $API/api/v1/me/
```

Delete `cookies.txt` when you are done. Section [Sign-up and login](#sign-up-and-login-django-allauth)
explains every endpoint.

## Everyday commands

Run these with the virtual environment active, from the project folder.

| Task | Command |
|---|---|
| Start the app | `python manage.py runserver` |
| Start it on another port | `python manage.py runserver 8001` |
| Run every test | `python -m pytest` |
| Run one test file | `python -m pytest apps/inventory/catalog/tests/test_api.py` |
| Run one test | `python -m pytest apps/inventory/catalog/tests/test_api.py::test_brands_are_public_and_match_the_contract` |
| Run tests whose name matches | `python -m pytest -k slug` |
| Run only the tests that failed last time | `python -m pytest --lf` |
| Stop at the first failure, show prints | `python -m pytest -x -s` |
| Tests with coverage | `python -m pytest --cov --cov-report=term-missing` |
| Make migrations after changing a model | `python manage.py makemigrations` |
| Apply migrations | `python manage.py migrate` |
| See which migrations are applied | `python manage.py showmigrations` |
| A Python shell with the app loaded | `python manage.py shell` |
| Start the local database again from empty | Stop `runserver`, delete `db.sqlite3`, then `python manage.py migrate` and `python manage.py createsuperuser` |
| Update packages after a pull | `python -m pip install -r requirements/dev.txt` |
| Delete idempotency keys older than 24 hours | `python manage.py delete_expired_idempotency_keys` (the scheduler runs it from build 09) |

Tests use their own settings (`configurations.settings.test`) and a fresh, empty
database every run. They never touch your `db.sqlite3`.

## How we write code

### Where code goes

Each business area is one app under `apps/`. Inside an app, code is split by job,
and each layer only calls the layers below it:

```
api/views.py      thin: check the input, call one selector or service, return the result
api/serializers.py  the shape of the JSON in and out; no business rules
services.py       every write and every business rule (raises AppError when a rule says no)
selectors.py      every read the API needs (what the public may see, in which order)
models.py         tables, database constraints and simple field checks in clean()
```

Rules:

- No business logic in views, serializers, `save()` or signals. If you are writing
  an `if` about a business rule in a view, it belongs in a service.
- Apps talk to each other only through their services and selectors.
- A rule the database can enforce (unique, check) is also a database constraint,
  so no code path can break it.
- Money is always `Money` (whole cents). Time limits and rates come from `policy`.
- Staff write through services too: the admin's `save_model`, `delete_model`,
  `save_formset` and actions call them.
- Every staff change records an audit event in the same transaction, from the
  service (see [Staff roles and the audit log](#staff-roles-and-the-audit-log)).

### Test-driven development (TDD)

We write the test **before** the code. Every change follows the same loop:

1. **Red.** Write a test that describes one behaviour, run it, and watch it fail.
   A test you have never seen fail proves nothing.
2. **Green.** Write the simplest code that makes it pass. Run the whole suite.
3. **Refactor.** Clean up the code and the test while everything stays green.
4. Repeat for the next behaviour, then the edge cases.

A real example from the catalog:

```python
# 1. Red: apps/inventory/catalog/tests/test_api.py. Fails: there is no /api/v1/brands/ yet.
def test_brands_are_in_alphabetical_order_and_leave_out_retired_ones(client):
    for name in ("Hermès", "Chanel", "Rolex"):
        make_brand(name)
    make_brand("Ancienne Maison", is_active=False)

    rows = client.get("/api/v1/brands/").json()["results"]

    assert [row["slug"] for row in rows] == ["chanel", "hermes", "rolex"]


# 2. Green: the selector decides what the public sees, the view stays thin.
def public_brands():
    return Brand.objects.filter(is_active=True)
```

Write the test so its name reads as a sentence about the behaviour
(`test_a_slug_cannot_change_after_it_is_created`), and lay out its body in three
parts separated by blank lines: set up, act, check.

### Test rules

- Tests live next to the code: `apps/<app>/tests/test_<subject>.py`.
- Make rows with the app's helpers, such as `make_brand()` or `make_protocol()` in
  `apps/inventory/catalog/tests/helpers.py`. They fill in sensible defaults, so a test only
  names what it cares about. Add a helper when you add a model.
- Mark tests that use the database with `pytestmark = pytest.mark.django_db`.
- Outside services (Stripe, the model service, email, couriers) are replaced with
  fakes. Tests never call the internet.
- Every endpoint is tested for: success, not logged in, wrong role, someone else's
  object, invalid input, not found, and the same request twice.
- Think through the edge cases that apply: empty, missing, too long, wrong type,
  non-English text, zero, negative and very large amounts; an illegal status
  change; the same action twice; a deadline exactly on time; two requests at once;
  page boundaries; database constraints.
- Every bug gets a test that fails without the fix.
- Coverage of `apps/` is 100%. A line no test reaches is either untested behaviour
  (write the test) or dead code (delete it).

## Checks to run before you push

These are exactly what CI (`.github/workflows/ci.yml`) and every build script run.
All of them must pass.

CI runs on GitHub at every push to `dev` or `main` and on every pull request, in two
jobs: **Checks and tests (SQLite)** runs everything below, and **Tests (PostgreSQL
18, as in production)** applies the migrations and runs every test again on
PostgreSQL. See the runs at
https://github.com/SamwabLuxury/samwab-luxury-backend/actions.

```bash
python -m ruff check .                                       # lint
python -m ruff format --check .                              # format (run without --check to fix)
python -m mypy                                               # type check
python manage.py check                                       # Django's own checks
python manage.py makemigrations --check --dry-run            # a model change without a migration
python manage.py spectacular --validate --fail-on-warn > /dev/null   # the API description builds
python -m pytest --cov --cov-report=term-missing             # tests and coverage
```

To run the tests on PostgreSQL on your own machine too (optional; needs a PostgreSQL
server you can reach), point `DATABASE_URL` at an empty database:

```bash
DATABASE_URL=postgres://user:password@localhost:5432/samwab python -m pytest
```

Without `DATABASE_URL`, tests use SQLite.

## Git and build scripts

### Branches

The code lives at https://github.com/SamwabLuxury/samwab-luxury-backend.

- `dev`: GitHub's default branch. All work merges here, and CI checks every push.
- `main`: what is deployed. A feature goes to `main` only when it is finished and CI
  is green on `dev`. From build 01, Render deploys `main` automatically, and only
  after CI passes on it.
- `feature/<short-name>`: one branch per task or build, made from `dev`.

Always start from an up-to-date `dev`:

```bash
git checkout dev
git pull
git checkout -b feature/b14-pieces       # one feature per branch
# ... write the test, write the code, run the checks ...
git add .
git commit -m "Build 14: pieces"
git checkout dev
git merge --no-ff feature/b14-pieces -m "Merge build 14: pieces"
git branch -d feature/b14-pieces
git push                                 # then check CI turns green on GitHub
```

To release what is on `dev` (only when CI is green on `dev`):

```bash
git checkout main
git pull
git merge --no-ff dev -m "Release: <what is in it>"
git push                                 # Render deploys main once CI passes
git checkout dev
```

Never commit `.env`, `db.sqlite3` or `.venv`. `.gitignore` already leaves them out.

### Build scripts

The lead engineer receives each build as one script, run from Git Bash:

```bash
cd ~/Desktop/samwab && git checkout dev && git pull && git status --short    # must print nothing
bash ~/Downloads/build_<number>_<name>.sh
```

The script:

1. stops before changing anything if there are uncommitted changes, you are not
   on `dev`, your `dev` is not the same as GitHub's, the venv is missing or not
   Python 3.13, or a file it replaces is not the version it expects;
2. creates `feature/b<number>-<name>` and writes the files;
3. installs packages and runs every check above;
4. applies migrations to your local database only after everything passed;
5. stops with nothing committed, and prints the commit, merge and push commands.
   Run them straight away, before switching branches: uncommitted files follow you
   to the next branch.

On any failure, or `Ctrl+C`, it puts everything back as it found it: the files,
the branch and the database file. The full log is saved in `~/samwab-build-logs/`.

## When something goes wrong

| What you see | Why | Fix |
|---|---|---|
| A build script stops with "Your dev is not the same as GitHub's" | Someone pushed to `dev`, or you have commits not pushed yet | `git pull` (or `git push`), then run the script again |
| `git push` is rejected ("fetch first", "non-fast-forward") | GitHub's `dev` has commits you do not have | `git pull`, then `git push` again |
| A red cross on GitHub's Actions page | A check failed on GitHub | Open the run, open the red job, read the failing step; run the same command on your machine |
| `server does not support SSL, but SSL was required` | The production settings insist on an encrypted database connection, and this database has none (only a local or CI database; Neon is always encrypted) | For a local or CI database only, add `?sslmode=disable` to the end of `DATABASE_URL`; never for Neon |
| Tests pass on your machine but fail in the PostgreSQL job | Something works on SQLite only (row locks, database rules) | Run the tests with `DATABASE_URL` set (see Checks to run before you push), or ask the lead |
| `ModuleNotFoundError: No module named 'django'` | The virtual environment is not active, or packages are not installed | `source .venv/Scripts/activate`, then `python -m pip install -r requirements/dev.txt` |
| No `(.venv)` at the start of the prompt | New terminal window | Activate it again (step 3) |
| `python --version` is not 3.13 | The venv was made with another Python | Delete `.venv`, then repeat steps 3 and 4 with `py -3.13` (Windows) or `python3.13` |
| `pip` installed packages but Django still cannot be found | `pip` belonged to another Python | Always use `python -m pip ...` with the venv active |
| `ImproperlyConfigured: Set the DJANGO_SECRET_KEY environment variable` | No `.env` file, or no key in it | Step 5 |
| `You have unapplied migration(s)` or `no such table` | Someone added a model since your last `migrate` | `python manage.py migrate` |
| `Error: That port is already in use.` | `runserver` is already running somewhere | Stop the other one with `Ctrl+C`, or use `python manage.py runserver 8001` |
| `no such table: django_cache` | The shared cache's table (build E74) is made by a migration you have not run | `python manage.py migrate` |
| The admin login page says the email or password is wrong | Only staff can use the admin; or a typo | `python manage.py createsuperuser` makes a new staff login |
| The admin login page says "Too many tries. Wait 15 minutes" | Five wrong passwords for that email (build E32c) | Wait 15 minutes, or use **Forgot password?** on the same page |
| A staff member logs in and sees "You don't have permission to view or edit anything" | **Staff status** is ticked but they hold no role | Add them to a role group (`catalog_editor`, `intake_staff`) on their user page |
| A role's permissions you changed by hand in the admin are back as before | Role permissions come from code and are set again on every `migrate` | Change `apps/<app>/permissions.py` in a pull request instead |
| `AuditEventIsFinalError` | Code tried to change or delete an audit event | Audit events are never changed. Record a new event instead |
| `TermsAcceptanceIsFinalError` | Code tried to change or delete an acceptance of a legal text | Acceptances are never changed. A new version of the text gets new acceptances |
| Checkout answers 422 `terms_not_accepted` | A legal text in `LEGAL_CHECKOUT_DOCUMENTS` is published and this buyer has not accepted its current version | Accept it (`POST /api/v1/me/legal-acceptances/`), then check out again |
| "This text still has placeholder wording" when publishing | The draft still contains `[PLACEHOLDER` | Replace the whole placeholder with the real wording, save, then publish |
| `400` with `idempotency_key_missing` or `idempotency_key_invalid` | A create request without a good `Idempotency-Key` header | Send a new random key (a UUID) in `Idempotency-Key` |
| `422` with `idempotency_key_reused` | The same key was sent with a different body or to another address | Make a new key for each new action; reuse a key only to retry the same request |
| `409` with `idempotency_key_in_progress` | The first request with that key is still running | Wait a moment and send it again: you will get its answer |
| `NotSupportedError: FOR UPDATE cannot be applied to the nullable side of an outer join` (PostgreSQL only) | A row lock on a query that joins optional related rows | Lock only the main table: `select_for_update(of=("self",))` |
| `403` with `"code": "csrf_failed"` | A request that changes something was sent without the `X-CSRFToken` header | Call `/_allauth/browser/v1/config` first and send the `csrftoken` cookie's value in `X-CSRFToken` |
| The admin sends you to **Set up two-step login** | Every staff account needs two-step login (build 06) | Follow the page: scan the QR code with an authenticator app and type its code (Try it, "Two-step login for staff") |
| `That code is not right` on the admin's code page | The code is old, or the phone's clock is wrong | Type the newest code; turn on automatic date and time on the phone |
| `Too many wrong codes` | Five wrong codes in a row | Wait 15 minutes. The count is shared by every worker (database cache, build E74) |
| A staff member lost the phone and the recovery codes | Nothing else can pass the second step | `python manage.py reset_two_step <email>` (on the live site: Deploying, "One-off commands") |
| `ModuleNotFoundError: No module named 'qrcode'` | Packages from before build 06 | `python -m pip install -r requirements/dev.txt` |
| `400` with `too_many_login_attempts` | 5 wrong passwords for that email, or a login in the first 10 seconds after sign-up | Wait 5 minutes (or 10 seconds after sign-up) |
| Saving a piece says `attributes: ... is a required property` or similar | The attributes break the category's or design's schema | Fix the attributes as the message says, or change the schema in the catalog |
| Saving a category says `Not a valid JSON Schema` | A mistake in `attribute_schema` | Check the schema; the message says which part is wrong |
| No sign-up code arrives | Emails are not sent from your machine | Look in the `runserver` terminal |
| A build script says `You have uncommitted changes` | `git status` shows changed files | Commit them, or ask the lead before discarding anything |
| A build script says a file `is not the version from the last build` | That file was edited by hand | Send that file to the lead engineer; the next script will keep your change |
| Uploading a photo says `Upload a JPEG, PNG or WebP image.` | The file is another format (HEIC from an iPhone, GIF, PDF) or not an image | Export it as JPEG first (on an iPhone: Settings, Camera, Formats, Most Compatible) |
| Uploading a photo says it is too large | Over 20 MB, or more pixels than Pillow's safety limit | Resize it before uploading; 3000 pixels on the long side is plenty |
| `To use another picture, delete this photo and add a new one.` | A saved photo's file is never replaced, so the audit log always matches the file | Tick **Delete** on that row and add the new picture in an empty row |
| A photo's preview is a broken image | The file is missing from `media/` (another machine's database, or a deleted folder) | Delete that photo row and upload it again |
| Publishing a listing says it is not ready | Something on the piece is missing; the message lists every reason | Add a listing photo on the piece page, or put the piece in the vault, then publish again |
| `This piece already has an open listing.` | The piece has a draft or live listing | Open that listing and change its price, or withdraw it first |
| `Consigned pieces are listed by their owners` | Staff can list house stock only for now | Choose a house stock piece |
| A listing is not in `GET /api/v1/listings/` | It is a draft or withdrawn, or its piece was found not authentic | Publish it (admin action); check the piece's verification status |
| `ImproperlyConfigured: Set DJANGO_FIELD_ENCRYPTION_KEYS` (Render deploy) | The live site has no encryption key, or has the local-only one | Add `DJANGO_FIELD_ENCRYPTION_KEYS` in Render (see Deploying), then deploy again |
| `core.E001 ... is not a valid Fernet key` | The key was mistyped, or made some other way | Make one with the Fernet command in "Encrypted columns" |
| `EncryptionKeyError: A stored value cannot be decrypted` | The key that wrote the data is no longer in `DJANGO_FIELD_ENCRYPTION_KEYS` | Put the old key back (after the new one), run `reencrypt_fields`, then remove it |
| `FieldError: 'line1' is encrypted, so it cannot be filtered` | A query filters on an encrypted column | Filter on a plain column (city, country) instead |
| `payments.W001 STRIPE_SECRET_KEY is not set` | No Stripe key in `.env` (a warning; everything else works) | Add the sandbox keys (Try it, "Check the Stripe sandbox keys") |
| `check_payments` says "This is a live key" | `.env` has `sk_live_...` | Use the sandbox key, `sk_test_...` |
| `check_payments` says "The payment service could not complete this" | Wrong or rolled key, or no internet | Copy the secret key again from the sandbox's API keys page |
| `ImproperlyConfigured: Set STRIPE_SECRET_KEY ... and STRIPE_WEBHOOK_SECRET` (Render deploy) | A Stripe value is missing in Render | Add both (see Deploying), then deploy again |
| Stripe shows webhook deliveries failing with 400 | `STRIPE_WEBHOOK_SECRET` is not this endpoint's secret | Reveal the endpoint's secret in Stripe and update it in Render |
| `POST /api/v1/orders/` says `idempotency_key_missing` | No `Idempotency-Key` header | Send a new key (any unique text, such as a UUID) per purchase; reuse it only to retry the same request |
| `listing_unavailable` when buying | The listing is sold or withdrawn, or another buyer's 15-minute hold is running (`reserved_until` in browse) | Wait for the hold to end, or choose another piece |
| `cannot_buy_own_listing` | You are logged in as the seller (the house account) | Log in as a buyer account |
| An order stays `pending_payment` after paying in the sandbox | On your machine Stripe cannot send the webhook | Run `python manage.py reconcile_payments` |
| The app will not start: `core.E002` | `DJANGO_JOBS_SECRET` is too short or has other characters | Make one with `python -c "import secrets; print(secrets.token_urlsafe(32))"`, or leave it empty |
| The jobs address answers 404 | The secret in the address differs from `DJANGO_JOBS_SECRET`, or it is not set | Copy the value from Render again; it must match exactly |
| "Hand to the courier" says the agent's name doesn't match | The person collecting is not the agent the buyer booked | Check the agent's ID; if right, ask the buyer to update her booking on her order, then hand over |
| "Hand to the courier" says a piece is not in the vault | A piece in the order was never put in the vault (custody steps) | Run "Put in the vault" on that piece first (Pieces, "Run several steps…") |
| `listing_held` when withdrawing a listing | A buyer's checkout holds it | Wait up to 15 minutes, or run `python manage.py expire_orders` after the hold ends |
| Stripe's webhook deliveries show 500 | Acting on the event failed; the error is in the admin (Stripe events, `last_error`) | Fix the cause; Stripe retries, and the next delivery is acted on |
| `ModuleNotFoundError: No module named 'apps.core'` (or `apps.orders`, ...) | Code or a branch from before build T1 uses the old paths | Use the new path: `apps.platform.core`, `apps.shop.orders` (see Project structure). Old branches: merge `dev` into them first |
| Old folders such as `apps/core/` still show in VS Code after T1 | Python's `__pycache__` folders stayed behind | The T1 script removes them; if one is left, delete it (it holds no code) |
| `check_photo_storage` says photos are kept on this machine | `.env` has no `CLOUDINARY_URL` | Add it (Try it, "Check the Cloudinary keys") |
| `check_photo_storage` says "Check CLOUDINARY_URL" | Wrong key or secret, or no internet | Copy the API environment variable again from the Cloudinary console, with the secret filled in |
| `ImproperlyConfigured: Set CLOUDINARY_URL` (Render deploy) | `CLOUDINARY_URL` is missing in Render | Add it in Render's Environment, then deploy again |
| Photo previews are broken on your machine | The photos were saved in `media/` before `CLOUDINARY_URL` was set | Delete those photo rows and add them again |
| A test fails only on your machine | Usually an old database or old packages | Re-install packages (step 4); tests never use `db.sqlite3`, so check for local changes with `git status` |

## Project structure

```
apps/                 our code: apps grouped by area; each folder inside a group is one Django app
  platform/           shared building blocks every app uses
    core/             IDs, BaseModel, Money, policy (time limits), errors, state machines,
                      encrypted fields, request IDs, logs, the API basics
      api/            errors.py (the one error format), pagination.py (the one way lists are paged)
    audit/            the audit log: one append-only row for every staff change
    idempotency/      Idempotency-Key handling: a create request sent twice runs once
  users/              people
    accounts/         the User model, sign-up and login (django-allauth), roles and permissions
    addresses/        delivery addresses, with the name, street and phone encrypted
    mailing_list/     the mailing list: join, confirm by email, unsubscribe
    legal/            legal texts (terms, privacy, returns), who accepted which version, consents
  inventory/          what Samwab holds
    catalog/          brands, categories, designs, materials, capture protocols, comparable sales
      models/         one file per subject; import models from apps.inventory.catalog.models
    pieces/           one row per physical object: materials, photos, custody and verification
    passports/        passports of verified pieces, condition reports, restorations
      photos.py       checks an uploaded photo and removes its hidden data before it is saved
      api/serializers.py  the public view of a piece (no serial codes, costs or owners)
  shop/               selling
    listings/         a piece for sale, its price history and the public browse API
    orders/           buying a piece, the 15-minute hold, and what happens when payments change
  money/              money
    payments/         the payment provider interface, Stripe, the webhook, payments and refunds
      providers/      base.py (the interface), stripe.py, fake.py (tests only)
  conftest.py         test setup shared by every app
configurations/       project wiring only
  settings/           base.py plus one file per environment
  urls.py             mounts each app's URLs under /api/v1/
templates/            email wording (allauth)
requirements/         base.txt, dev.txt, prod.txt
.github/workflows/    CI: lint, types, checks and tests on every pull request
```

Groups are only folders: each app keeps its short name (its label: `catalog`,
`orders`), which is what the database, migrations, permissions, admin addresses and
the audit log use, so moving an app between groups changes no data. A new app goes
in the group of its area, with `name = "apps.<group>.<app>"` in its `apps.py`; an app
used by several areas (payments, for instance) gets a group of its own.

A typical app (`apps/inventory/catalog/`) holds `models/` (or `models.py`), `enums.py`,
`exceptions.py`, `selectors.py`, `services.py`, `admin.py`, `api/` (views,
serializers, URLs), `migrations/` and `tests/`. What each layer does is in
[Where code goes](#where-code-goes). Files are added when an app needs them, so
not every app has every file.

Other files at the top of the repository:

| File | What it is |
|---|---|
| `manage.py` | Django's command line: `runserver`, `migrate`, `shell` and so on |
| `pyproject.toml` | Settings for Ruff, mypy, pytest and coverage |
| `.pre-commit-config.yaml` | The checks `pre-commit install` runs before each commit |
| `.env.example` | Every environment variable, with notes. Copy it to `.env` |
| `.editorconfig`, `.gitattributes` | Same indentation and line endings on every editor and computer |
| `templates/` | Our own templates; today the wording of allauth's emails |

## Apps

| App | What it owns |
|---|---|
| `accounts` | Users. People log in with their email; there is no username. Roles are Django groups, and each staff role's admin permissions are set from code. Two-step login (allauth.mfa): required for staff before any admin page. |
| `idempotency` | The `Idempotency-Key` header (`idempotency_keys`): a create request sent twice does its work once, and the retry gets the first answer. Views use it with `@idempotent`. |
| `audit` | The audit log (`audit_events`): who changed what, when and from where. Rows are only ever added. Other apps write to it from their services. |
| `catalog` | What can be sold: brands, categories, named designs (such as the Kelly 28) and materials; the capture protocols staff follow for each category or design; comparable sales for fair prices. Staff run it in the admin site; the API only reads it. |
| `orders` | Orders: a buyer buying one listed piece, paid in full; the 15-minute checkout hold, cancelling, and acting on what the payment provider confirms. |
| `payments` | The only app that talks to a payment provider. Stripe today, behind an interface so another provider can be added; Stripe webhooks are checked and stored here. |
| `addresses` | Delivery addresses a person keeps on their account. The name, street lines and phone are encrypted in the database. |
| `mailing_list` | The mailing list ("Join the list"): members confirmed by email, early access to drops. |
| `legal` | Legal texts in numbered versions (terms of service, privacy policy, returns policy and more), written and published by staff in the admin; who accepted which version, when and from where (append-only); consents to marketing and to photos used for model training. |
| `listings` | Listings: a piece offered for sale at an asking price, with its price history. Staff list house stock in the admin site; buyers browse live listings through the public API. |
| `pieces` | Pieces: one row per physical object Samwab holds, sells or has checked, with its materials, its photos, its custody status (where it is) and its verification status (is it authentic). Staff register pieces in the admin site. |
| `passports` | Passports: a verified piece's public record, with a number printed on the card and an unguessable code for the QR link; condition reports (grade, summary, flaws with their photos) and restorations. Verifying a piece issues its passport. |
| `core` | Shared building blocks: IDs, `BaseModel`, `Money`, policy values, errors, paging, request IDs, the API description and the health endpoint. |
| `submissions` | The sell flow (build E38): a bag a seller wants to sell (`sell_submissions`) and her photos, one per slot of the capture protocol (`submission_photos`), up to the check. |
| `ml` | The link to the photo service (`SamwabLuxuryAI`, build E38): every job sent to it and its answer (`ml_runs`), the model versions that answered (`ml_model_versions`), the signed webhook and the job that resends stuck runs. Django decides; the service only computes. |

## Shared building blocks

Every app uses these, so learn them first. They live in `apps/platform/core`.

| Use | Import | Rule |
|---|---|---|
| A new model | `from apps.platform.core.models import BaseModel` | Every model extends `BaseModel`. It adds `id`, `created_at` and `updated_at`. |
| A new ID | `from apps.platform.core.ids import new_uuid` | IDs are UUID version 7: they sort by creation time and cannot be guessed. |
| An amount of money | `from apps.platform.core.money import Money` | Money is whole cents plus a currency. Never use floats or decimals. |
| A time limit or default rate | `from apps.platform.core import policy` | Read the value from `policy`. Never type the number into your own code. |
| A business rule that says no | `from apps.platform.core.exceptions import AppError` | Services raise `AppError` (or `NotFoundError`, `PermissionDeniedError`, `ConflictError`). They never build an HTTP response. |
| A secret column (an address, a phone number) | `from apps.platform.core.fields import EncryptedTextField` | Name its column `<name>_enc` (`db_column`). It is encrypted in the database and read back as plain text; it cannot be filtered or sorted on (only `__isnull`). Keys: `DJANGO_FIELD_ENCRYPTION_KEYS` (see "Encrypted columns"). |
| A status that changes | `from apps.platform.core.state_machine import StateMachine` | One table of allowed moves per status, next to its model (see `apps/inventory/pieces/state.py`). Services call `MACHINE.check(current, target)` before changing it; a refused move is 409 `illegal_transition`. |
| Rules for flexible JSON data | `from apps.platform.core.json_schema import attribute_errors, schema_errors` | Categories and designs describe piece attributes as JSON Schema (draft 2020-12). `schema_errors` checks a schema; `attribute_errors` lists every problem in some data, with where it is. |
| A list in another order | `from apps.platform.core.api.pagination import ordered_by` | `pagination_class = ordered_by("slug")`. The first field must be unique per row (see Lists and paging). |
| A change made by staff | `from apps.platform.audit import services as audit` | In the service, inside its transaction: `before = audit.snapshot(row)`, make the change, then `audit.record_saved(row, before=before, by=staff)`. For other actions, `audit.record("retired", row, by=staff, changes=...)`. |
| A create endpoint (order, bid, listing, refund, payout) | `from apps.platform.idempotency.api import idempotent` | Put `@idempotent` on the view's `post`. It requires the `Idempotency-Key` header, replays the first answer on a retry and adds the header to the API description. |
| A new staff screen | `apps/<app>/permissions.py` | Say which roles may `add`, `change`, `delete` or `view` each model, and connect it in the app's `ready()` (see `apps/inventory/catalog/apps.py`). |

```python
from apps.platform.core.money import Money

price = Money(100_000)  # $1,000.00
commission = price.share(2_500)  # 25% -> Money(25_000)
owner_share = price - commission  # Money(75_000)
deposit, rest = price.split([1, 1])  # two parts that add up to the price
```

`Money` refuses negative amounts, floats and mixed currencies, so those mistakes
fail at once and never reach the database.

## API

| Method and path | Purpose | Login needed |
|---|---|---|
| `GET /api/v1/health/` | Says the API is running | No |
| `GET /api/v1/me/` | The logged-in user: profile, roles and onboarding steps | Yes |
| `PATCH /api/v1/me/` | Change her names, country, locale or timezone | Yes |
| `GET /api/v1/brands/` | Active brands, A to Z | No |
| `GET /api/v1/categories/` | Active categories in menu order | No |
| `GET /api/v1/product-models/` | Active named designs. Filters: `?brand=<slug>&category=<slug>` | No |
| `GET /api/v1/me/addresses/` | My delivery addresses, newest first | Yes |
| `POST /api/v1/me/addresses/` | Add a delivery address | Yes |
| `GET /api/v1/orders/` | My orders (`?role=seller` for my sales, `?status=`) | Yes |
| `POST /api/v1/orders/` | Buy a piece (needs an `Idempotency-Key` header) | Yes |
| `GET /api/v1/orders/{id}/` | One of my orders | Yes |
| `POST /api/v1/orders/{id}/cancel/` | Cancel before paying | Yes |
| `POST /webhooks/stripe/` | Stripe sends payment events here (checked by signature) | No (Stripe's signature) |
| `GET /api/v1/listings/` | Live listings, newest first, with `count`. Filters: `q`, `brand`, `category`, `condition_min`, `price_max`, `featured`, `new_this_week` | No |
| `GET /api/v1/listings/facets/` | The total and a count per house and per category, for the same filters | No |
| `GET /api/v1/listings/{id}/` | One live listing with its price explainer, or a sold one (`status: "sold"`, `sold_at`) | No |
| `GET /api/v1/me/saved/` | My saved pieces still for sale, most recently saved first | Yes |
| `PUT /api/v1/me/saved/{listing_id}/` | Save a piece for later (again: no change) | Yes |
| `DELETE /api/v1/me/saved/{listing_id}/` | Remove a saved piece (always 204) | Yes |
| `POST /api/v1/mailing-list/` | Join the mailing list (sends a confirmation email; always 202) | No |
| `POST /api/v1/mailing-list/confirm/` | Confirm with the token from the email | No |
| `POST /api/v1/mailing-list/unsubscribe/` | Leave the list with the token from any list email | No |
| `GET /api/v1/drops/` | Running and coming drops, soonest first, with their `phase` and `sold_count`; `?phase=closed` for past drops | No |
| `GET /api/v1/drops/{number}/` | A drop's page and the lots the viewer may see now, for sale or sold (a closed drop's recap) | No (log in for early access) |
| `GET /api/v1/delivery-choices/` | The delivery choices checkout accepts now, with their words (build E37) | No |
| `GET /api/v1/docs/` | A page to browse and try every endpoint | No |
| `GET /api/v1/schema/` | The OpenAPI file. Import it into Postman. Add `?format=json` for JSON | No |

Every endpoint needs a logged-in user unless the table says otherwise.

**Cache headers (build E37).** Answers that are the same for everyone say how long a
browser or a shared cache may keep them (`apps/platform/core/api/caching.py`):
listings, facets and drops `public, max-age=30`; brands, categories, designs and
delivery choices `max-age=300`; a passport `max-age=60`; each with
`stale-while-revalidate` for twice as long. Answers that depend on who asks (one
listing, a drop's page, the legal texts) say `private, no-cache`. Errors, other
methods and anything setting a cookie are never marked public. A view whose answer
is the same for everyone uses `PublicCache` and reads no session
(`authentication_classes = ()`).

The docs and the OpenAPI file are built from the code, so they are always current.

### Users

- Everyone is a `User` (`apps/users/accounts/models.py`): buyers, owners, dealers and staff.
- People log in with their email address. Emails are stored in lowercase, so
  `Ada@Example.com` and `ada@example.com` are the same account.
- One account per person. Every account can buy, so there is no buyer role.
- Other roles are Django groups with these names: `owner`, `dealer`, `intake_staff`,
  `reviewer`, `catalog_editor`, `partner`, `support`, `finance`, `admin`
  (`apps/users/accounts/roles.py`). `owner` is added when Stripe enables her payouts,
  `dealer` when an admin approves her application, and staff roles by an admin in
  the admin site. Sign-up never grants a role.
- `signup_intent` records which sign-up page she used (`buyer`, `owner` or `dealer`).
  It only decides which onboarding she sees.
- Always get the model with `get_user_model()` or `settings.AUTH_USER_MODEL`, and
  create users with `User.objects.create_user(email, password)`.

### Sign-up and login (django-allauth)

Sign-up, login, logout, email codes and password reset are django-allauth's
headless API under `/_allauth/browser/v1/`. These endpoints use allauth's own
response and error format, not ours. allauth describes them at
http://127.0.0.1:8000/_allauth/openapi.html.

| Method and path | Purpose |
|---|---|
| `GET /_allauth/browser/v1/config` | Call once when the web app loads. It sets the `csrftoken` cookie |
| `POST /_allauth/browser/v1/auth/signup` | Step 1 (build E26): `{"email", "intent", "terms_accepted"}`, no password. Answers 200: she is signed in and a 6-digit code is emailed. `intent` is `buyer` (default), `owner` or `dealer`. `terms_accepted: true`: by creating the account she agrees to the terms and privacy policy in force (see [Legal texts](#legal-texts)) |
| `POST /api/v1/me/email/verify/` | Step 2: `{"code": "123456"}`. Ours, not allauth's (below). Answers her `/me` with `email_verified: true` |
| `POST /api/v1/me/email/send-code/` | "Send a new code" / "Verify now": 202 `{"sent_to", "resend_after_seconds": 60}` |
| `POST /_allauth/browser/v1/account/password/change` | Step 3, "Create a password": `{"new_password"}` (no current password the first time; later both) |
| `POST /_allauth/browser/v1/auth/login` | `{"email", "password"}` |
| `GET /_allauth/browser/v1/auth/session` | Is she signed in? |
| `DELETE /_allauth/browser/v1/auth/session` | Sign out |
| `POST /_allauth/browser/v1/auth/password/request` | `{"email"}`: sends a 6-digit reset code (the answer never says whether the account exists) |
| `POST /_allauth/browser/v1/auth/password/reset` | `{"key", "password"}`: sets the new password; she is signed in, her other devices are signed out |

How the web app uses them (the Figma screens 05 Sign up, 05 Sign in, 05 Forgot
password; build E26):

1. Every request that changes something sends the `X-CSRFToken` header with the
   value of the `csrftoken` cookie. Without it the answer is 403 `csrf_failed`.
2. **Sign up:** email → she is signed in → the code (now, or "Verify later") →
   create a password. `GET /api/v1/me/` has `email_verified`: false shows "Your email
   isn't verified yet" and My Vault's code card. **Checkout waits for a verified email**
   (422 `email_not_verified`).
3. **Email codes are ours** (`apps/users/accounts/email_codes.py`): allauth sends codes
   only when verifying is required before sign-in, and the screens let her verify
   later. 6 digits, stored hashed, 15 minutes, 3 tries, a new code ends the old one,
   one a minute and 5 an hour. Errors: 422 `incorrect_code`, 422 `code_expired`, 429
   `code_too_soon` (seconds to wait in `detail`), 429 `too_many_codes`, 409
   `email_already_verified`.
4. **Every message is the screens' wording**, in `errors[].message` (allauth) or
   `detail` (ours): show it as it is. As the screens show (the lead's choice, 1 Dec),
   sign-up says "There's already a Samwab account with this email" (`email_taken`)
   and sign-in says "There's no Samwab account for …" (`no_account`, on `email`); the
   reset never says whether an account exists. allauth's wordless 409 (a reset code
   that ran out) and 429 (too fast) get words too (`AuthWordsMiddleware`).
5. **Password rules** (`apps/users/accounts/passwords.py`): at least 8 characters, a
   letter and a number, not like the email, not one people guess first.
6. After 5 wrong passwords for one email, or 10 failed sign-ins from one place in a
   minute (unknown emails count), sign-in is refused for a while
   (`too_many_login_attempts`).
7. While a code is waiting, allauth's `GET /_allauth/browser/v1/account/email` may
   list the address twice; use `email_verified` on `/me` instead.

**Account emails (build E32a)** are ours, not the sign-in library's: plain text and
HTML in the order emails' colours, in `templates/account/email/` (`base_message.txt`,
`base_message.html`, `code_block.html`, then one `_subject.txt`, `_message.txt` and
`_message.html` per email). Those that can go out: the sign-up code ("Your Samwab
sign-up code"), the password reset code ("Your Samwab password reset code"), "No
Samwab account for this email" (a reset for an unknown address) and "You already have
a Samwab account". `AccountAdapter.send_mail` gives every one `site_url` and
`site_name` (from `DJANGO_FRONTEND_URL`), `company` and `support_email`; the templates
never use allauth's `current_site`, which through the site's forwarding is the Render
address. `ACCOUNT_EMAIL_SUBJECT_PREFIX` is empty: each subject is written in full. A
test fails if a server address ever appears in an account email.

**Every email in one design (build E32b)**, from Figma "11 · Emails + WhatsApp": the
S monogram and SAMWAB wordmark, the piece's photo (when it has a Cloudinary link), a
small gold label, a serif heading, a line or two, a dark button, label and value rows,
and a sand footer with the logo, "Track an order" (plus "Returns" and "Concierge on
WhatsApp" once `DJANGO_RETURNS_PAGE_URL` and `DJANGO_CONCIERGE_WHATSAPP_URL` are set)
and "Passports only open on samwabluxury.com…". Each email also has an inbox preview
line. The frame is `templates/emails/base.html` and `base.txt`; the helpers are in
`apps/platform/core/emails.py` (`site_context`, `photo_url`, `render`, `compose`).
It is used by: order confirmed ("Book your courier"), on its way, the mailing list
confirmation, the drop announcement, and the account emails above. List emails also
carry `List-Unsubscribe` and `List-Unsubscribe-Post: List-Unsubscribe=One-Click`
headers (Gmail and Yahoo require them of bulk senders); the mail app POSTs to
`/api/v1/mailing-list/one-click/<token>/`, which unsubscribes without a sign-in and
is left out of the API schema. Figma's emails for "buyer to verify", "return
started", "claim received" and "refund sent" come with the builds that send them.

**Two-step login** (allauth.mfa, build 06): an authenticator app's 6-digit code, or
one of 10 one-time 8-digit recovery codes, after the password. Passkeys are off.
Anyone may turn it on; staff must (the admin asks for it, see Try it).

| Method and path | Purpose |
|---|---|
| `POST /_allauth/browser/v1/auth/2fa/authenticate` | `{"code"}`: the second step, when login answered 401 with the `mfa_authenticate` flow pending |
| `GET /_allauth/browser/v1/account/authenticators` | Her authenticators (`totp`, `recovery_codes`) |
| `GET`, `POST`, `DELETE /_allauth/browser/v1/account/authenticators/totp` | Start, confirm (`{"code"}`) or remove the authenticator app. Needs a recent password (reauthenticate) |
| `GET`, `POST /_allauth/browser/v1/account/authenticators/recovery-codes` | See or renew the recovery codes |

With two-step login on, `POST /auth/login` answers 401 with the `mfa_authenticate`
flow pending until the code is sent. `mfa_enabled` on `GET /api/v1/me/` says whether
she has an authenticator app. The app's key is stored encrypted with
`DJANGO_FIELD_ENCRYPTION_KEYS` (`apps/users/accounts/mfa_adapter.py`).

`next_steps` values: `accept_terms`, `identity_check`, `payout_account`,
`dealer_application`, `await_dealer_decision`. Until the builds that record terms,
ID checks, payout accounts and dealer applications are done, every step of the
onboarding she chose is listed until the matching role is granted.

### Catalog

The store's menus and filters read three public lists. They need no login.

- `GET /api/v1/brands/`: `id`, `name`, `slug`, A to Z by slug.
- `GET /api/v1/categories/`: `id`, `parent_id`, `name`, `slug`, `attribute_schema`.
  Lowest `sort_order` first, then by slug. `parent_id` puts a category under
  another one, so the web app builds the menu tree itself.
- `GET /api/v1/product-models/`: `id`, `brand_id`, `category_id`, `name`, `slug`,
  `era_from`, `era_to`, by slug. `?brand=hermes&category=bags` filters by slugs.
  An unknown slug gives an empty list; a badly formed one (`?brand=Hermès!`) gives
  400 `validation_error`.

Only active rows are shown. A design is hidden when it, its brand or its category
is retired.

Staff run the catalog in the admin site (`/admin/catalog/`):

- They add, rename, reorder (the `sort_order` column in the category list) and
  retire rows. Brands, categories and designs are retired, never deleted, so the
  pieces and history that point at them stay. A material added by mistake can be
  deleted.
- A slug is filled in from the name when the row is created and never changes
  afterwards, because the web app's links use it.
- The admin checks the rules before saving: a category cannot sit under its own
  children, `attribute_schema` is a JSON object, `flaw_types` is a list of codes
  such as `["pilling", "missing_stone"]`, an HS code is 6 to 10 digits, and a
  design's years run from 1800 to next year, first year before last.
- **Photo checklists** (capture protocols, `/admin/catalog/captureprotocol/`) list the photos and
  readings staff take of a piece, in order: for example a macro photo of the heat
  stamp, or a scale reading. A protocol is a category's default, or belongs to one
  design. Staff add a protocol (it starts as a draft, numbered v1, v2 and so on), add
  its shots, then use the "Activate" action. Activating retires the version it
  replaces. An active protocol's shots are locked, because evidence taken under it
  must keep matching it: to change it, use "Make a new draft version", which copies
  the shots. Only drafts can be deleted. A photo uses a phone, macro lens, microscope
  or loupe; a reading uses an XRF analyser, diamond tester or scale. In code,
  `selectors.active_protocol_for(category=..., product_model=...)` gives the
  protocol that applies: the design's own if it has one, otherwise the category's.
- **Past sales** (comparable sales, `/admin/catalog/comparablesale/`) record what
  similar pieces sold for. Staff type US dollars; the table keeps whole US cents
  (convert other currencies on the sale date).
  The design, when given, must match the brand and category. The grade is one of
  the five piece grades (New, Excellent, Very good, Good, Fair) or empty; only a
  graded sale can appear in a listing's price explainer (Listings, below), which
  compares the same design at the same grade. They also feed the low-bid check in a
  later build.
- `attribute_schema` on a category or design must be a valid JSON Schema
  (draft 2020-12), because every piece in it is checked against it. For example, a
  category for bags could require a width:
  `{"type": "object", "properties": {"width_cm": {"type": "number", "minimum": 1}}, "required": ["width_cm"]}`.
- A category records the staff member who last changed it (`updated_by`). Every
  change becomes an audit event in build 07, and the `catalog_editor` role gets
  its permissions there too. Until then, only superusers can use these screens.

### Pieces

A piece is one physical object. Staff register pieces in the admin site
(`/admin/pieces/piece/`); there is no public piece endpoint yet (browse and
listings add it).

- **Where it came from.** `source` is `house_stock` (Samwab owns it: the owner must
  be a house account, a user with `is_house_account` ticked) or `consigned` (an
  owner sells it through Samwab: the owner must be a person, not a house account).
  Only house stock has an `acquisition_cost_minor`.
- **What it is.** Brand, category and, when known, the design (product model).
  The design must belong to that brand and category. A blank department is taken
  from the design, and a blank HS code from the category.
- **Attributes** (measurements, metal, hardware) are JSON, checked against the
  category's schema and the design's schema. Every problem is listed with where it
  is, such as `width_cm: 0 is less than the minimum of 1`.
- **Measurements** (build E37): five boxes on the piece page, **Length**, **Height**,
  **Depth**, **Handle drop** and **Strap drop**, in cm (0.1 to 500, one decimal).
  Each writes one attribute (`length_cm`, `height_cm`, `depth_cm`, `handle_drop_cm`,
  `strap_drop_cm`), the keys the shop's size guide reads; an empty box removes its
  key, and the boxes win over the same key typed in the JSON. The lot record shows
  them as "Height 22 cm". The photo's **name** and **note** (build E7) are the
  title and words under each photo in the shop's "Look closer" viewer.
- **Materials** are added in the list at the bottom of the piece page. A material
  that a piece uses can no longer be deleted.
- `serial_or_date_code` is for staff only and will never be shown to the public.
- Pieces are never deleted.
- **Photos** are added in the Photos list on the piece page (JPEG, PNG or WebP, up
  to 20 MB). Each one is checked and cleaned before it is saved: it is turned
  upright, its hidden data (where and when it was taken, the camera) is removed,
  and it is stored under a new name in `pieces/<piece id>/` (on Cloudinary, see
  "Photo storage"). A saved photo's
  picture is never replaced: delete it and add a new one. Its kind and order can
  change. New photos go last. A piece with photos cannot be deleted.

Two statuses, shown in the admin but never edited there:

| Status | Values | Moves |
|---|---|---|
| `custody_status` (where it is) | `with_owner`, `in_transit`, `at_intake`, `in_vault`, `with_buyer` | `with_owner` → `in_transit` → `at_intake` → `in_vault` → `in_transit` → `with_buyer` |
| `verification_status` (is it authentic) | `unverified`, `verified`, `not_authentic` | `unverified` → `verified` or `not_authentic`, decided once |

The moves are in `apps/inventory/pieces/state.py`, and only `services.move_custody` and
`services.set_verification` change a status. They lock the row and read the status
from the database first, so two people acting at once cannot skip a step. Custody
events (build 16), the ownership ledger (build 17) and authentication checks
(build 28) will call them. Returns and moves between vaults add their moves when
their rules are settled.

### Addresses

A person's own delivery addresses. Login is required; each person sees only their own.

- `GET /api/v1/me/addresses/`: newest first, paged with `cursor`.
- `POST /api/v1/me/addresses/`: `recipient_name` (up to 160 characters), `line1`
  (200) and `city` are required, with `country` (two letters; `ng` becomes `NG`).
  Optional: `label` (such as Home, 40), `line2` (200), `region`, `postal_code`,
  `phone` (digits, spaces and `+ ( ) -`), `is_default`. Answers 201 with the address.
  An empty `line2` or `phone` comes back as `null`.
- The first address becomes the default. Sending `"is_default": true` makes the new
  one the default and the old one not; each person has at most one (the database
  enforces it).
- At most 20 addresses per account: the 21st is 422 `address_limit_reached`.
- Bad fields are 400 `validation_error` naming each field.

Changing and removing an address (build E33):

- `PATCH /api/v1/me/addresses/{id}/`: send only what changes; answers the address.
  `"is_default": true` makes it the default instead of the old one;
  `"is_default": false` on the default is 422 `default_address_needed` (choose
  another address as the default instead).
- `DELETE /api/v1/me/addresses/{id}/`: 204. If it was the default, her newest other
  address becomes the default.
- Someone else's address is 404. Orders keep their own copy of the address, so past
  orders never change.

### Encrypted columns

The recipient's name, the street lines and the phone are stored encrypted
(columns ending `_enc`, decision D5); city, region, postal code and country stay
plain, because delivery and tax rules read them. In code they read as plain text.
They never appear in the audit log, and `str(address)` shows only the label and city.

- Encryption is Fernet from the `cryptography` package, with keys in
  `DJANGO_FIELD_ENCRYPTION_KEYS` (comma separated), separate from `SECRET_KEY`.
  The **first** key encrypts; **every** key decrypts.
- Make a key:
  `python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"`
- On your machine no key is needed: without one, a public local-only key is used.
  Production refuses to start without its own key, or with the local one.
- **Losing every key loses the addresses.** Keep the live key in a password manager
  as well as in Render.
- **To change keys:** put the new key first (`new,old`), deploy, run
  `python manage.py reencrypt_fields` (Render's Shell), then remove the old key.
- `manage.py check` reports a missing or malformed key as `core.E001`.
- Encrypted columns cannot be filtered, searched or sorted on; Django raises
  `FieldError`. Only `__isnull` works.

### Mailing list

"Join the list" (build E12). List members will see each drop 24 hours early
(drops come in the next build). Table `mailing_list_members`, one row per address.

- `POST /api/v1/mailing-list/` with `email` (and optional `source`, such as
  `footer`). No login. Sends an email with two links; the address is on the list
  only after the confirmation link is used (double opt-in). The answer is always
  202 `{"status": "check_your_email"}`, whatever the address's state, so nobody can
  use it to see who is on the list. An address already confirmed gets no email;
  at most one confirmation every 10 minutes per address. If the email cannot be
  sent, the answer is the same, the error is logged, and the next try sends again.
- The links open the web app's pages, `MAILING_LIST_CONFIRM_URL` and
  `MAILING_LIST_UNSUBSCRIBE_URL` (`{FRONTEND_URL}/mailing-list/confirm/<token>` and
  `.../unsubscribe/<token>`). The page sends the token to
  `POST /api/v1/mailing-list/confirm/` or `.../unsubscribe/` and gets
  `{"email", "status"}`. A confirmation link works for `MAILING_LIST_CONFIRM_DAYS`
  (7) days; an unsubscribe link works for good. Bad, expired or wrong-kind links,
  and a confirmation link used after unsubscribing, are 400 `invalid_link`.
- Tokens are signed with `SECRET_KEY` (Django's `signing`, a different salt for each
  kind), so none is stored. Changing `SECRET_KEY` makes every emailed link invalid.
- `confirmed_at` records the consent; rows are kept after unsubscribing.
  The admin list is read-only: people join and leave only through the emails.
- On the live site, emails still go to the Render log (`DJANGO_EMAIL_TO_LOGS`)
  until the Resend build.

### Passports

Build 15, app `apps/inventory/passports`. Tables `passports`, `condition_reports` and
`restorations` as in the data model (`condition_reports.model_version_id` waits for
the model builds; `supporting_documents`, the scans of brand cards and lab reports,
waits for private file storage).

- **Issued by verifying.** `passports.services.verify(piece)` records the check result
  (`pieces.services.set_verification`) and issues the passport in one transaction, so
  only verified pieces have one. Admin actions on the piece list: **Verified
  authentic: issue the passport** and **Not authentic**, for people with
  `passports.verify_passport` (the `reviewer` role and superusers). A result is
  recorded once.
- **Number and code.** `passport_number` counts up from 1 (the next number after the
  highest; two at once: the unique index refuses one, which takes the number after).
  `printed_number` is how the card shows it: at least six digits, the last two set
  apart (`0042 17`). `public_code` is 10 characters from `23456789ABCDEFGHJKLMNPQRSTUVWXYZ`
  (no 0/O or 1/I), found in any letter case. `is_public` hides a passport.
- **Condition reports:** grade, summary and `flaws`, a list of
  `{type, severity, where, note, photo_id}`. `type` is from the category's
  `flaw_types` (any lowercase code when it lists none); `severity` minor, moderate or
  major; `where` up to 80 characters; `note` up to 300; `photo_id` one of the piece's
  own photos. The newest report sets the piece's `condition_grade`. Never changed or
  deleted. Staff type flaws one per line: `type | severity | where | note`.
- **Restorations:** description, who, when and cost (dollars in the admin; never
  public).
- `GET /api/v1/passports/{public_code}/` (no login, no cookies): `passport_number`,
  `printed_number`, `public_code`, `issued_at`, `piece` (the public piece, as in
  listings), `owner_display` ("Samwab" for house stock, else first name and initial,
  or "Private owner"), `condition_reports` (newest first, each flaw with its photo),
  `restorations` (no cost), and `ownership_history` and `certificates`, empty until
  builds 17 and 29. 404 for an unknown code, a hidden passport or a piece not
  verified.
- Listings and orders: the public piece gains `passport_code` and `passport_number`
  (null without a public passport), with no extra query.
- Roles: `reviewer` verifies (and views pieces); `intake_staff` add condition reports,
  add and change restorations, and may hide a passport.

### Legal texts

Build 11, app `apps/users/legal`. Tables `legal_documents`, `terms_acceptances` and
`consents`, as in the data model, except that the exact words are kept in the
`body` column (with their SHA-256) instead of behind a storage key.

- **Kinds:** `terms_of_service`, `privacy_policy`, `returns_policy`,
  `authentication_policy`, `consignment_agreement`, `storage_terms`,
  `buyer_authentication_form`. Each has numbered versions (`version`, unique per kind).
- **States, from two dates:** a draft has no `effective_at`; publishing sets it and
  retires the version in force (`retired_at`), so one version per kind is in force at
  most (database constraint); a kind also has one draft at most. Only drafts can be
  edited or deleted; a draft still containing `[PLACEHOLDER` cannot be published.
  Every change is audited (the words by their SHA-256). The three placeholder drafts
  come from migration `legal.0003`.
- **Nothing is required until a text is published.** Then:
  - `next_steps` on `GET /api/v1/me/` includes `accept_terms` while a text in
    `LEGAL_SIGNUP_DOCUMENTS` (terms of service, privacy policy) is not accepted at
    its current version; for an owner, also until she accepts the consignment
    agreement in force.
  - `POST /api/v1/orders/` answers 422 `terms_not_accepted` while a text in
    `LEGAL_CHECKOUT_DOCUMENTS` (terms of service, returns policy) is not accepted,
    before anything is saved. Both lists are in `configurations/settings/base.py`.
- `GET /api/v1/legal-documents/` (no login): the texts in force, without their words;
  `accepted` is `true`/`false` for a logged-in reader, `null` otherwise.
  `GET /api/v1/legal-documents/{kind}/`: one text with its `body`; 404 while that kind
  has nothing in force.
- `POST /api/v1/me/legal-acceptances/` (the contract): `document_kind`, `version`,
  optional `signed_name` and `order_id`. 201 with the record; accepting again answers
  with the first record. Only the version in force: 409 `legal_document_not_current`
  for an older, draft or unknown one. The consignment agreement and the buyer
  authentication form need `signed_name` (422 `signed_name_required`); the buyer
  authentication form is per order (`order_id` of one of her orders, 422
  `order_required`; other texts 422 `order_not_needed`).
- Acceptances are **append-only** like the audit log: Django refuses to change or
  delete one (`TermsAcceptanceIsFinalError`), and on PostgreSQL a trigger refuses it
  too (migration `legal.0002`). They record the IP address (`REMOTE_ADDR`, so on
  Render the proxy's until builds 42 and 44 decide which forwarded address to trust;
  `0.0.0.0` when unknown) and the browser (`User-Agent`, first 500 characters).
- **Consents:** `GET /api/v1/me/consents/` lists `marketing` and `training_images`,
  each `granted` or not; `PUT /api/v1/me/consents/{kind}/` gives one (recorded under
  the privacy policy in force; 409 `privacy_policy_not_published` until there is one),
  `DELETE` takes it back (always 204). Taking back fills `withdrawn_at`; giving again
  adds a new row, so the history stays.
- Admin (**People**): Legal texts (superusers; actions Publish, Retire, Make a new
  draft version), Terms accepted and Consents (read-only).

### Payments

All payment calls go through **one interface**, `apps/money/payments/providers/base.py`
(`PaymentProvider`): `create_payment`, `get_payment`, `cancel_payment` and
`read_webhook`. Orders never import Stripe. Another provider (Paystack, say) is one
new class beside `stripe.py` and a value of `DJANGO_PAYMENT_PROVIDER`.

- **Stripe** (`providers/stripe.py`, package `stripe` 17.1.0, Stripe API version
  `2026-11-18`): payments are PaymentIntents with automatic payment methods. The
  web app confirms them in the browser with Stripe Elements and the payment's
  `client_secret`. Every create sends our idempotency key, so a retry never
  charges twice. A Stripe failure becomes 502 `payment_provider_error`; Stripe's
  own message is logged with its request id, never shown.
- **Fake** (`providers/fake.py`): payments in memory. Tests use it
  (`DJANGO_PAYMENT_PROVIDER=fake` in the test settings), so tests never call Stripe.
- `python manage.py check_payments`: a $1.00 test payment, then cancelled. Refuses
  live keys.
- `manage.py check` warns `payments.W001` while a Stripe key is missing.

**Webhook** `POST /webhooks/stripe/` (no login, no CSRF token): the
`Stripe-Signature` header is checked against the raw body with
`STRIPE_WEBHOOK_SECRET` (Stripe's library; signatures older than 5 minutes are
refused). A good event is stored once in `stripe_events` by its id (`evt_...`), so
a repeated delivery changes nothing, and the answer is 200 `{"received": true}` at
once. A failed check is 400 `webhook_signature_invalid` and stores nothing.
Events are only stored for now; orders (build E5) act on them. Superusers can read
them in the admin site (Stripe events).

### Photo storage

Photos are stored through Django's storage layer, so models and services never
name the storage. `apps/platform/core/storage.py` (`CloudinaryStorage`, with the
official `cloudinary` package) sends them to Cloudinary when `CLOUDINARY_URL` is
set; without it (tests, or your machine if you choose) they go to `media/`.

- A stored name `pieces/<piece id>/<uuid>.jpg` becomes the Cloudinary public ID
  `<folder>/pieces/<piece id>/<uuid>` (Cloudinary keeps image IDs without the
  extension), and its link is
  `https://res.cloudinary.com/<cloud>/image/upload/v1/<folder>/pieces/<piece id>/<uuid>.jpg`.
  Links are public (buyers see the photos) and built without calling Cloudinary.
- Uploads never overwrite (`overwrite=False`); deletes also clear Cloudinary's CDN copy.
- Cloudinary refusing or unreachable: staff see "A photo could not be saved because
  photo storage did not answer" and the piece is saved without that photo. A
  deleted photo is removed from the list even if Cloudinary is down (the leftover
  file is only logged).
- `python manage.py check_photo_storage` proves the keys work.
- Folders: `samwab/local` (your machine) and `samwab/live` (the live site), so test
  uploads never mix with real ones (`DJANGO_PHOTO_FOLDER` to change).
- **Sizes** (build E7): the API sends every photo as `sizes.thumb`, `sizes.medium`
  and `sizes.zoom`, smaller copies that fit inside 400, 1,200 and 2,400 pixel
  squares (`PHOTO_SIZES` in `configurations/settings/base.py`). Each is a link
  such as `.../image/upload/c_limit,h_400,w_400/q_auto/f_auto/v1/<folder>/...`:
  `c_limit` shrinks without cropping and never enlarges a small photo; `q_auto` and
  `f_auto` let Cloudinary pick the quality and the best format for each browser
  (WebP or AVIF where it can). Cloudinary makes each size the first time it is
  asked for and then serves it from its CDN; our server never sends image bytes.
  Without Cloudinary every size is the original file. Front end: use `sizes`, not
  `url` (the full original), in the shop.

### Orders

A buyer pays once for the pieces in her bag, paid in full (house stock). Since
build E27 an order is the whole bag: one order number, one sales tax line, one
payment; each piece is an **order item** (`order_items`) with its own listing,
seller, price and seller's share, so later builds can move or refund pieces one
by one.
**An order's status changes only on our server, from what Stripe confirms, never
from what the browser says.**

- `POST /api/v1/orders/` with an `Idempotency-Key` header and `listing_ids` (the
  bag, 1 to 10 pieces, each once, in the order shown; a piece twice is 400, more
  than 10 is 400; a listing that does not exist is 404),
  `payment_option` (`pay_in_full`; `reserve` is 422 `reservation_not_available`
  until reservations exist), `delivery_choice` (for now only `buyer_courier`, the
  buyer's own courier, with `shipping_address_id`, one of your addresses; it is
  copied onto the order, encrypted), optional `acquisition_source` (the
  checkout's "How did you hear about us?": `instagram`, `tiktok`, `ebay`,
  `whatnot`, `whatsapp`, `friend`, `search`, `other`) and `known_before`. Any other choice, such as `keep_in_vault`, is 422
  `delivery_choice_not_available` until it is added to `DELIVERY_CHOICES_OFFERED`
  in `configurations/settings/base.py` (one line).
  Answers 201 with `order` and `payment` (`client_secret` for Stripe Elements in
  the browser). Prices come from the listings; anything else sent is ignored.
  **One piece that cannot be bought (sold, withdrawn, someone else paying, a drop
  not open to her) refuses the whole bag with 409 `listing_unavailable`, naming
  the piece** ("Remove it from your bag to pay for the rest"); nothing is held.
  The listings are locked in one fixed order, so two bags sharing pieces never
  wait on each other.
- `GET /api/v1/orders/` (yours as buyer; `?role=seller` for your sales;
  `?status=paid`), `GET /api/v1/orders/{id}/` (404 if you are neither buyer nor
  seller), `POST /api/v1/orders/{id}/cancel/` (buyer only, while waiting).
- The order shows `piece_count`, `items` (each with `position`, `listing_id`,
  `kind`, `piece` and `price`), `subtotal` (the pieces added up), `tax` (one line
  for the bag, see "Sales tax" below), `total`, `amount_due`, `paid_with` (how she
  paid, in words: "Visa", "Apple Pay"; read from Stripe's latest charge, null until
  paid), `pay_by` (the hold) and a `timeline`. A seller sees only her own pieces,
  each with `seller_share` and `commission`, and none of the buyer's money or
  answers.
- **For the Order confirmed page (build E29)** the buyer also sees `delivering_to`
  (the delivery address as it was when she ordered: `recipient_name`, `line1`,
  `line2`, `city`, `region`, `postal_code`, `country`; never the phone) and
  `tax_details` (`{"region": "US-IL", "place": "Illinois", "rate": "10.25"}` for
  "Sales tax · Illinois, 10.25%"; null when no tax was charged). The address copy is
  kept encrypted as JSON (`apps/shop/orders/address_copy.py`); orders placed before
  E29 kept plain lines that cannot be split back into parts, so they answer
  `delivering_to: null`. The place and rate come from Stripe Tax's `tax_breakdown`
  and are kept on the order (`tax_region`, `tax_rate`); the admin order page shows
  them as "Sales tax charged in: Illinois (US-IL), 10.25%". A seller sees neither.
- **After payment (build E31): the courier.** The buyer sends her own courier's booking
  with `PUT /api/v1/orders/{id}/courier/` (`carrier` and `collection_at` required,
  `tracking_number` and `agent_name` optional); sending it again changes it. Only her
  own paid order (else 404; unpaid 409 `courier_not_needed_yet`; past collection time
  422 `collection_time_past`). The order answer shows it as `courier` (`status`
  `booked`, then `handed_over` with `handed_over_at` and `seal_number`); a seller does
  not see it. **Staff hand it over in the admin:** Orders, tick the order, action
  "Hand to the courier…", type the agent's name (checked against the booking, ignoring
  case and spaces), the seal number, the tracking number if the buyer gave none, an
  optional note and video link. One order at a time. Every piece moves from the vault
  to "in transit", the order to `shipped` (timeline step), and the buyer gets an "on its
  way" email (retried by the 5-minute jobs if the mail service is down). Intake staff
  have the permission (`orders.hand_over_order`); the admin home shows "Orders waiting
  for their courier". Kept in the `shipments` table (`apps/shop/orders/courier.py`).
- When Stripe confirms the payment, every piece is sold together. If one was
  withdrawn meanwhile, the order is cancelled and the whole payment given back:
  nobody pays for part of a bag. Cancelling or an expired hold frees every piece.
- `order_number` is `YYMM-NNNN`, such as `2611-0042`: year and month (UTC), then a
  count that restarts at `0001` every month (after `9999` it grows to five digits).
  One row per month in `order_number_counters` holds the count; it is locked while
  an order is placed, so two orders never share a number, and a checkout that fails
  gives its number back. Orders placed before build E10 keep their `SW-...` numbers.

**What goes wrong, and what happens** (each has a test):

| Case | What happens |
|---|---|
| The same request twice (double click, retry) | Same `Idempotency-Key`: the first answer again; one order, one payment |
| Two buyers, same piece, same moment | The listing row is locked; one gets the order, the other 409 `listing_unavailable` (tested with two real connections on PostgreSQL) |
| Card declined | The order stays `pending_payment`; the reason is kept on the payment (admin); the buyer tries another card on the same payment |
| Stripe unreachable when ordering | 502 `payment_provider_error`; nothing is saved |
| Paying twice | One order has one Stripe payment, made with the order's own key; a paid payment cannot be paid again; a listing has one waiting order at most |
| Webhook missed or late | `python manage.py reconcile_payments` asks Stripe about every waiting order |
| The same event twice, late, or out of order | Every event makes us ask Stripe for the payment's current state, and orders only move forward: a late failure never undoes a payment |
| The amount paid is not the order total | Not accepted: logged as an error, the payment shows `amount_mismatch` |
| The buyer walks away | After 10 minutes (`CHECKOUT_HOLD_MINUTES`, setting `DJANGO_CHECKOUT_HOLD_MINUTES`) the order is cancelled (`hold_expired`) and its payment cancelled: when the next buyer comes, or by `python manage.py expire_orders` |
| Money arrives after the order closed (or after the listing was withdrawn) | Refunded in full at once (`missed_deadline`); the order becomes `refunded`; finance sees a warning in the logs |
| Cancelling just as the payment succeeds | The order ends `paid` and the cancel answers 409 `order_already_paid` |
| Sales tax on, and Stripe cannot place the delivery address | 422 `tax_address_invalid` ("check the state and the ZIP or postal code"); nothing is saved and the order number is given back |
| The terms of service or returns policy is published and she has not accepted its current version | 422 `terms_not_accepted`, before anything is saved: she accepts it with `POST /api/v1/me/legal-acceptances/`, then checks out again |

Statuses (`apps/shop/orders/state.py`): `pending_payment` → `paid` or `cancelled`;
`cancelled` → `refunded`. A paid order marks its listing `sold`. While an order
waits, the listing shows `reserved_until` (the hold) in browse, and staff cannot
withdraw it (409 `listing_held`). Orders, payments and refunds are read-only in
the admin site (superusers). Not yet: the piece's owner does not change (the
ownership ledger comes later), and delivery, intake and returns are later builds.

**Sales tax (build E22):** the owner's answers (D46, D67, D69): prices are shown
before tax and tax is added at checkout from the buyer's delivery address ("the
normal usual US way"); the company (SAMWAB Luxury, LLC) is registered in Illinois
and files the tax itself; buyers outside the US pay no US sales tax (duties are
theirs on delivery). It is **off** until Stripe Tax is set up
(`DJANGO_SALES_TAX_ENABLED`, default `false`); while off, `tax` is 0 as before.

When on, `POST /api/v1/orders/` asks Stripe Tax for the tax on the piece's price at
the chosen address (one calculation per order, `tax_behavior` exclusive, tax code
`DJANGO_SALES_TAX_CODE`, default `txcd_99999999` "General - Tangible Goods"), saves
it as the order's `tax`, and starts the payment for `total` = price + tax with the
calculation attached (`hooks.inputs.tax.calculation`). That is Stripe's "basic"
Stripe Tax with PaymentIntents: when the payment succeeds Stripe records the tax
transaction for her filing reports, and refunds reverse it, with no code of ours.
Stripe Tax only charges tax where a registration is added in the dashboard, so New
York or Lagos addresses pay 0 until she registers there; adding a state is a
dashboard change, not a build. Staff see the tax and its calculation id
(`taxcalc_...`) on the order page in the admin.

**To switch it on (sandbox first):** in the Stripe dashboard, Tax: switch Stripe
Tax on, enter the company's address as the head office, and add the Illinois
registration. Then set `DJANGO_SALES_TAX_ENABLED=true` in `.env` (and later on
Render) and place a test order to a Chicago address: the answer shows `tax`, and
after paying, the order appears under Tax, Transactions in the dashboard. Sandbox
calculations are limited to 1,000 a day.

**Order confirmation email (build E21):** when Stripe's confirmed payment makes an
order `paid`, the buyer gets one email (Figma "Email 01 · Order confirmed"): the order
number, the piece, the price, sales tax (only when some was charged), what was paid
today, delivery by their own courier, a "Track your order" link
(`DJANGO_ORDER_PAGE_URL`) and the company's legal name (`DJANGO_COMPANY_LEGAL_NAME`,
"SAMWAB Luxury, LLC"). It has a plain-text and a formatted version
(`templates/orders/confirmation.txt` and `.html`). It is sent after the payment is
saved, never for a change that was rolled back, and at most once (`confirmation_sent_at`
on the order; a repeated Stripe notice sends nothing). If Resend is down, the payment
still stands: the error is logged and `python manage.py send_order_confirmations`
sends whatever was missed (safe to run any time). Replies go to `DJANGO_SUPPORT_EMAIL`
when it is set; without it the email asks the buyer to contact us from their account,
because replies to `no-reply@` would bounce.

**Webhook processing:** every Stripe payment event makes us read the payment from
Stripe and act on it inside the webhook request. If acting fails, the event keeps
the error (`last_error`, `attempts`) and the webhook answers 500, so Stripe sends
it again. `client_secret` values are removed before events are stored.


### Refunds from the admin (build E33)

Finance staff (the `finance` role, permission `refund_order`) and superusers refund a
paid or shipped order from the order list: tick it, choose **Refund…**.

- **What:** the whole order (what is left of it), chosen pieces (each with its share
  of the sales tax; the last pieces take whatever is left, so no cent is stranded),
  or a typed amount such as a goodwill gesture (`$80`, `1,250.50`). A reason is
  required (changed her mind, not as described, damaged, we could not supply it,
  a goodwill gesture, other with a note). The note is for staff only.
- **The pieces afterwards:** for each refunded piece, tick **Put back on sale once
  refunded** to relist it at its last price (a new listing, live if nothing is
  missing, else a draft), or leave it unticked to keep it off the shop. Only a piece
  still in the vault can go back on sale.
- **Pending until Stripe confirms** (decision D1): Stripe may answer "pending".
  Then nothing else changes until it confirms, through the webhook (`refund.updated`,
  `refund.failed`) or the 5-minute job `check_waiting_refunds`. When it does: the
  pieces are let go (and relisted if ticked), the order becomes `refunded` once every
  cent is back, and the buyer gets "You've been refunded $X" (Figma Email 06, button
  **Back to My Vault**, setting `DJANGO_MY_VAULT_URL`; the job
  `send_waiting_refund_emails` retries after a mail outage). A failed refund is logged
  and shown on the order (**Refunds**: "Failed (reason)"); its pieces are free to
  refund again.
- **Safe to retry:** the refund's key is the order, its count and the amount, so a
  repeat after a lost answer never refunds twice. If Stripe can't be reached nothing
  is recorded and nothing is sent.
- **Stripe dashboard:** add `refund.updated` and `refund.failed` to the webhook's
  events. Until then the 5-minute job picks the change up.
- **API:** the buyer's order answer has `refunds` (`amount`, `status` `pending`,
  `sent` or `failed`, `reason`, `reason_label`, `listing_ids`, `created_at`) and
  `refunded` (what has reached her). A part refund leaves the order `paid` or
  `shipped`; the timeline gets `refunded` only when the whole order is.

### Refunding several whole orders at once (build E37)

For test orders bought with the sandbox card. On the order list, tick the orders (at
most 25) and choose **Refund whole orders and put back on sale…** (the same
`refund_order` permission as **Refund…**).

- A page lists each order: the amount it gives back, its buyer and its pieces, each
  "back on sale once Stripe confirms" or "stays off the shop (it has left the
  vault)". An order that can't be refunded (not paid, nothing left) shows
  **Skipped** and why.
- Type one note for all (it starts as "Test order"), tick **These are the orders to
  refund, in whole**, then **Refund N orders**.
- Each order goes through `refunds.refund_whole_and_relist`: a whole refund with the
  reason "other", every piece still in the vault ticked to go back on sale, exactly as
  **Refund…** would. One refused order (Stripe unreachable, already refunded) is
  named in a message; the others still go ahead.
- Nothing refunds by itself: code cannot tell a test order from a real one, so staff
  always choose and confirm.

### Delivery, the 12-hour return window and returns (build E34)

The owners' answers of 5 December 2026 (decision D90): the 12 hours start when the
pieces are **delivered**; everything is in Illinois and in US dollars; collecting from
the vault is for someone who comes in person.

- **Delivered:** she taps **It arrived** (`POST /api/v1/orders/{id}/confirm-delivery/`),
  or intake staff choose **Mark delivered…** in the order list and type the time from
  the courier's tracking (empty means now; not in the future, not before the
  hand-over). Either way the order becomes `delivered`, its pieces `with_buyer`, and
  `return_window_ends_at` is 12 hours later.
- **The sale becomes final:** the 5-minute job `complete_after_return_window` moves
  delivered orders whose 12 hours passed to `completed` (`completed_at`).
- **Asking for a return** (Figma "10 · Returns"),
  `POST /api/v1/orders/{id}/returns/`, within the 12 hours:
  - `changed_mind`: `not_worn`, `tag_attached` and `all_included` must all be true.
    The return starts at once: "Your return has started" gives the vault's address
    and the reference `R-<order number>` to write on the parcel.
  - `not_as_described`: `note` says what is different. "We have your claim" goes out;
    support staff choose **Decide the return claim…**: accept (she is sent the
    address) or decline with a message (the sale stands, the order is `completed`).
  - Who pays return shipping is not settled yet: the emails say "To be confirmed".
- **Back at the vault:** intake staff open the parcel on camera, check it against its
  passport and photographs, and choose **Return checked at the vault…**. The pieces
  are back `in_vault`, the order is `returned`, and finance refund it with
  **Refund…** (E33), ticking **Put back on sale** where wanted.
- **Collecting in person** (`delivery_choice` `collect_in_person`): offered only when
  the vault's address is set (`DJANGO_VAULT_ADDRESS_LINE1`, `..._CITY`, `..._ZIP`).
  No delivery address is needed at checkout; sales tax is worked out at the vault's
  address. Once paid, she books a time and who will collect
  (`PUT /api/v1/orders/{id}/collection/`); she sees the address and opening hours in
  the order's `collection`. Intake staff choose **Hand over in person…**, check the
  collector's photo ID against the booked name, and tick the box: the order is
  `delivered` and the 12 hours start.
- **API:** the buyer's order answer gains `delivered_at`, `return_window_ends_at`,
  `completed_at`, `collection` and `return_request`, and timeline steps `delivered`,
  `return_requested`, `returned` and `completed`. `courier` is null for orders not
  using her courier. My pieces' `next_step` can be `book_collection` or
  `collection_booked`. Sellers never see her return or collection.
- **Who can do what:** intake staff mark delivered, hand over in person and check
  returns in (`mark_delivered_order`, `hand_over_order`, `receive_return_order`);
  support staff decide claims (`decide_return_order`); finance refund.

### My pieces (build E33)

`GET /api/v1/me/pieces/` lists the pieces she bought and still has, newest first, for
My Vault: `piece` (as in the shop, with `vault_location`), `order_id`,
`order_number`, `listing_id`, `price`, `bought_at`, `where` (`in_vault`,
`with_courier`, `delivered`), `where_label` ("In Vault 1 · shelf 14-B, kept for
you") and `next_step` (`book_courier` until she books her courier, then
`courier_booked`). Unpaid, cancelled and refunded pieces are not listed.

### Selling a bag: drafts, photos and the check (build E38)

The sell flow's first two steps (`claude/sell-flow/ml-handoff.md` in the project docs).
Signed in; a verified email to start. A seller only ever sees her own submissions.

| Call | What it does |
|---|---|
| `POST /api/v1/sell/submissions/` | Start a draft: `category` (slug; bags only for now), optional `claimed_brand` and `claimed_product_model` (slugs; a design needs its house). Takes the capture protocol in force (the design's own, else the category's), which fixes her slots. `Idempotency-Key` needed. 422 `email_not_verified`, `category_not_offered`, `design_not_in_category` |
| `GET /api/v1/sell/submissions/` | Her submissions, newest first (S19 "My items") |
| `GET`, `PATCH /api/v1/sell/submissions/{id}/` | Her details: size, colour, material, year, date code (kept encrypted, never sent back: `has_serial_code`), `serial_not_found`, condition, repairs, `completeness`. Changes only while `can_change` (409 `submission_locked`) |
| `GET …/shots/` | Her photo slots in order: required or optional (`benefit` says what an optional one adds), `min_long_edge`, and each slot's `state` (`missing`, `checking`, `ok`, `retake` with `reason` and `message`) |
| `POST …/photos/` | Multipart `slot` + `photo`. JPEG, PNG, WebP or HEIC (kept as a JPEG), location data removed, refused under the slot's `min_long_edge` (422 `photo_too_small`). Replaces the slot's photo (the old one is kept, not current) and sends it to the photo service for its quality check |
| `POST …/check/` | Once every required slot is `ok`: the bag moves to `checking` and the service identifies it. 422 `required_shots_missing` names each slot in `errors`; 409 `photos_still_checking` |
| `GET …/status/` | Everything the screen needs: slots, `missing_slots`, `ready_to_check`, `identification` (up to 3 suggested designs, where hers ranks, the design she `confirmed` and `needs_confirmation`; no candidates after a failed run: she chooses herself). `outcome` (E41) and `price` (E42) are null for now. Never a score |
| `POST …/identification/` | Build E40: she confirms or corrects the design (`brand`, `product_model` slugs; any design of her category). Only while `checking` (409 `submission_locked`); 422 `design_not_in_category`. Answers like `/status/` |

**The photo service** (setting up: "Settings and environment variables"). Each upload
or check saves a job (`ml_runs`) and sends it once the database work is saved, to
`{DJANGO_ML_SERVICE_URL}/v1/jobs`, signed with `X-Samwab-Signature: sha256=<HMAC of the
raw body>`. The service answers 202 at once and later posts the result to
`POST /webhooks/ml/` (signed the same way, checked on the raw bytes; 200 again for a
result already taken in, so its retries stop). A photo comes back `ok` or `retake`
with a reason (`unreadable`, `too_small`, `too_dark`, `too_bright`, `too_blurry`,
`glare`, `reused_photo`, `not_a_bag`, `wrong_angle`; `check_failed` when the service
could not finish). Django adds its own reuse check: the same file, or a perceptual hash
within 6 bits, in any other submission or another of her slots. The 5-minute job
`resend_stuck_ml_runs` resends runs not accepted within 2 minutes or not answered
within 15, and fails them after 5 tries. Without `DJANGO_ML_SERVICE_URL`, photos are
saved and wait as `checking`. Results with `NaN` or `Infinity` are refused (400).

**Fingerprints and the reference set (build E40).** An identify result's `embeddings`
are kept in `image_embeddings` with the model that made them, as plain lists of numbers
(the service matches them itself, so no vector search in the database yet). Only vectors
of `DJANGO_ML_EMBEDDING_DIMENSIONS` numbers (768) are kept: fake mode's 8 are skipped.
The service builds its reference index from `GET /internal/ml/reference-photos/`:
listing photos of verified house pieces with a known design (photo id, URL, sha256,
house, design, category), 100 a page with `?cursor=`. It must be signed with
`X-Samwab-Signature: sha256=<HMAC of the path and query>`; otherwise 404. Staff see submissions under Intake and the jobs under
Technical in the admin.

**Originality in shadow mode and the review queue (build E41).** Confirming the design
(or a re-check after staff asked for photos) sends the `originality` job. Django, not the
service, turns the score into a decision with the threshold set in force
(`originality_threshold_sets`: accept at 0.90 or more, decline under 0.30, staff review
between; an `unsure` answer means more photos). Version 1 runs in **shadow mode**: every
bag goes to `in_review` and staff decide; the model only advises. Sets are new versions,
never edits (admin, Technical, "Originality thresholds"); switching shadow mode off is a
new set. Each call is a row in `originality_assessments`, never changed: the model's,
then a staff row that overrides it. A failed run (today the service answers
`step_not_available`) also goes to staff.

Staff with the reviewer role decide in Intake, "Review queue": oldest first, late after
60 minutes. The review page shows her photos, house photos of the same design, the
model's score and evidence (staff only), and the decision: accept, more photos (tick the
slots) or decline. The seller's `/status/` gains `outcome`: `decision` (`accepted`,
`in_review`, `more_photos_needed`, `declined`), a `message`, `reasons` as
`{code, sentence}` from the model's reason codes, a `confidence_label` ("Strong match")
and `requested_slots`, never a score or the staff note. Asked-for slots show as `retake`
with reason `needs_more_evidence` until she takes them again; then `/check/` goes
straight to originality.

**The price range (build E42).** When a bag is accepted (by staff, or by the model
outside shadow mode), `apps/shop/pricing` works out a range (`price_recommendations`,
method `comparables_v1`): past sales of the confirmed design from the last 365 days at
the bag's grade (staff confirm the grade on the review page; else the model's
suggestion; else the seller's); with fewer than 3 at that grade, sales of every grade
moved to hers by `grade_bps`. Low, typical and high are the lower quartile, median and
upper quartile, moved up by what comes with the bag (`completeness_bps`), rounded to
$50. Fewer than 3 sales: `insufficient_data`, and a reviewer sets the range in the admin
(Intake, "Seller prices"; the computed range stays beside it, audited). The rules are
versioned (Technical, "Price rules"); version 1 holds starting values for staff to tune.
`/status/` gains `price`: `status` (`ready` or `specialist`), `set_by`, `low`, `typical`,
`high`, a `message` ("Based on 4 sales of the Chanel Classic Flap in Excellent condition
over the last 12 months.") and `reasons` (such as "Box included", up). Never the past
sales or their links. `GET /api/v1/sell/submissions/{id}/payout-preview/?price_minor=`
gives Samwab's fee (`DJANGO_CONSIGNMENT_FEE_BPS`, default 2500 = 25%) and what she
receives (409 `price_not_ready` before acceptance; 422 `price_not_valid`).

**The price job (build E53; the ML team, 17 Dec 2026).** With the photo service linked
and `DJANGO_ML_PRICE_JOBS` on (default), accepting a bag sends a `price` job (her public
photos, the grade, no serial code) and saves a `pending` range (`apps/shop/pricing/price_job.py`);
`/status/` shows `price.status: pending` and the "passed our check" email waits. The
answer fills the range: `ebay_asking_v1` (what sellers ask on eBay now; `set_by:
market_asking`, the message says asking prices, not sales) or her model (`set_by:
price_model`); `market_asking` (eBay's range with her label, "Listed on eBay now (asking
prices, not sales)") is shown as sent and never becomes a past sale. `specialist_check:
true` → `prices_disagree`, a pricing specialist sets it (status `specialist`, its own
message). A failed or unreadable answer, or none within 3 minutes (job
`settle_late_prices`), falls back to past sales (`comparables_v1`, flagged for staff).
Then the seller gets one "passed" email with her range. Staff still override. The admin's
"Seller prices" page shows where each range came from and the service's ranges.

**Authenticate first (build E55; the Figma's S10.5, S12, S15).** LegitApp checks every
bag we sell; the seller chooses when (`apps/inventory/submissions/authenticate_first.py`).
Admin → Intake → "Authenticate-first designs" (`AuthenticateFirstRule`): `required` (the
most copied designs, always first; the migration adds the ML team's starting list,
Hermès Birkin/Kelly and Chanel Classic Flap designs found in the catalog) or `offered`.
A bag copies its design's rule when she confirms the design. `/status/` has
`authentication` {required, why (S10.5), offered, route, first_check}; `POST
/api/v1/sell/submissions/{id}/authentication/` {route: `authenticate_first` |
`before_shipping`} (409 `authenticate_first_required`, `authenticate_first_unavailable`,
`authentication_route_locked`). There is no LegitApp connection: on the bag's admin page,
"Record a step" (reviewers) requires it for one bag, records "Sent to LegitApp" with the
case ID, then passed or didn't pass. Listing needs the pass (409
`authentication_first_pending`); it then lists with `authenticated_by_legitapp`. A fail
declines the bag. Each verdict is emailed to her and sent to the photo service.

**The live camera (build E54; the Figma's S3.1-S4.4).** Sellers' photos are taken live
in the browser on their phone (`apps/inventory/submissions/camera.py`). On her computer:
`POST /api/v1/sell/submissions/{id}/camera/` starts a 30-minute session (a 4-character
code, `pair_url` for the QR code, two random pose checks chosen by the server) and ends
any open one; `GET` is the monitor (`state` none/waiting/connected/asleep/ended/expired,
time left, photos taken, the latest photo with its stamp, the checks' progress); `…/camera/end/`;
`POST …/camera/reconnect/` (build E54b: a new `pair_url`/`pair_token` for the open session when her
phone went to sleep or left the page; code, time, photos and checks stay; the old phone's key stops
working; 409 `camera_session_not_open`).
On her phone, no sign-in: `POST /api/v1/sell/camera/pair/` trades the QR link's one-time
token for the phone's camera key (`X-Camera-Key`; only hashes are stored); `GET
/api/v1/sell/camera/` (read every few seconds: it keeps her computer "connected") gives
the slots and any random check due (20-second countdown, 30 s allowed for the upload; when the 30 s pass, her phone's next call brings a new pose, and a late photo gets 409 `pose_check_missed`);
`POST …/camera/photos/` (the first photo of a session is the first slot, with the code
on paper; a due check comes first) and `POST …/camera/checks/`. Each photo keeps the code
and our server's time as its `stamp` ("7K4Q · 12 DEC 14:07 · SAMWAB CAMERA", Chicago);
its quality job gets `session_code`. `DJANGO_SELL_LIVE_CAMERA_ONLY` (off until the camera
screens are live): uploads answer 409 `live_camera_only`, and the check needs every photo
from the camera plus one session with its code photo and both checks (422
`live_photos_needed`). Staff see sessions and check photos on the bag's admin page.

**Labels and verdicts (build E53).** Buyers' label for a seller's bag is
`authenticated_before_it_ships` (was `checked_by_samwab`: we never call a bag genuine
ourselves). Refunds can give the reason `failed_authentication` ("It failed
authentication"). When staff record a sold seller's bag as verified or not authentic and
its piece's "checked with" is LegitApp or Entrupy, the verdict goes to the photo
service as an outcome (with the service's reference).

**Going live (build E43).** Once accepted, `POST /api/v1/sell/submissions/{id}/list/`
(Idempotency-Key) takes her `ask_minor`, an optional `floor_minor`, the
`consignment_agreement` version in force with her typed `signed_name`, and `agreed`: every
code from `GET /api/v1/sell/agreement-points/` (Samwab's fee, the 5% failed-sale fee, tag
and fingerprint, independent couriers, payout timing). Her bag becomes a consigned piece,
still with her and owned by her (the design's department, else Women; her date code stays
private), its public check photos become listing photos (never private slots), and a
live listing shipped from her home records Samwab's fee at the time
(`DJANGO_CONSIGNMENT_FEE_BPS`), her signed agreement and the points she ticked. Buyers see
`verification_label: authenticated_before_it_ships` (was `checked_by_samwab` until E53). Until sellers can ship (ML handoff step 7),
checkout refuses bags still with their owner (409 `seller_shipping_not_ready`;
`DJANGO_SELLER_HELD_SALES_OPEN`, default off). Staff still can't list consigned pieces.

**Sell-flow emails (build E45).** In the house email frame, from `apps/inventory/submissions/emails.py`:
the seller hears when the check ends (accepted, with her suggested range or a note that a
specialist will set it; more photos, naming them; declined), when a specialist sets her
range, and when her bag is live (asking price and what she receives). Reviewers (anyone
with the reviewer role) hear when a bag enters the review queue, with a link to its review
page. Same words as her status screen; never a score, the model's evidence, past sales or a
staff note. Each email is a `sell_emails` row, written with the change and sent after the
commit, once per kind and key; a mail outage is retried by the 5-minute job
`send_waiting_sell_emails` (5 tries). Admin: Technical, "Sell-flow emails" (read only).
Links: `DJANGO_SELL_PAGE_URL` (default `<site>/sell`), `DJANGO_PIECE_PAGE_URL` (default
`<site>/piece/{listing_id}`), `DJANGO_ADMIN_SITE_URL` (default
`https://api.samwabluxury.com/admin`).

**Offers (build E44; the ML engineer's Part B, chosen in D128).** Only on a live seller's
(consigned) listing; house stock takes none. `POST /api/v1/listings/{id}/offers/`
(`amount_minor`, Idempotency-Key): at least half the asking price and below it; one open
offer per buyer per piece; 3 in 24 hours. The seller accepts, counters or declines
(`POST /api/v1/offers/{id}/accept|counter|decline/`); the buyer answers a counter the
same way, or withdraws her own open offer. Offers expire after 24 hours (job
`expire_offers`). Accepting locks the listing and reserves it for that buyer for 24 hours
at the offer price (`listing_reservations`); checkout then charges her that price and
refuses everyone else (409 `listing_reserved`); paying expires the other open offers;
unpaid, `lapse_unpaid_reservations` reopens it. Her lowest price (`floor_minor`, set with
`PUT /api/v1/listings/{id}/offer-settings/` with `auto_accept_at_lowest`) is never shown to
buyers: an offer below it reads as "The seller didn't accept this offer". The seller sees
what she'd receive after the 25% fee; a seller's sale records Samwab's commission on the
order item. Each buyer and seller share one conversation per piece
(`GET /api/v1/conversations/`, `GET|POST /api/v1/conversations/{id}/messages/`): offers,
counters, Samwab's lines and free text. Until the ML moderation exists, Django blocks
messages that share a phone number, email, link, social handle or an outside payment
(not delivered; the sender sees why; 3 blocks in 7 days are audited). Emails: new offer,
counter, accepted (both), declined, and new messages (at most one an hour per sender).
The public listing gains `offers` (`accepted`, `minimum`, `reserved`). Admin: Intake,
"Offers" and "Conversations" (read only).

**Courier pickups follow the vault's hours (build E46; Figma "08b · Book your courier",
D130).** `DJANGO_VAULT_HANDOVER_HOURS` (JSON; default Mon–Fri 10:00–18:00, Sat 10:00–14:00,
Sunday closed) in `DJANGO_VAULT_TIMEZONE` (default `America/Chicago`); `"{}"` allows any
time. A booking outside them is refused (422 `collection_outside_hours`, "It's 15:20 now.
Today the vault hands over until 18:00." or "The vault hands over Mon–Fri …"). A paid
order with her own courier gains `hand_over`: vault, place, address (null until
`DJANGO_VAULT_ADDRESS_*` is set), timezone, hours in words and the next 5 open days (today
first while open) for the day chips. Each saved booking emails her a copy ("Your courier
booking for order …"). Tests allow any time unless a test switches the hours on.

### Listings

A listing offers one piece for sale at an asking price. This build lists
**house stock** only; consigned listings (an owner selling through Samwab) come
with the owner onboarding builds.

**Browse (public, no login):**

- `GET /api/v1/listings/`: live listings, newest first, paged with `cursor`.
  Filters, all optional:
  - `q`: words; every word must appear in the title, brand or design (`?q=kelly gold`).
  - `brand` and `category`: slugs. A category also shows the categories under it,
    so `?category=jewellery` includes bracelets.
  - `condition_min`: the lowest condition to show (`new`, `excellent`,
    `very_good`, `good`, `fair`). Pieces not yet graded are left out when it is set.
  - `price_max`: the highest asking price, in cents.
  - `featured=true`: only the pieces staff featured (tick **Featured** on the
    listing page in the admin; the home page's featured spot).
  - `new_this_week=true`: only pieces put on sale in the last 7 days (the home
    tile "Back in the vault this week"). The tile "New only" is `condition_min=new`.

  **The shop card (build E28).** Every listing has `is_featured`, and its `piece`
  has `item_code` ("SW-0003", shown "Nº SW-0003"; the piece's stock sheet code, now
  in **Origin and ownership** in the admin), `production_year` (the card's YEAR;
  null is "—"), `checked_with` ("LegitApp", for "Checked: LegitApp") and
  `check_reference` (such as "E-48213"), both null until the piece is verified or
  when the piece's **Checked with** box is empty, and `custody_place` ("Illinois,
  USA", from the `DJANGO_VAULT_PLACE` setting) while the piece is in the vault, else
  null. `vault_location` (build E33) is "Vault 1 · shelf 14-B" (the
  `DJANGO_VAULT_NAME` setting and the shelf intake staff type in the piece's **Staff
  only** box), "Vault 1" before a shelf is typed, and null outside the vault; the
  shelf is cleared when the piece leaves. A drop's featured lot is its featured listing: show "Featured · 4 of 8" from
  its `lot_number` and the drop's `lot_count`.

  An unknown slug gives an empty list; a bad value (`?condition_min=mint`,
  `?price_max=-1`) gives 400 `validation_error` naming the field.
  Every page also carries `count`: how many pieces match the filters across all
  pages (build E18), for "1,284 pieces" and "Show 4 more · 1,280 left".
- `GET /api/v1/listings/facets/` (build E18): the shop's filter counts, with the same
  filters as the list. It answers `total`, plus `brands` and `categories`, each a list
  of `{slug, name, count}` sorted by name. A house's count leaves out the `brand`
  filter (and a category's the `category` filter), so the "Find a house" list keeps
  every house while one is chosen. Sub-categories count in their top category.
  Houses and categories with nothing for sale are left out. For a no-results
  suggestion such as "See Hermès at any price", call it again without `price_max`.
  Try it: `curl "http://127.0.0.1:8000/api/v1/listings/facets/?category=bags"`.
- `GET /api/v1/listings/{id}/`: one live listing, with its `price_explainer`
  (below). Drafts, withdrawn listings and unknown ids are 404.
  **A sold piece keeps its page** (build E19): it answers `status: "sold"` with
  `sold_at` (when its order was paid) and `price_explainer: null`, so a shared link or
  an order confirmation still opens it. It is not offered anywhere else: the shop list,
  the counts, saved pieces, drop pages and checkout see live pieces only. A sold lot
  follows its drop's rule (list members only in the early hours).

Each listing has `id`, `piece` (the public view: title, description, brand,
category, design, size, year, attributes, condition, statuses, `media` and
`lot_record`), `fulfilment`, `ask`
(`{"amount": 1250000, "currency": "USD"}`, in cents), `status`, `reservable` and
`reserved_until` (always `false` and `null` until reservations exist),
`verification_label` (`verified`, `verification_pending`, or
`buyer_authenticates` for jewellery the buyer checks), `published_at` and
`expires_at`. Never returned: serial or date codes, the floor price, costs and the
owner.

- `media`: the photos in order. Each has `url` (the full original), `sizes`
  (`thumb`, `medium`, `zoom`: see Photo storage), `kind`, `label` and `caption`
  (the photo's name and note, `null` when staff gave none), `alt` and `sort_order`.
- `lot_record`: the piece's facts as `{"label", "value"}` rows, ready to show as
  they are: Maker, Model, Year, Size, Grade (those it has), then its `attributes`
  sorted by key. A row is named by the attribute's `title` in the design's or the
  category's JSON Schema (`"leather": {"type": "string", "title": "Leather · colour"}`),
  else from the key (`size_cm` → "Size cm"). Lists become `a, b, c`; objects
  `depth 10, height 22, width 28`; `true` → Yes. Empty values are left out.

**Price explainer** (only on `GET /api/v1/listings/{id}/`, build E8):

```json
"price_explainer": {
  "recent_sales": {
    "grade": "excellent", "days": 365, "count": 3,
    "low": {"amount": 1310000, "currency": "USD"},
    "high": {"amount": 1540000, "currency": "USD"},
    "median": {"amount": 1450000, "currency": "USD"},
    "sales": [{"sold_on": "2026-11-15", "price": {"amount": 1540000, "currency": "USD"}, "source": "samwab"}]
  },
  "adjustments": [{"label": "Complete set", "direction": "add", "amount": {"amount": 30000, "currency": "USD"}}]
}
```

- `recent_sales`: comparable sales of the **same design at the same grade** as the
  piece (a piece with no design: same brand and category), sold in the last
  `COMPARABLE_SALES_DAYS` days (365), newest first, at most
  `COMPARABLE_SALES_SHOWN` (10). `low`, `high` and `median` use the sales listed, so
  they always match the list; with an even count the median is halfway between the
  two middle prices, rounded half up to the cent. `source` is `samwab`, `auction` or
  `marketplace`; where staff found the sale (`source_url`) is never sent. `null`
  when the piece has no grade or nothing matched: the page hides the section.
- `adjustments`: the staff's own lines, in their order. `amount` is always positive;
  `direction` (`add` or `subtract`) says which way.
- How the asking price compares with the median ("1% under") is worked out by the
  page, which has both numbers.

A piece found not authentic disappears from browse at once, even if its listing
is still live.

**Drops** (build E13). A drop is a dated release of a set of lots (listings, in
lot order); it is buy-now, with no bidding. Tables `drops` and `drop_lots` (a listing
is in at most one drop). Its phase is read from the clock, so nothing has to run
on a schedule:

| Phase | When | Who sees and buys the lots |
|---|---|---|
| `upcoming` | until `early_access_at` | nobody (the drop itself is listed) |
| `members` | `early_access_at` (`opens_at` minus `DROP_EARLY_HOURS`, 24) to `opens_at` | logged-in, confirmed mailing-list members only |
| `open` | `opens_at` to `closes_at` | everyone, on the drop's page |
| `closed` | after `closes_at` | the unsold lots are in the normal shop; the drop page is its recap |

- `GET /api/v1/drops/`: drops not yet closed, soonest first: `number`, `name`,
  `description`, `phase`, `early_access_at`, `opens_at`, `closes_at`, `lot_count`,
  and `sold_count` (build E20). `?phase=closed` lists past drops instead, most
  recently closed first, for the home page's recap.
- `GET /api/v1/drops/{number}/`: the same plus `you_have_early_access` and `lots`:
  the shop cards (plus `lot_number` and `sold_at`) of the lots the viewer may see
  now, in order, **for sale or sold** (build E20): a lot that sells stays on the page
  with `status: "sold"`, and a closed drop's page lists every lot for "What sold · 8
  of 8". Withdrawn lots are left out. Before the viewer may see the lots she sees
  none, sold or not. Send the session cookie so a list member gets her early lots.
- The same rule applies everywhere: `GET /api/v1/listings/` leaves out the lots of
  any drop that has not closed; `GET /api/v1/listings/{id}/` is 404 for a lot the
  viewer may not see yet; saving it is 404; buying it is 422 `drop_not_open`.
- In the admin site (**Drops**): lots can change until early access starts, then
  they are locked. Drops are never deleted. **Email the list about the selected
  drops** emails every confirmed member once per drop (`announced_at`), each with
  its own unsubscribe link; a failed send is logged and counted, the rest still go.
  Every change and the email are in the audit log.

**Save for later** (login required, build E11): saved to the account
(`saved_listings`), so the list is the same on every device.

- `PUT /api/v1/me/saved/{listing_id}/` saves a piece that is for sale and answers
  `{"listing_id", "saved_at"}`. Saving it again changes nothing (same `saved_at`),
  so the heart button can simply send PUT. 404 if it is not for sale.
  At most `MAX_SAVED_LISTINGS` (200) per account: 422 `saved_limit_reached`.
- `DELETE /api/v1/me/saved/{listing_id}/` removes it; always 204.
- `GET /api/v1/me/saved/`: the saved pieces still for sale, as shop cards plus
  `saved_at`, most recently saved first, paged with `cursor`. A sold, withdrawn or
  not-authentic piece drops off by itself.
- Saving holds nothing: anyone can still buy the piece. The 15-minute hold starts
  only at checkout.

**In the admin site** (**Pieces for sale**, `/admin/listings/listing/`: superusers and
`intake_staff` draft and change; `catalog_editor` changes prices; `support` and
`finance` look):

- **Draft**: pick the piece, choose where it ships from (from the vault, or from
  the owner's home), type the price in dollars. The seller is filled in: the piece's
  owner, Samwab's house account for house stock. A piece has at most one open
  listing (draft or live) at a time; the database enforces it.
- **Publish** (action on the list page): refused, with every reason listed, until
  the piece has at least one listing photo, is in the vault (for "from the vault")
  and has not been found not authentic.
- **Change the price** on an open listing's page. Every change is kept in its
  **price history** (`listing_price_changes`) with who made it.
- **Withdraw** (action): takes it off sale for good. To sell it again, draft a new
  listing. The piece and where it ships from cannot change after drafting, for the
  same reason.
- **Price explainer: adjustments**, on an open listing's page: label, add or
  subtract, amount in dollars, order. Locked once the listing is closed. Every row
  added, changed or deleted is an audit event (`listings.listingpriceadjustment.*`).
- Listings are never deleted. Every draft, publish, price change and withdrawal is
  an audit event.

Status moves (`apps/shop/listings/state.py`): `draft` → `live` or `withdrawn`;
`live` → `withdrawn`. Orders (build E5) will add `live` → `sold`.

### Staff roles and the audit log

**Roles.** A staff member needs **Is staff** (to open the admin site) and one or
more roles, ticked under **Roles** on their account page (to see anything there). What each role may do is written in
code, in `apps/<app>/permissions.py`, and set again after every `migrate`, so a
role's permissions are always what the reviewed code says:

| Role | Who it is for | Admin screens |
|---|---|---|
| `intake_staff` | Staff listing pieces | Pieces and their materials (add and change; pieces are never deleted); **pieces for sale** (draft, change the price, publish, withdraw) and their price adjustments; the catalog read only |
| `catalog_editor` | Staff running drops and prices | The whole catalog: brands, categories and designs (add, change, retire; never delete), materials, photo checklists, past sales (add, change, delete); **drops** and their lots (add, change); prices and price adjustments on pieces for sale; the mailing list, read only |
| `support` | Staff handling orders | Orders and their payments, pieces for sale and the mailing list: read only |
| `finance` | The owners checking numbers | Orders and payments, pieces for sale, price history and adjustments, drops and the mailing list: read only |
| `reviewer` | Staff who check pieces | The piece list, to verify pieces (which issues the passport) or mark them not authentic; passports, read only |
| the other roles | | Nothing yet: their screens come with their builds |

**How the admin looks (build E23).** Statuses are coloured badges, one colour meaning
the same everywhere (`apps/platform/core/admin_badges.py`): green good to go (live,
paid, verified, in the vault, in force), amber waiting for someone (draft, waiting for
payment, unverified), red stopped (withdrawn, cancelled, not authentic), gold sold or
done, blue on the move. Piece and piece-for-sale lists show each piece's first photo
(one query for all photos on a page). A piece's page opens with **At a glance**:
photos, badges, its grade, and links to its public passport and its open listing.
Orders are grouped (the order, buyer and delivery, money, dates, technical). The home
page adds **Needs attention**: per person, the work waiting for them (pieces waiting
for a check, pieces at intake, drafts, orders waiting for payment, legal texts still
on placeholder), or "All clear". The account page shows **Roles** as a plain
checklist and never the password hash; per-person permissions are not offered (roles
only).

A superuser can do everything and is the only one who reads the audit log and the
other **Technical** screens. Roles were settled by the lead on 26 Nov (build E16).
Every admin action (publish, withdraw, retire, email the list) needs the change
permission of its screen, so a read-only role is never offered one.

### The admin site for shop staff (build E16)

The admin site is built for people who are not developers
([django-unfold](https://unfoldadmin.com/) look, MIT licence):

- **Home** shows today's numbers (pieces for sale, paid orders, sales this month,
  confirmed mailing-list members) and a button for each job the person may do:
  **Add a new piece**, **Put a piece up for sale**, **Start a drop**,
  **Record a past sale**, **Paid orders**, **Pieces for sale**, **Mailing list**.
  A button shows only to roles allowed to do that job
  (`apps/platform/core/admin_home.py`).
- **The menu** is grouped by the job staff are doing (build A2): Home · Intake
  (pieces, import stock, passports, condition reports, restorations) · Catalog (pieces
  for sale, drops, brands, designs, categories, materials, photo checklists) · Orders ·
  Money (refunds, past sales) · People (accounts, mailing list, legal texts) ·
  Technical. Each person sees only the screens their role may open, and a group with
  none of them is hidden (`apps/platform/core/admin_menu.py`); Technical (audit log,
  Stripe events, saved request keys, login email addresses) and Staff roles are for
  superusers.
- **Passport first** (build A2, `apps/platform/core/admin_passport.py`): the piece,
  listing and order lists lead with the passport number ("Nº 0000 49", with a gold
  hairline; "No passport yet" before verification), and their search boxes find a
  passport however it is typed: "Nº 0000 49", "0000 49", "000049" or "49".
- **Refunds** (build A2): a read-only list of every refund, newest first (order,
  amount, Sent / Pending at Stripe / Failed, reason, who, when), for support and
  finance. Money is given back from the order list, never here.
- **Page titles** in the shop's serif with a short gold rule (`templates/admin/base_site.html`):
  a list says its plain name, a piece or order page says which one. On phones list
  rows lead with the passport, keep the photo to the side and leave out the columns
  only needed at a desk (brand, category, source, owner, dates).
- **Prices are typed in dollars** (`12,500.00`, `12500` or `$12,500`) and shown as
  `$12,500.00`; the database still keeps whole US cents
  (`apps/platform/core/admin_dollars.py`). The API is unchanged: amounts in cents.
- **Plain names:** "Pieces for sale" (listings), "Past sales" (comparable sales),
  "Photo checklists" (capture protocols), "Accounts" (users), section "Stock" (pieces).
  Table and API names do not change.
- **The shop's own look (build E17):** colours from the Figma design (espresso
  `#2b1712`, cream `#f7f2ea`, sand `#e8e0d2`, lines `#d9d0c1`, gold `#b08a4e`) in
  `UNFOLD["COLORS"]`, the "S" mark (`apps/platform/core/static/samwab_admin/monogram.svg`)
  and serif headings on the home page. The admin is always light, as the design has no
  dark version. `samwab_admin/samwab.css` also makes the action menu on list pages
  readable (its choices were white on grey on computers set to dark mode).

For developers: admin files import `ModelAdmin`, `TabularInline` and the user forms
from `apps/platform/core/admin_look.py`, never from `unfold` directly. At run time
those are unfold's classes; the type checker sees Django's, because unfold ships no
type hints. A new admin screen also needs a menu item in `admin_menu.py` and, if a
role uses it, a line in that app's `permissions.py`. A test fails if a screen is
added without the new look, or an action without a permission.

**Audit log** (`audit_events`, admin: `/admin/audit/auditevent/`). One row for every
change staff make, written in the same transaction as the change, so there is never
a change without its row or a row without its change.

| Column | What it holds |
|---|---|
| `actor` | Who made the change (empty for a change the system makes itself) |
| `action` | `<app>.<model>.<verb>`, such as `catalog.brand.retired` or `pieces.piece.custody_moved` |
| `object_type`, `object_id` | The row it happened to, such as `pieces.piece` and the piece's id |
| `changes` | `{"field": {"from": old, "to": new}}`: only what changed. A new row has only `to`, a deleted row only `from` |
| `ip_address`, `request_id` | From the request, when there was one. The request ID matches the `X-Request-ID` header and the logs |
| `occurred_at` | When, in UTC |

What is recorded today:

- **Catalog:** every add, change, retire, bring back and delete, protocol steps
  (`created`, `activated`, `retired`, `drafted`, `deleted`) and each shot added,
  changed or removed.
- **Pieces:** `created`, `changed`, `custody_moved`, `verification_set`, and
  `materials_changed` (the materials before and after, by name).
- **Accounts:** a person added or changed in the admin, including roles (groups) and
  permissions given or taken. Passwords and login times are never recorded.
- Saving without changing anything records nothing. A refused change records nothing.
- Encrypted columns (names ending in `_enc`) never go into `changes`.

Rows are never changed or deleted: Django refuses (`AuditEventIsFinalError`), and on
PostgreSQL a database trigger refuses too, even for hand-written SQL. A person with
audit history cannot be deleted (people are anonymised instead). The IP address is
the connection's own address; behind the hosting provider's proxy that is decided
when the app is deployed.

### Errors

Every error has the same shape, with the content type `application/problem+json`:

```json
{
  "type": "about:blank",
  "title": "Bad Request",
  "status": 400,
  "code": "validation_error",
  "detail": "Some details need another look. Please check the highlighted fields.",
  "instance": "/api/v1/me/",
  "errors": [
    {"field": "address.city", "code": "required", "message": "Please fill this in."}
  ],
  "request_id": "0193a1b2c3d47e5f8a1b2c3d4e5f6a7b"
}
```

- `code` never changes for a given error, so the front end decides what to do from `code`.
- `detail` and each field's `message` are written for shoppers and can be shown as
  they are (build E15): short, polite, no technical words. They may be reworded.
  The words live in `apps/platform/core/api/plain_words.py` (general messages and
  field messages) and on each error class (`message`); allauth's login messages
  are set in `apps/users/accounts/adapter.py` and `mfa_adapter.py`. A test
  (`test_plain_words.py`) checks every error class in the project against a list of
  technical words, so a new error with developer wording fails the build.
- Field messages: the framework's own ("This field is required.", "Must be a valid
  UUID.") become ours ("Please fill this in.", "This doesn't look right. Please
  check it."); a message we wrote for people (such as "A drop must close after it
  opens.") is kept.
- `instance` is the path of the request that failed.
- `errors` appears only when single fields are wrong. `field` is `null` when the
  problem is with the request as a whole. Items in a list show their position: `lines.1.price`.

| Status | `code` | When |
|---|---|---|
| 400 | `validation_error` | One or more fields are wrong |
| 400 | `parse_error` | The body is not valid JSON |
| 401 | `not_authenticated` | Not logged in |
| 403 | `permission_denied` | Logged in, but not allowed |
| 403 | `csrf_failed` | The `X-CSRFToken` header is missing or wrong |
| 404 | `not_found` | No such address or object |
| 405 | `method_not_allowed` | Wrong HTTP method |
| 409 | `conflict` | The request clashes with the current state |
| 409 | `illegal_transition` | A status change that is not allowed from the current status |
| 415 | `unsupported_media_type` | The body is not sent as JSON |
| 422 | a rule's own code, such as `bid_too_low` | A business rule said no |
| 429 | `throttled` | Too many requests. See the `Retry-After` header |
| 500 | `server_error` | Our fault. The cause is in the logs, never in the response |

### Lists and paging

Every list is paged the same way: 25 rows per page, newest first unless the
endpoint says otherwise (the catalog lists are A to Z or in menu order).

```json
{"next": "cD0yMDI2LTEx...", "previous": null, "results": []}
```

`next` and `previous` are cursors, not links. To get the next page, send the same
request again with `?cursor=<next>`. Stop when `next` is `null`. Ask for a different
size with `?page_size=50` (100 at most), and send it again with every page.
There are no page numbers.

For developers: a list in another order uses
`pagination_class = ordered_by("slug")` (`apps/platform/core/api/pagination.py`). The cursor
stands on the first field only, so that field must be unique per row. When the
display order is not unique, a selector adds a unique `position` value to sort on
(see `apps/inventory/catalog/selectors.py`); otherwise the previous page can skip rows.

### Safe retries: the Idempotency-Key header

Phones lose signal and people double-click. So every request that creates an
order, bid, listing, refund or payout carries an `Idempotency-Key` header: a new
random value (a UUID is best) for each action the person takes. If the app is not
sure the request arrived, it sends **the same request with the same key** again.

| What happens | Answer |
|---|---|
| First request with a key | Runs normally |
| Same key, same body, after the first finished | The first answer again (same status and body), with `Idempotent-Replayed: true`. Nothing runs twice |
| Same key while the first is still running | `409 idempotency_key_in_progress`. Wait and retry |
| Same key, different body or address | `422 idempotency_key_reused`. Make a new key |
| No key, or a bad one | `400 idempotency_key_missing` or `idempotency_key_invalid` (1 to 255 letters, digits or symbols, no spaces; `"quoted"` is fine) |
| The first request failed (an error, or a `5xx`) | The key is freed, because nothing was saved: send it again |

Keys belong to the logged-in person and last 24 hours; after that the same key
counts as new. The rules follow the IETF draft *The Idempotency-Key HTTP Header
Field* and Stripe's practice.

For developers: put `@idempotent` (`apps/platform/idempotency/api.py`) on the view's
`post`. The view's work and the stored answer are saved in one transaction, so a
crash never leaves an answer without its work, or work without its answer. No
endpoint uses it yet: listings, bids and orders will.

### Request IDs

Every response has an `X-Request-ID` header, and errors repeat it as `request_id`.
Every log line written while handling the request carries the same ID. When
something goes wrong, ask for that ID and search the logs for it. A caller may
send its own `X-Request-ID` (8 to 64 letters, digits, `.`, `_` or `-`).

Logs are plain text on your machine and one JSON object per line on servers.

## Deploying to Render and Neon

The live API runs on **Render** (web service `samwab-luxury-backend`, region
Virginia, US East) and its database on **Neon** (PostgreSQL 18, AWS US East,
N. Virginia). Render deploys the `main` branch by itself, but only after both CI
jobs pass on it ("After CI Checks Pass"). Your own machine still uses SQLite.

To release: get CI green on `dev`, then merge `dev` into `main` and push (see
Branches). Render builds and starts the new version a few minutes later.

**Render settings** (Dashboard, the service, Settings):

| Setting | Value |
|---|---|
| Branch | `main` |
| Language | Python 3 (the version comes from `.python-version`: the latest 3.13) |
| Build command | `pip install -r requirements/prod.txt && python manage.py collectstatic --no-input && DATABASE_URL="$DIRECT_DATABASE_URL" python manage.py migrate --no-input` |
| Start command | `gunicorn configurations.wsgi:application` |
| Health check path | `/api/v1/health/` |
| Pre-deploy command | Empty (the free plan has none; migrations run in the build command) |
| Auto-deploy | After CI Checks Pass |

**Render environment variables:**

| Variable | Value |
|---|---|
| `DJANGO_SETTINGS_MODULE` | `configurations.settings.production` |
| `DJANGO_SECRET_KEY` | Press **Generate** |
| `STRIPE_SECRET_KEY` | The sandbox's secret key, `sk_test_...` (Stripe: Developers → API keys) |
| `STRIPE_WEBHOOK_SECRET` | The `whsec_...` signing secret of the webhook below |
| `CLOUDINARY_URL` | Cloudinary's API environment variable, `cloudinary://<api key>:<api secret>@<cloud name>` (Cloudinary console, Settings → API Keys) |
| `DJANGO_FIELD_ENCRYPTION_KEYS` | A key from `python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"`, run on your machine. Also keep it in a password manager: without it the addresses cannot be read. Never use Render's **Generate** here (it is not a Fernet key) |
| `DATABASE_URL` | Neon's **pooled** connection string (the host contains `-pooler`): the running app uses it |
| `DIRECT_DATABASE_URL` | Neon's **direct** connection string (no `-pooler`): only migrations use it |
| `WEB_CONCURRENCY` | `2` (Gunicorn's number of workers) |
| `GUNICORN_TRIM_ABOVE_MB`, `GUNICORN_RESTART_ABOVE_MB` | Not set (defaults `130` and `200`, build E63): after a request, a worker past 130 MB gives freed memory back; one still past 200 MB is replaced once that request is answered. `gunicorn.conf.py` at the project root sets this up; Gunicorn reads it by itself |
| `DJANGO_PHOTO_MAX_SIDE` | Not set (default `4096`, build E63): photos are kept at most this many pixels on their long side, so one upload needs about 40 MB instead of 100–300 MB |
| `RESEND_API_KEY` | From Resend: **API Keys** > **Create API Key** (sending access). Every email then goes through Resend; remove `DJANGO_EMAIL_TO_LOGS` |
| `DJANGO_DEFAULT_FROM_EMAIL` | `Samwab <no-reply@your-verified-domain>`: an address on the domain verified in Resend |
| `DJANGO_EMAIL_TO_LOGS` | `true` until an email service is chosen: emails, such as sign-up codes, are written to Render's **Logs** instead of sent. Not needed once `RESEND_API_KEY` is set (it is then ignored) |
| `DJANGO_FRONTEND_URL` | The web app's address, when it has one |

**Stripe webhook** (once, in the Stripe sandbox): **Developers** → **Webhooks** →
**Create an event destination** → **Your account** → payload **Snapshot** → events
`payment_intent.succeeded`, `payment_intent.payment_failed`,
`payment_intent.canceled` → **Webhook endpoint** → URL
`https://<your Render address>/webhooks/stripe/`. Then **Reveal** the signing
secret (`whsec_...`) and put it in Render as `STRIPE_WEBHOOK_SECRET`. The live site
refuses to start without both Stripe values.

**Sellers' payouts (build E58, S13).** Once, in the Stripe sandbox: **Connect** → **Get
started** (platform in the United States; sellers are individuals). Sellers then get a
connected account (Express, US, paid in USD) and type their bank details on Stripe's own
form; Samwab keeps only Stripe's ids, the bank's name and last four, and the card's
network and last four. Add `setup_intent.succeeded` and `setup_intent.setup_failed` to
the webhook above (the card for the failed-sale fee). The payout account's state is read
from Stripe whenever the seller looks, so no Connect webhook is needed. Try it with
Stripe's test bank (routing `110000000`, account `000123456789`) and the card
`4242 4242 4242 4242`, then turn on `DJANGO_SELL_PAYOUTS_REQUIRED`.

**Sellers' ID check (build E59, S1.3).** Once, in the Stripe sandbox: **Identity** →
turn it on. Sellers photograph a driver's license, passport or ID card and take a live
selfie on Stripe's page; Samwab keeps only the outcome (and Stripe's reason code when it
refuses). Add `identity.verification_session.verified`, `.processing`, `.requires_input`
and `.canceled` to the webhook. Test mode lets you pick the outcome on Stripe's page; then
turn on `DJANGO_SELL_IDENTITY_REQUIRED`.

Render sets `RENDER_EXTERNAL_HOSTNAME` itself (for example
`samwab-luxury-backnd.onrender.com`); the app accepts that address and trusts it
for forms. Add a custom domain with `DJANGO_ALLOWED_HOSTS` and
`DJANGO_CSRF_TRUSTED_ORIGINS`. The backend's own name is **`api.samwabluxury.com`**
(9 Dec 2026): a Cloudflare CNAME (DNS only) to the Render address, added under the
service's Custom Domains, so moving host later only changes the CNAME.

**After the first deploy:**

- Check https://samwab-luxury-backnd.onrender.com/api/v1/health/ answers `{"status": "ok"}`.
- **One-off commands on the live site** (Render's **Shell** tab is not on the free
  plan): add ` && python manage.py <command>` to the end of the **Build command**
  once, deploy (Manual Deploy → Deploy latest commit), read the output in the deploy
  log, then remove it again and save. The command runs with Render's own variables,
  so no secret leaves Render. Examples:
  - an admin login: put `DJANGO_SUPERUSER_EMAIL` and `DJANGO_SUPERUSER_PASSWORD` in
    Render's Environment for this one deploy, add `python manage.py createsuperuser --noinput`,
    then remove the command **and both variables**;
  - a staff member lost the phone and the recovery codes: `python manage.py reset_two_step <email>`.
- Then open `/admin/` on the Render address and set up two-step login (Try it,
  "Two-step login for staff"). Save the recovery codes in your password manager.

CI rehearses all of this on every push: the PostgreSQL job runs Django's
deployment checklist (`check --deploy`), `collectstatic`, `migrate`, starts
Gunicorn with the production settings and loads the health check, the admin
login page and the admin's CSS.

Free Render instances sleep after a while without visitors; the first request
afterwards takes longer. Once the jobs monitor below runs, the API is called every
5 minutes, so it no longer sleeps.

### Jobs that run every 30 minutes (build E30)

Render's free plan has no scheduler, so a free UptimeRobot monitor calls a secret
address every 30 minutes, and each call runs these jobs once (in
`apps/platform/core/jobs.py`; each app registers its own in `AppConfig.ready`):

| Job | What it does | By hand |
|---|---|---|
| `delete_old_request_keys` | Deletes saved request keys past their 24 hours | `python manage.py delete_expired_idempotency_keys` |
| `check_waiting_payments` | Asks Stripe about orders still waiting, so a missed "paid" notice is caught | `python manage.py reconcile_payments` |
| `free_expired_holds` | Closes unpaid orders past their 15-minute hold; the pieces are on sale again | `python manage.py expire_orders` |
| `send_waiting_confirmations` | Sends confirmation emails a mail outage held back | `python manage.py send_order_confirmations` |
| `send_waiting_shipped_emails` | Sends "on its way" emails a mail outage held back (E31) | the next call |
| `check_waiting_refunds` | Asks Stripe about refunds still pending (E33) | the next call |
| `send_waiting_refund_emails` | Sends "You've been refunded" emails a mail outage held back (E33) | the next call |
| `complete_after_return_window` | Makes the sale final for delivered orders whose 12 hours passed with no return asked (E34) | the next call |
| `send_waiting_return_emails` | Sends return emails a mail outage held back (E34) | the next call |

Every job is safe to run twice. A call stops starting new work after
`DJANGO_JOBS_SECONDS` (20) seconds, under Render's 30-second limit per request; what
is left waits for the next call. A job that fails is logged and the others still run.
The answer and the log line (`jobs ran: ...`) say what each job did.

A job that calls the photo service waits at most until that stop time plus 6 seconds
(about 26 seconds in all), never the service's usual 90 (build E77). On 27 Dec a 90-second
wait made Gunicorn stop two workers. The service takes about a minute to start when it
has been asleep, so the job first sends it a wake-up ping and simply tries again on the
next call. A worker stopped for running too long is logged as an error, so it reaches the
error email (`worker_abort` in `gunicorn.conf.py`).

**Set it up (once):**

1. Make a secret on your machine: `python -c "import secrets; print(secrets.token_urlsafe(32))"`.
   It must be at least 32 letters, digits, `-` or `_`, or the app will not start
   (check `core.E002`).
2. Render, the service, Environment: add `DJANGO_JOBS_SECRET` with that value, save
   (Render redeploys).
3. Check it in a browser: `https://samwab-luxury-backnd.onrender.com/api/v1/jobs/run/<secret>/`
   answers `{"jobs": [...]}`. A wrong secret answers 404, like any unknown address.
4. UptimeRobot: Add New Monitor, type HTTP(s), that address, interval **30 minutes**.
   Not 5: each call wakes the database, and Neon only lets it sleep after 5 quiet
   minutes, so every 5 minutes kept it awake day and night and used up Neon's free
   allowance on 21 Dec 2026 (the site's API was down until the plan was upgraded).
   Every 30 minutes lets it sleep most of the time. Nothing waits on the timer to the
   minute: a buyer releases an expired hold herself, Stripe and emails act at once,
   and the jobs only catch what slipped through. (The separate monitor on
   `/api/v1/health/` can stay at 5 minutes: it never touches the database.)
   Treat the address like a password: anyone with it can make the jobs run (which is
   harmless, but they should not have it). If it leaks, make a new secret and change
   it in Render and in UptimeRobot.

Without `DJANGO_JOBS_SECRET` the address is switched off and the jobs only run by hand.

**Photos on the live site are on Cloudinary** (Render's disk is wiped on every
deploy), in the folder `samwab/live`. The live site refuses to start without
`CLOUDINARY_URL`.

## Settings and environment variables

Pick the settings file with `DJANGO_SETTINGS_MODULE`. `manage.py` uses
`configurations.settings.local`. Tests use `configurations.settings.test`.
Servers use `configurations.settings.production` (or `staging`).

| Variable | Needed in | Meaning |
|---|---|---|
| `DJANGO_SECRET_KEY` | everywhere | Long random text used for signing |
| `DJANGO_PAYMENT_PROVIDER` | optional | `stripe` (default) or `fake` (tests). The live site always uses `stripe` |
| `STRIPE_SECRET_KEY` | staging, production; locally for `check_payments` | Stripe's secret key: `sk_test_...` in the sandbox |
| `STRIPE_WEBHOOK_SECRET` | staging, production | The webhook's signing secret, `whsec_...` |
| `CLOUDINARY_URL` | staging, production; optional locally | Where photos are stored. Set: Cloudinary. Not set (your machine only): the `media/` folder |
| `DJANGO_PHOTO_FOLDER` | optional | The Cloudinary folder: `samwab/local` by default, `samwab/live` on the live site |
| `DJANGO_STOCK_IMPORT_SECONDS` | optional | How long the admin's Import stock page works per press (default 15; the live site ends a request at 30) |
| `DJANGO_JOBS_SECRET` | production, once the jobs monitor is set up | The secret part of the jobs address (at least 32 letters, digits, `-` or `_`). Empty: the address is off. See "Jobs that run every 30 minutes" |
| `DJANGO_JOBS_SECONDS` | optional | How long one jobs call works before leaving the rest for the next call (default 20; the live site ends a request at 30) |
| `DJANGO_STOCK_IMPORT_DIR` | optional | Where uploaded stock files wait between Check and Import (default: a folder in the system's temp folder) |
| `DJANGO_FIELD_ENCRYPTION_KEYS` | staging, production (optional locally) | Keys for encrypted columns, comma separated; the first encrypts. See "Encrypted columns" |
| `DATABASE_URL` | staging, production; optional in tests | The database. Production: Neon's pooled string. Tests: set it to run on PostgreSQL |
| `DIRECT_DATABASE_URL` | Render's build command | Neon's direct string, used only by `migrate` |
| `DJANGO_ALLOWED_HOSTS` | optional | Extra host names the API answers to, comma separated (Render's own is added automatically) |
| `DJANGO_CSRF_TRUSTED_ORIGINS` | optional | Extra addresses allowed to send forms, comma separated (Render's own is added automatically) |
| `RESEND_API_KEY` | production; optional on your machine | Resend's API key (`re_...`). On the live site every email then goes through Resend. Never in Git or chat |
| `DJANGO_EMAIL_TO_LOGS` | production, only while there is no `RESEND_API_KEY` | `true` writes emails to the logs instead of sending them; ignored once `RESEND_API_KEY` is set |
| `DJANGO_FRONTEND_URL` | staging, production | The web app's address, used for links in emails. Default `http://localhost:3000` |
| `DJANGO_SALES_TAX_ENABLED` | staging, production, once Stripe Tax is set up | `true` adds sales tax from Stripe Tax at checkout. Default `false` (no tax) |
| `DJANGO_SALES_TAX_CODE` | optional | Stripe's product tax code for what we sell. Default `txcd_99999999` (General - Tangible Goods) |
| `DJANGO_ORDER_PAGE_URL` | optional | The "Track your order" link in order emails; `{order_id}` and `{order_number}` are filled in. Default `<DJANGO_FRONTEND_URL>/account/orders/{order_id}` |
| `DJANGO_COMPANY_LEGAL_NAME` | optional | The company's legal name, at the foot of order emails. Default `SAMWAB Luxury, LLC` |
| `DJANGO_SUPPORT_EMAIL` | optional | Where buyers' replies to order emails go, such as `care@samwabluxury.com`. Empty: no reply address |
| `DJANGO_RETURNS_PAGE_URL` | optional | The "Returns" link in every email's footer, such as `https://samwabluxury.com/returns`. Empty: the link is left out |
| `DJANGO_CONCIERGE_WHATSAPP_URL` | optional | The "Concierge on WhatsApp" link in every email's footer, such as `https://wa.me/<number>`. Empty: the link is left out |
| `DJANGO_MY_VAULT_URL` | optional | The "refund sent" email's button. Default: `<DJANGO_FRONTEND_URL>/my-vault` |
| `DJANGO_VAULT_NAME` | optional | The vault's name in "Vault 1 · shelf 14-B". Default: `Vault 1` |
| `DJANGO_VAULT_ADDRESS_LINE1`, `DJANGO_VAULT_ADDRESS_LINE2`, `DJANGO_VAULT_ADDRESS_CITY`, `DJANGO_VAULT_ADDRESS_STATE`, `DJANGO_VAULT_ADDRESS_ZIP` | for collecting in person | The vault's street address (build E34), for returns, collecting in person and its sales tax. State defaults to `IL`. Collecting in person is offered only when line 1, city and ZIP are set |
| `DJANGO_VAULT_HOURS` | optional | Opening hours shown with the address, such as `Mon to Fri, 10:00 to 17:00` |
| `DJANGO_TRUSTED_PROXY_COUNT` | optional | Hops of `X-Forwarded-For` our own proxies write. Default 0 locally, 1 on the live site (Render) |
| `DJANGO_ML_SERVICE_URL` | for the sell flow | The photo service's address, such as `https://ml.example.com` (build E38). Empty: sell-flow photos wait unchecked |
| `DJANGO_ML_WEBHOOK_SECRET` | with the above, secret | Shared with the photo service, both ways (it keeps the same value as `ml-webhook-secret`) |
| `DJANGO_ML_CALLBACK_URL` | with the above | This backend's own address: `https://api.samwabluxury.com/webhooks/ml/`; the host must be on the service's allow list |
| `DJANGO_ML_EMBEDDING_DIMENSIONS` | optional | The embedder's vector length (build E40). Default 768; other lengths are not stored |
| `DJANGO_SELL_LIVE_CAMERA_ONLY` | optional | `false` (default): sellers may still upload photos. `true`: photos only from the live camera, and the check needs a finished camera session (build E54). Turn on once the camera screens are live |
| `DJANGO_SELL_PAYOUTS_REQUIRED` | optional | `false` (default): a seller can list without payouts. `true`: listing needs her Stripe payout account able to receive money and her card on file (409 `payouts_not_set_up`; build E58). Turn on after trying payouts in the Stripe sandbox |
| `DJANGO_SELL_IDENTITY_REQUIRED` | optional | `false` (default). `true`: listing needs her ID confirmed by Stripe Identity (409 `identity_not_verified`; build E59). Turn on after trying it in the Stripe sandbox |
| `DJANGO_NEW_ADDRESS_NEEDS_PROOF` | optional | `true` (default): an order sent by courier to an address the buyer has never had an order delivered to needs her password or two-step code in the last 10 minutes (403 `reauthentication_required`; build E60). `false` turns it off |
| `DJANGO_MIGRATE_LOCK_TIMEOUT` | optional | `10s` (default): on PostgreSQL, `migrate` waits at most this long for a table lock, then fails clearly instead of hanging the deploy (build E60). Empty: no limit |
| `DJANGO_SIGN_IN_ALERTS` | optional | `true` (default): email her when her account signs in on a device it hasn't used in 180 days (build E56). `false` turns the emails off |
| `DJANGO_ML_PRICE_JOBS` | optional | `true` (default): accepted bags are priced by the photo service's price job, past sales as fallback (build E53). `false`: past sales only |
| `DJANGO_PROXY_SECRET` | optional, secret | Shared with the shop's Cloudflare Worker, which then sends each visitor's address (`X-Samwab-Proxy-Secret`, `X-Samwab-Client-IP`). Empty: that header is ignored |
| `DJANGO_DEFAULT_FROM_EMAIL` | staging, production | Sender of every email, such as `Samwab <no-reply@samwabluxury.com>`. Must be on the domain verified in Resend |
| `DJANGO_EMAIL_HOST`, `DJANGO_EMAIL_PORT`, `DJANGO_EMAIL_USER`, `DJANGO_EMAIL_PASSWORD`, `DJANGO_EMAIL_USE_TLS` | not used on Render | SMTP details, only for a host that allows SMTP. Render's free plan blocks SMTP ports, so the live site uses `RESEND_API_KEY` |
| `RENDER_EXTERNAL_HOSTNAME`, `PORT`, `WEB_CONCURRENCY` | Render | Set by Render (the last by you): the public host name, the port Gunicorn listens on, the number of workers |

Secrets never go into Git. `.env` is ignored, and `.env.example` lists every variable.
On your own machine, only `DJANGO_SECRET_KEY` is needed.

## Build status

The README is updated in every build.


Last build: E57, staff see when the code on a code photo couldn't be checked.

## Build history

One line per build, newest last. Each build is one feature, merged into `dev`.

| Build | Date | What it added |
|---|---|---|
| 00 | 14 Nov 2026 | Project skeleton: settings per environment, requirements, Ruff, mypy, pytest, CI, health endpoint |
| 02 | 14 Nov 2026 | Core types: UUID version 7 IDs, `BaseModel`, `Money`, policy values |
| 03 | 14 Nov 2026 | API basics: one error format, cursor paging, request IDs, JSON logs, API docs |
| 04 | 14 Nov 2026 | Custom user: email login, lowercase emails, first migration, admin screens |
| 05 | 17 Nov 2026 | Sign-up and login with django-allauth, 6-digit email codes, password reset, `GET`/`PATCH /api/v1/me/`, role groups, `signup_intent`, Argon2, JSON CSRF errors, 422 for business rules, bare paging cursors |
| 12 | 21 Nov 2026 | Catalog A: `brands`, `categories`, `product_models`, `materials`; public lists `GET /api/v1/brands/`, `/categories/`, `/product-models/`; the catalog manager in the admin site |
| 13 | 21 Nov 2026 | Catalog B: `capture_protocols` and `capture_shots` (draft, active, retired versions), `comparable_sales`; their admin screens; `catalog.models` split into one file per subject |
| 13a | 21 Nov 2026 | Full README: setup from scratch, run, try it, everyday commands, how we write code and TDD, checks, Git and build scripts, troubleshooting |
| 14 | 21 Nov 2026 | Pieces: `pieces` and `piece_materials`; custody and verification state machines; attribute checks against JSON Schema; piece screens in the admin site; `StateMachine` and JSON Schema helpers in core |
| 07 | 21 Nov 2026 | Audit and staff roles: `audit_events` (append-only, with a PostgreSQL trigger) written by every catalog, piece and account change staff make; admin permissions for `catalog_editor` and `intake_staff`, set from code after every `migrate`; the caller's IP address for the audit log |
| 08 | 21 Nov 2026 | Idempotency: `idempotency_keys` and the `@idempotent` decorator (`Idempotency-Key` required, first answer replayed for 24 hours, 400/409/422 as in the IETF draft), a command to delete expired keys |
| 08a | 22 Nov 2026 | Tidy-up: code on GitHub (`dev` default, `main` for deploys); CI also runs every test on PostgreSQL 18; tests use `DATABASE_URL` when set; build scripts end with `git push` |
| 01 | 22 Nov 2026 | Production deploy: Neon PostgreSQL from `DATABASE_URL` (Neon's Django settings), Render's address allowed automatically, WhiteNoise for static files, `.python-version`, emails to the logs until an email service exists; CI rehearses Render's build and start |
| 01a | 22 Nov 2026 | CI fix: the deploy rehearsal tells production settings that the throwaway CI database is unencrypted (`sslmode=disable`, CI only) |
| E1 | 23 Nov 2026 | Photos for pieces: the `media` table; uploads in the piece's admin page, checked and cleaned with Pillow (upright, hidden location data removed, new file name, JPEG/PNG/WebP only, 20 MB limit); audited; `intake_staff` may manage photos; `pieces.models` split into one file per subject |
| E2 | 23 Nov 2026 | Listings: `listings` and `listing_price_changes` for house stock; draft, publish (refused until the piece has a listing photo and is in the vault), change the price and withdraw in the admin site, all audited; public `GET /api/v1/listings/` (filters `q`, `brand`, `category`, `condition_min`, `price_max`) and `GET /api/v1/listings/{id}/` |
| E3 | 23 Nov 2026 | Addresses: `addresses` with the name, street lines and phone encrypted (`EncryptedTextField`, Fernet keys in `DJANGO_FIELD_ENCRYPTION_KEYS`, start-up check `core.E001`, `reencrypt_fields` command); `GET`/`POST /api/v1/me/addresses/` with one default per person and at most 20 |
| E4 | 23 Nov 2026 | Payments: the payment provider interface with Stripe (`stripe` 17.1.0) and an in-memory fake for tests; `POST /webhooks/stripe/` (signature checked, `stripe_events` stored once by id); `check_payments` command; the live site requires the Stripe keys |
| E5 | 23 Nov 2026 | Orders paid in full: `orders`, `payments` and `refunds` tables; `POST`/`GET /api/v1/orders/`, `/{id}/`, `/{id}/cancel/`; the 15-minute checkout hold; webhook events acted on (state read from Stripe); late money refunded; `expire_orders` and `reconcile_payments`; browse shows the hold; Stripe's own logging quieter; allauth's admin section renamed |
| T1 | 23 Nov 2026 | Tidy-up: apps grouped into folders by area (`platform/`, `users/`, `inventory/`, `shop/`, `money/`); app labels, tables, migrations, URLs and the API description unchanged |
| E6 | 23 Nov 2026 | Photos on Cloudinary: `CloudinaryStorage` (official `cloudinary` 1.47.0) behind Django's storage layer; folders `samwab/local` and `samwab/live`; the live site requires `CLOUDINARY_URL`; `check_photo_storage`; staff see a clear message if storage is down |
| 06 | 23 Nov 2026 | Two-step login: allauth.mfa (authenticator app codes and 10 recovery codes, app keys encrypted); required for every staff account before any admin page (set-up page with QR code, code page, 5 wrong codes lock it for 15 minutes); allauth's two-step API endpoints; `mfa_enabled` on `GET /api/v1/me/`; `reset_two_step` command; set-up, recovery-code use and reset audited |
| E7 | 24 Nov 2026 | Piece page details: every photo in the listing API has `sizes` (`thumb`, `medium`, `zoom`: Cloudinary copies within 400, 1,200 and 2,400 px, `q_auto` and `f_auto`); optional photo `label` and `caption` (staff, in the piece's admin page, audited); `lot_record` rows (maker, model, year, size, grade, then attributes named by the schema `title`); a chance-based encryption test made exact |
| E7a | 24 Nov 2026 | Custody steps in the admin: on the piece list, **Mark on its way to the vault**, **Received at intake** and **Put in the vault** (superusers and `intake_staff`), through the state machine and the audit log, with plain refusals naming the step needed first; "List a piece for sale" now needs no shell, so it works on the live site |
| E8 | 25 Nov 2026 | Price explainer: `price_explainer` on `GET /api/v1/listings/{id}/` (recent sales of the same design and grade over 365 days, at most 10, with low, high and median; staff adjustments); the `listing_price_adjustments` table, edited on the listing's admin page and audited; a comparable sale's grade is now one of the five grades (typed grades converted once); the grade list moves to the catalog app |
| E9 | 25 Nov 2026 | Delivery by the buyer's own courier only: `POST /api/v1/orders/` answers 422 `delivery_choice_not_available` for `keep_in_vault` (checked in the order service too); `DELIVERY_CHOICES_OFFERED` switches choices on; checkout walkthrough adds an address first |
| E10 | 25 Nov 2026 | Order numbers `YYMM-NNNN` (`2611-0042`), the count restarting every UTC month: `order_number_counters` (one locked row per month); failed checkouts leave no gaps; older `SW-` numbers kept |
| E11 | 25 Nov 2026 | Save for later: `saved_listings` (one row per person and piece); `GET /api/v1/me/saved/`, `PUT` and `DELETE /api/v1/me/saved/{listing_id}/`; only pieces for sale are listed; nothing is held; 200 per account |
| E12 | 25 Nov 2026 | Mailing list: new app `apps/users/mailing_list`, table `mailing_list_members`; `POST /api/v1/mailing-list/`, `/confirm/`, `/unsubscribe/` (no login); confirmation email with signed links (7 days to confirm, unsubscribe for good); same answer for every address; one email per 10 minutes; read-only admin list |
| E13 | 25 Nov 2026 | Drops: `drops` and `drop_lots`; phases from the clock (members 24 hours early, then everyone, then unsold lots join the shop); `GET /api/v1/drops/` and `/{number}/`; the same rule in the shop, the listing page, saving and checkout (`drop_not_open`); drop admin with locked lots once early access starts; one email to the list per drop |
| E14 | 25 Nov 2026 | Email through Resend's HTTPS API (Render's free plan blocks SMTP): `apps.platform.core.mail.ResendEmailBackend` (standard library only; one retry on 429/500/503; attachments refused for now); production uses it when `RESEND_API_KEY` is set; `check_email` command |
| E15 | 25 Nov 2026 | Error messages people can read: every `detail` and field `message` rewritten for shoppers (codes unchanged); `plain_words.py`; allauth login and two-step messages; a test checks every error class for technical words |
| E16 | 26 Nov 2026 | An admin site for shop staff: django-unfold look; home page with today's numbers and task buttons by role; menu grouped by task, each role seeing its own screens; roles for listings, drops, orders, payments and the mailing list (`intake_staff`, `catalog_editor`, `support`, `finance`); every action needs a permission; prices typed and shown in dollars; plain screen names (label-only migrations); money written `$12,500.00` for people; `check_email` blames the network, not the key, on a timeout |
| E17 | 26 Nov 2026 | The admin in the shop's own colours: Figma palette (espresso, cream, sand, gold) in `UNFOLD["COLORS"]`, always light, the "S" mark, serif headings; the action menu readable on dark-mode computers; pieces section named "Stock" |
| E18 | 26 Nov 2026 | Shop totals and filter counts: `count` on every page of `GET /api/v1/listings/`; `GET /api/v1/listings/facets/` (total, houses, top categories, each leaving out its own filter); one filter helper for the list, the count and the facets; counted cursor paging |
| E19 | 26 Nov 2026 | A sold piece keeps its page: `GET /api/v1/listings/{id}/` answers sold listings (`status: "sold"`, `sold_at`, no price explainer) instead of 404; `listings.sold_at` set when an order sells it (migration `listings.0006`, filled in for pieces already sold from their paid order); everything that offers a piece still sees live ones only |
| E20 | 26 Nov 2026 | Drop recaps and sold lots: drop pages list lots for sale or sold (`sold_at`), so a closed drop's page is its recap; `sold_count` on every drop; `GET /api/v1/drops/?phase=closed` lists past drops, newest first; withdrawn lots stay hidden; the early-hours rule unchanged |
| E21 | 26 Nov 2026 | Order confirmation email: one email to the buyer when an order is paid (piece, price, sales tax when charged, paid today, own courier, "Track your order", "SAMWAB Luxury, LLC"), plain and formatted; sent after the payment is saved and only once (`confirmation_sent_at`); a mail outage never undoes a payment, and `send_order_confirmations` sends what was missed; optional `DJANGO_SUPPORT_EMAIL` for replies |
| E22 | 27 Nov 2026 | Sales tax: with `DJANGO_SALES_TAX_ENABLED` (off by default), checkout asks Stripe Tax for the tax at the delivery address, adds it on top of the price, and attaches the calculation to the payment so Stripe records the tax and reverses it on refunds; 422 `tax_address_invalid` for an address Stripe cannot place; `tax_calculation_id` on the order, shown in the admin |
| 11 | 27 Nov 2026 | Legal documents: new app `apps/users/legal`, tables `legal_documents` (numbered versions, written and published by staff, words never changed once published), `terms_acceptances` (append-only, with IP address and browser; PostgreSQL trigger) and `consents`; placeholder drafts of the terms, privacy and returns policy; `GET /api/v1/legal-documents/` and `/{kind}/`, `POST /api/v1/me/legal-acceptances/`, `GET`/`PUT`/`DELETE /api/v1/me/consents/`; `terms_accepted` at sign-up; `accept_terms` in `next_steps`; checkout 422 `terms_not_accepted` once a text is published |
| 15 | 27 Nov 2026 | Passports: new app `apps/inventory/passports`, tables `passports` (number printed on the card, unguessable QR code, hide switch), `condition_reports` (grade, summary, flaws with photos; never edited; sets the piece's grade) and `restorations`; reviewers verify pieces in the admin, which issues the passport; `GET /api/v1/passports/{public_code}/`; `passport_code` and `passport_number` on the public piece |
| E23 | 30 Nov 2026 | The admin finished and in colour: coloured status badges on every list and page, photo thumbnails on piece and listing lists, a piece's "At a glance" panel (photos, badges, passport and listing links), the order page grouped, the audit log in words with links, "Needs attention" on the home page per role (and "Check pieces" and "Write a condition report" tasks), a roles checklist on the account page; no API or database change |
| E24 | 30 Nov 2026 | Import stock: the admin page **Import stock** and `manage.py import_stock` turn the stock sheet (.xlsx) and a photo zip into pieces with photos and draft listings, row by row with reasons for skipped rows, in timed presses on the live site; `pieces.stock_code` stops double imports; the "$" no longer hides the first digit in price boxes; openpyxl and defusedxml |
| E25 | 1 Dec 2026 | Several steps at once: **Run several steps…** on the piece list shows the vault steps and (for reviewers) verification as checkboxes and runs the ticked ones in order on every selected piece, each through its own service and audit record; steps already passed are skipped, a refused step stops that piece only; no API or database change |
| E26 | 1 Dec 2026 | Sign-up, sign-in and reset as on the Figma screens: email first (signed in at once), a 6-digit code now or "Verify later" (our own codes: hashed, 15 minutes, 3 tries, one a minute; `POST /api/v1/me/email/send-code/` and `/verify/`; `email_verified` on `/me`), then the password; checkout waits for a verified email (422 `email_not_verified`); the screens' wording for every message (no account / already has an account, as the lead chose); password rules a letter and a number; reset code 10 minutes, signed in after, other devices signed out; table `email_codes` |
| E27 | 1 Dec 2026 | The bag is one order, as on the Figma checkout: `POST /api/v1/orders/` takes `listing_ids` (1 to 10); one order number, one sales tax calculation, one Stripe payment; pieces are `order_items` (migrations copy every older order into one item and can be undone); one unavailable piece refuses the bag, naming it; `paid_with` ("Visa", "Apple Pay") from Stripe's latest charge; "How did you hear about us?" answers from the screen; the confirmation email lists every piece; the admin order page lists the pieces |
| E28 | 2 Dec 2026 | The home page's shop cards, as on Figma: `item_code` (the stock sheet code, "Nº SW-0003"), `checked_with` and `check_reference` (new piece fields; "LegitApp" by default, shown once verified), `custody_place` ("Illinois, USA", setting `DJANGO_VAULT_PLACE`, while in the vault), `is_featured` on listings (ticked in the admin, audited) with the `featured` filter, and the `new_this_week` filter for "Back in the vault this week" |
| E29 | 2 Dec 2026 | The Order confirmed page, as on Figma: the buyer's order answer gains `delivering_to` (the address as it was when she ordered, no phone; new orders keep the encrypted copy as JSON, older ones answer null) and `tax_details` (region, place in words, rate) read from Stripe Tax's `tax_breakdown` and kept on the order (`tax_region`, `tax_rate`, migration `orders.0008`); the admin order page shows "Sales tax charged in" |
| E30 | 3 Dec 2026 | Jobs that run every 5 minutes: a secret address `GET /api/v1/jobs/run/<secret>/` (setting `DJANGO_JOBS_SECRET`, check `core.E002`; not in the API schema) called by a free UptimeRobot monitor runs every registered job within `DJANGO_JOBS_SECONDS`: delete old request keys, check waiting payments with Stripe, free expired checkout holds, send held-back confirmation emails; each says what it did |
| E31 | 3 Dec 2026 | After payment: the buyer's courier booking (`PUT /api/v1/orders/{id}/courier/`, the contract's `CourierBooking`) and the staff hand-over in the admin ("Hand to the courier…": agent checked against the booking, seal number, tracking, note, video link), which moves every piece out of the vault and the order to `shipped`, with an "on its way" email (retried by the jobs); new `shipments` table (migration `orders.0009`), `courier` on the order answer, `orders.hand_over_order` for intake staff |
| E32a | 4 Dec 2026 | Account emails in Samwab's own words and look: the sign-up code, password reset code, "no account for this email" and "already have an account" emails get our subjects, wording and an HTML version in the Figma colours; links and the address shown come from `DJANGO_FRONTEND_URL` (samwabluxury.com), never the Render address the sign-in library printed; subject prefix removed |
| E32b | 4 Dec 2026 | Every email in one design, from Figma "11 · Emails + WhatsApp": logo, the piece's photo, gold label, serif heading, dark button, label and value rows, sand footer and an inbox preview line, shared by order confirmed (now "Book your courier"), on its way, the mailing list confirmation, the drop announcement (with when list members and everyone else can buy) and the account emails; list emails get one-click unsubscribe headers and `POST /api/v1/mailing-list/one-click/<token>/`; new optional settings `DJANGO_RETURNS_PAGE_URL` and `DJANGO_CONCIERGE_WHATSAPP_URL` |
| E32c | 4 Dec 2026 | The admin's sign-in pages in the Figma design, desktop and mobile (photo, S logo, cream card, the emails' colours): sign in with the shop's wording and an eye button, five wrong passwords lock an email for 15 minutes, forgot password in three steps through the main site's reset (same code email, same rules), the two-step pages with code boxes and a recovery-code switch, and a signed-out page |
| E33 | 4 Dec 2026 | Everything left before the owners' answers. **Refunds from the admin** for finance staff and superusers: whole order, chosen pieces (with their tax share) or an amount; reason required; each piece back on sale or kept off; pending until Stripe confirms (webhook `refund.*`, job `check_waiting_refunds`); order `refunded` when every cent is back; "You've been refunded" email (job `send_waiting_refund_emails`); `refunds` and `refunded` on the order answer. **Addresses:** `PATCH` and `DELETE /api/v1/me/addresses/{id}/`. **My pieces:** `GET /api/v1/me/pieces/` for My Vault. **Vault shelf:** `vault_shelf` on pieces, `vault_location` ("Vault 1 · shelf 14-B") in the API. **Visitor addresses** behind Cloudflare and Render (`DJANGO_TRUSTED_PROXY_COUNT`, `DJANGO_PROXY_SECRET`), used by the audit log, legal acceptances and allauth's rate limits |
| E34 | 5 Dec 2026 | The owners' answers (D90). **Delivery:** her tap (`POST /orders/{id}/confirm-delivery/`) or staff **Mark delivered…**; the 12-hour return window starts then; job `complete_after_return_window` makes the sale final. **Returns** (Figma "10 · Returns", `POST /orders/{id}/returns/`): change of mind with three checks starts at once; not as described is a claim support accept or decline; staff **Return checked at the vault…** puts the pieces back and the order `returned` for finance to refund; emails "Your return has started", "We have your claim", "About your claim" (job `send_waiting_return_emails`). **Collecting in person** at the Illinois vault (`collect_in_person`, `PUT /orders/{id}/collection/`, **Hand over in person…** with a photo ID check), taxed at the vault, offered once `DJANGO_VAULT_ADDRESS_*` is set |
| E35 | 7 Dec 2026 | Profile and security for the Figma 06/07 screens: `PATCH /api/v1/me/` takes `whatsapp_number`, `receipt_name`, `billing_address` and `followed_houses` (table `followed_houses`); email change with a code to the new address (`POST /api/v1/me/email/change/` and `/confirm/`); signed-in devices and signing out others (`allauth.usersessions`); recent activity `GET /api/v1/me/activity/` from the audit log |
| A1 | 7 Dec 2026 | The admin on phones: two-step setup with "Add to the authenticator app on this phone" and "Copy key"; a plain "This page expired" page instead of Django's bare 403; visible focus, reduced motion, readable list rows and 44 px controls on phones; no API or database change |
| E37 | 8 Dec 2026 | `GET /api/v1/delivery-choices/` (what checkout accepts now, with its words; the vault's city only); cache headers on public answers (`PublicCache`, `PrivateCache`); **Refund whole orders and put back on sale…** in the admin (decision D101); migration `catalog.0005` renames the `bags` category from "Serpenti Forever" to "Bags" (only if still that name, audited); `date_joined` on `/api/v1/me/`; bag measurement boxes on the piece page and "22 cm" in the lot record |
| A2 | 8 Dec 2026 | The admin tidy-up (`admin-design-plan.md`): piece, listing and order lists lead with the passport number and find it however it is typed; the menu grouped by job (Intake, Catalog, Orders, Money, People, Technical); a read-only **Refunds** list for support and finance (label-only migration `orders.0012`); serif page titles; phone rows that lead with the passport and no longer cut long titles; a photo that does not load keeps its square |
| E38 | 9 Dec 2026 | The sell flow, steps 1 and 2 of the ML handoff: sellers start a draft (`/api/v1/sell/submissions/`), photograph their bag slot by slot (HEIC accepted and kept as JPEG, refused under each slot's smallest long side), see each photo's result and the fix in words, and ask for the check once every required slot passes; the bag is then identified. New apps `submissions` (`sell_submissions`, `submission_photos`) and `ml` (`ml_runs`, `ml_model_versions`, signed jobs, `POST /webhooks/ml/`, job `resend_stuck_ml_runs`); capture shots gain `is_public`, `seller_benefit`, `min_long_edge`; errors can name each problem in `errors`; package `pillow-heif` |
| E40 | 9 Dec 2026 | The sell flow's step 3: she confirms or corrects her bag's design (`POST /api/v1/sell/submissions/{id}/identification/`; `confirmed`, `needs_confirmation` in the status; `confirmed_*` on the submission); identify results' fingerprints kept in `image_embeddings` (real 768-number vectors only, with their model); the reference set for the photo service (`GET /internal/ml/reference-photos/`, signed); results with NaN/Infinity refused; README names `api.samwabluxury.com` |
| E41 | 9 Dec 2026 | The sell flow's step 4: the originality check in shadow mode (versioned `originality_threshold_sets`, append-only `originality_assessments`; Django decides from the score; version 1 sends every bag to staff); the Review queue in the admin (reviewers decide accept, more photos with the slots, or decline; 60-minute late mark); `outcome` in the seller's status (message, reason sentences, confidence label, never a score); asked-for slots retaken before a re-check |
| E42 | 9 Dec 2026 | The sell flow's step 5: a price range for each accepted bag from past sales of its design and grade, moved by what comes with it (`price_recommendations`, versioned `price_adjustment_rules`); too few sales → a reviewer sets it in the admin ("Seller prices"); staff confirm the grade when accepting; `price` in the seller's status; payout preview at her price (25% fee) |
| E43 | 9 Dec 2026 | The sell flow's step 6: a seller lists her accepted bag (`POST …/list/`: price, optional lowest price, five agreement points, signed consignment agreement); it becomes a consigned piece with her public photos and a live listing from her home (`fee_bps`, `agreement_acceptance`, `agreed_points` on listings); buyers see "checked by Samwab"; checkout waits for seller shipping (`DJANGO_SELLER_HELD_SALES_OPEN`) |
| E45 | 10 Dec 2026 | Sell-flow emails: the seller hears when the check ends, when a specialist sets her price and when her bag is live; reviewers hear when a bag waits (`sell_emails`, retried by a 5-minute job) |
| E44 | 10 Dec 2026 | Offers on sellers' listings (Part B): offers, counters, 24-hour expiry, limits, hidden lowest price with auto-decline and optional auto-accept, 24-hour reservation paid at the offer price, conversations with contact-sharing blocked, offer emails, `offers` on the listing page |
| E46 | 11 Dec 2026 | Courier pickups inside the vault's hand-over hours (setting, Chicago time); `hand_over` on paid orders (address, hours, next open days); a copy of each booking by email |
| E61 | 21 Dec 2026 | "Was this you?": a sign-in from a new device is marked; `GET /api/v1/me/new-sign-in/` (device and time, for 7 days) and `POST …/confirm/` ("it was me"). Emails show the designer's logo (`{site}/brand/samwab-logo-horizontal-ink.png`). Jobs every 30 minutes (README) |
| E62 | 21 Dec 2026 | Figma sell items: "Extra strap" is a completeness option; she can type the model when no suggestion fits (`POST …/identification/` with `{brand, typed_model}`, the bag goes to staff review, and the reviewer chooses the design before accepting); "Let buyers make offers" (`takes_offers` on the list request, on by default; off means buy at her price only). Two migrations |
| E63 | 21 Dec 2026 | Memory (out-of-memory restarts 14, 15, 18 Dec): photos kept at most 4096 px on the long side (`PHOTO_MAX_SIDE`; a large JPEG is decoded at 1/2–1/8 scale), turned upright in place and cleaned without copying their pixels (a live-camera photo: 100 → 37 MB). `gunicorn.conf.py`: after each request a worker past 130 MB gives memory back (`malloc_trim`), past 200 MB it is replaced; workers also replaced every ~1000 requests |
| E64 | 22 Dec 2026 | S15 "Authenticate now": a bag she listed to be authenticated before shipping, for a design that offers authenticate first, can be sent to LegitApp while on sale (`POST /api/v1/sell/submissions/{id}/authenticate-now/`; `authentication.can_authenticate_now`). Staff use the same LegitApp page. A pass shows "Authenticated by LegitApp" on the live listing; a fail takes it off sale and declines it; if it sold meanwhile, its check before shipping decides. One migration (`authenticated_after_listing`) |
| E65 | 22 Dec 2026 | Selling desk on real data: `GET /api/v1/sell/listings/` (her listings, never drafts: as buyers see them plus her lowest price, `takes_offers`, `open_offers` waiting for her, `best_offer`, `drop_number`, `submission_id`; paginated, last change first) and `GET /api/v1/sell/desk/` (`live`, `sold`, `open_offers`). No migration |
| E66 | 22 Dec 2026 | Sign-ins use 19 MiB, not 100 MiB: `SamwabArgon2PasswordHasher` (Argon2id m=19456 KiB, t=2, p=1, OWASP's minimum) is the only "argon2" hasher; older hashes still work and are re-hashed at the next sign-in. Desk: `best_offer.conversation_id` (where she answers it). No migration |
| E67 | 22 Dec 2026 | `GET /api/v1/conversations/?listing={id}`: only her conversations about that listing, so the piece page can show her own offer (the listing page is cached for everyone and never carries it). No migration |
| E68 | 22 Dec 2026 | Checkout hold 10 minutes, was 15 (`DJANGO_CHECKOUT_HOLD_MINUTES`, the lead, 22 Dec). Checkout tells a held piece ("Someone is paying for … right now. If they don't finish within 10 minutes, it goes back on sale") from a sold one. Adding to the bag holds nothing; starting payment holds the pieces; `reserved_until` on listings tells others when it comes back on sale; unpaid, the next buyer can have it at once (an expired hold is released when someone buys, no job needed). No migration |
| E69 | 23 Dec 2026 | `GET /api/v1/status/` for the website's status page: database and payments, `working`/`down`/`not_set_up`, checked at most once a minute per server process (`DJANGO_STATUS_SECONDS`, 60) so visitors don't keep the database awake; the Stripe check lists one payment intent with no retries. The listing detail gains `material_notice` (exotic, CITES, US-only materials and staff notes; null when none) and `drop` (number, name, lot number, lots shown, and the lots either side, round the drop, for the piece page's arrows; null outside a drop). `GET /api/v1/conversations/` takes a fixed number of queries however many conversations. No migration |
| E70 | 23 Dec 2026 | The listing detail's `drop` gains `opens_at` (when the drop opens to everyone), for "presented live Thu 18:00" on the piece page. No migration |
| E71 | 24 Dec 2026 | The ML team's sell-flow fixes. Migration `catalog.0009_ml_catalog` loads `catalog/data/ml_catalog.csv` (15 brands, 862 models, the photo service's slugs) into Bags: missing rows made, retired ones switched on, staff names and categories kept, one audit entry per brand; no Bags category = nothing. `catalog/ml_slugs.py`: the service's `dior` is our `christian-dior`, mapped on everything sent and received. Identification gains `suggested_brand` (the service's `brand_suggestion.decided_brand`, else the first candidate's brand); how it decided stays staff-only. A typed model now also gets the originality check on its brand alone (reading kept for the specialist) and sends the identify outcome (brand, typed name in the note). `POST /api/v1/sell/wake/` starts the photo service when a seller opens the sell flow. Migration |
| E73 | 24 Dec 2026 | Migration `catalog.0010_hermes_name`: the brand `hermes` named "Bvlgari" in production is named Hermès (only while it still reads "Bvlgari"); the audit entry lists its pieces for staff to check; nothing moves. Migration |
| E74 | 25 Dec 2026 | Pre-launch check items: error alerts by email (`DJANGO_ERROR_ALERT_EMAIL`, once an hour per kind, nothing personal); a shared cache in the database (migration `core.0001_cache_table`) for sign-in and rate limits; rate limits on the mailing list, passport look-ups and the photo-service wake-up; chargebacks from Stripe (`charge.dispute.*`) kept, shown under Money, Chargebacks, and emailed to finance (migration `payments.0007_disputes`). Migrations |
| E75 | 26 Dec 2026 | A seller's sold bag, sent by the seller (behind `DJANGO_SELLER_HELD_SALES_OPEN`): delivery `seller_ships`, one seller's bag per order, a 3-working-day deadline, "You've sold it" and reminder emails, `GET/POST /api/v1/sell/sales/…` ("Ship it"), the buyer's order shows the seller's parcel, automatic refund when not sent. Migration `orders.0014_seller_ships` |
| E76 | 26 Dec 2026 | The selling desk shows her pieces kept in the vault and not for sale: `GET /api/v1/sell/vault-pieces/` (pieces she owns, or bought and kept in the vault; not listed), `in_vault` on `GET /api/v1/sell/desk/`. No migration |
| E80 | 1 Jan 2027 | Security: a test that a stranger is refused on every signed-in route that takes an id, and that list pages hold nothing of anyone else's; marking a sale sent and the offer settings now check whose it is before reading the request; per-account limits on offers, messages, checkout, new bags, photos and addresses (changes only). No migration |
| E60 | 20 Dec 2026 | A new delivery address asks "confirm it's you": `POST /api/v1/orders/` by courier to an address she has never had a paid order delivered to answers 403 `reauthentication_required` (`errors[].field` `password` / `mfa`) unless she gave her password or two-step code in the last 10 minutes (allauth `/auth/reauthenticate`, `/mfa/reauthenticate`). `migrate` sets `lock_timeout` (10 s) on PostgreSQL |
| E59 | 20 Dec 2026 | S1.3 ID check: `GET /api/v1/sell/identity/` (`not_started`, `processing`, `verified`, `try_again` with what to do) and `POST …/start/` (Stripe Identity: document + live matching selfie, hosted page); webhook `identity.verification_session.*`; listing gated by `DJANGO_SELL_IDENTITY_REQUIRED` (default off). Migration `payments.0006_identity_checks` |
| E58 | 19 Dec 2026 | S13 payouts: `GET /api/v1/sell/payouts/`, `POST …/account-link/` (Stripe Connect Express, US, USD; her bank details only on Stripe's form), `POST …/card/` and `…/card/done/` (card for the failed-sale fee, SetupIntent); webhooks `setup_intent.*`, `account.updated`; listing gated by `DJANGO_SELL_PAYOUTS_REQUIRED` (default off). Migration `payments.0005_payout_setups` |
| E57 | 18 Dec 2026 | Admin "Session code on paper": "Checking…" while the code photo is checked, and "Not checked: the code reader was unavailable…" when the ML answer has no `code_*` fields (the ML team's note, 18 Dec); a missing `code_read` reads as nothing readable. No migration |
| E56 | 18 Dec 2026 | New-sign-in alert: "New sign-in to your Samwab account" (device as browser + system, Chicago time, button to Sign-in and security) when the account signs in on a device not used in 180 days; nothing on her first sign-in; `DJANGO_SIGN_IN_ALERTS` (default on). No migration |
| E54d | 18 Dec 2026 | Test only: `test_same_grade_sales_make_the_range` looked for "8200" in the whole reply, and a photo's random file name can contain it (CI run #144); it now checks the reply's numbers. No migration |
| E54c | 18 Dec 2026 | A retake on an optional photo no longer holds up the check (left out of identify, originality and staff review); the first live photo carries `is_code_photo: true`; new quality reasons `code_not_visible`, `code_wrong`; staff see the code the service read. Migration `submissions.0007_quality_code_reasons` (choices only) |
| E54b | 18 Dec 2026 | Reconnect: `POST …/camera/reconnect/` gives the open session a new phone link (the live test's stuck phone); clearer messages for a used link or a replaced phone. No migration |
| E54a | 18 Dec 2026 | Random checks: 20-second countdown (was 8; too short in the first live test), the server still allows 30 s; a check whose time ran out gets a new pose on her phone's next call. No migration |
| E55 | 18 Dec 2026 | Authenticate first: the designs list (required/offered), her choice of route, staff steps with LegitApp's case ID and verdict, `authenticated_by_legitapp`, emails and outcomes; the accepted email's price sentence follows the price page. Migrations `submissions.0005_authenticate_first`, `0006_authenticate_first_emails` |
| E54 | 17 Dec 2026 | The live camera: sessions (code, QR pairing, camera key), random pose checks, stamps, monitor and phone endpoints; `DJANGO_SELL_LIVE_CAMERA_ONLY`. Migration `submissions.0004_live_camera` |
| E53 | 17 Dec 2026 | The ML team's price job (eBay asking prices or her model; `pending`, `prices_disagree`, `market_asking`; past sales when it fails or is late, job `settle_late_prices`; `DJANGO_ML_PRICE_JOBS`); buyers' label `authenticated_before_it_ships`; refund reason `failed_authentication`; LegitApp/Entrupy verdicts sent as outcomes. Migrations `pricing.0004`, `orders.0013` |

Builds run in the order the roadmap sets, so numbers can skip: builds 12 to 14 came
before 06 to 11 to start on what buyers see, then 07, 08, the 08a tidy-up and build 01 (production deploy).
E builds (E1, E2, ...) are the e-commerce builds for the client demo.
