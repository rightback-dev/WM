# 📦 Warehouse Management & Ordering System

A Flask + MySQL web app for browsing warehouse depots, placing orders, and managing inventory, depots, products, users and orders from an admin area.

There is no build step and no test suite — the app is a single `main.py` plus helper modules in `utils/`, Jinja2 templates, and one stylesheet.

## 🚀 Features

### 👤 User functionality
- **Authentication** — register, log in, log out. New accounts must be activated with a 6-digit code emailed to the address (15-minute expiry); the old signed-link flow still works for legacy emails.
- **Account settings** (`/settings`) — change username, email, or password; delete your account. Email changes and deletion are confirmed with a 6-digit code sent by email.
- **Dashboard** — view your orders with filtering by ID, category, product, price range and date range.
- **Depot browsing** (`/depots`) — list all depots (with their stocked-product counts) and search across them by product name.
- **In-depot search** (`/depots/<id>`) — filter the products available in a single depot.
- **Smart ordering** — clicking a product opens the purchase form with the depot and product pre-selected.
- **Quantity control & live totals** — choose a quantity up to available stock; the total updates in JavaScript before you submit.
- **Atomic stock deduction** — orders are created with `UPDATE ... WHERE quantity >= %s`, so concurrent buyers cannot oversell.
- **Light/dark theme** — floating toggle on every page, persisted in `localStorage` and applied before first paint to avoid a flash.

### 🛡️ Admin functionality
- **Admin dashboard** (`/admin`) — see every user's orders with filters, whitelisted sorting and pagination; edit or delete orders directly.
- **User management** (`/admin/users`) — change roles (`user` / `admin`) or delete users. The role is read from MySQL on every request, so demotions take effect immediately.
- **Depot management** — create new depots (`/depots/new`), add existing or brand-new products to a depot with a quantity, and optionally change a catalogue price.
- **Stock management** (`/depots/<id>/manage/<product_id>`) — add stock, remove stock, change the global catalogue price, or remove a product from a depot entirely.
- **Access control** — all admin routes are guarded by `@admin_required` and return a real `403` page for non-admins.

## 🛠️ Tech stack
- **Backend**: Python 3, Flask
- **Database**: MySQL via PyMySQL (`autocommit=False`, DictCursor); schema and seed data in `app.sql`
- **Auth/security**: Flask-WTF (global CSRF), bcrypt password hashing, Flask-Mail + email-validator, itsdangerous (legacy verification links), hardened session cookies
- **Frontend**: Jinja2 templates, `static/css/theme.css`, small inline vanilla-JS snippets in templates — no framework or bundler

## 📂 Project structure

```text
WM/
├── main.py                  # App config, helpers and all routes
├── app.sql                  # Schema + seed data (import this into MySQL)
├── requirements.txt
├── .env                     # Local config/credentials (never commit real secrets)
├── README.md
├── AGENTS.md
│
├── scripts/
│   └── migrate_images.py    # One-time copy of static PNGs into the images table as BLOBs
│
├── utils/
│   ├── db.py                # The single MySQL connection factory
│   ├── auth_helpers.py      # Username normalization/validation, bcrypt hashing
│   ├── validators.py        # Central input validation
│   ├── products_query.py    # Product/order queries
│   ├── depots_query.py      # Depot/stock queries and atomic purchases
│   ├── users_query.py       # Users, verification/deletion codes
│   ├── admin_query.py       # Admin order/user queries (sort/role whitelists)
│   ├── categories_query.py  # Reads categories from static/json/categories.json
│   └── images_query.py      # BLOB image reads/writes (whitelisted keys)
│
├── templates/               # Jinja2 templates (theme_head.html + theme_toggle.html
│                            # are included on every page)
│
├── static/
│   ├── css/theme.css        # Main UI stylesheet
│   ├── json/categories.json # Flat JSON array of allowed categories
│   └── images/              # Source PNGs for the one-time BLOB migration
│
└── audit/                   # Screenshots used for an audit
```

## ⚙️ Setup & installation

### 1. Prerequisites
- Python 3.10+ (a local `venv/` is already present; system Python has no Flask installed)
- A running MySQL server with the `app` database available
- An SMTP account for sending verification/deletion codes (Gmail app password works with the defaults in `main.py`)

### 2. Create/activate the virtual environment and install dependencies
```bash
python3 -m venv venv
source venv/bin/activate        # Windows: venv\Scripts\activate
pip install -r requirements.txt
```

### 3. Configure `.env`
Create `.env` in the repo root. The following are **required** and cause a `KeyError` at startup if missing:

```env
FLASK_SECRET_KEY=your_super_secret_key

DB_HOST=127.0.0.1
DB_USER=root
DB_PASSWORD=your_mysql_password

MAIL_USERNAME=your_email@gmail.com
MAIL_PASSWORD=your_gmail_app_password
```

Optional settings:

```env
DB_NAME=app           # defaults to app
DB_PORT=3306          # defaults to 3306
FLASK_HOST=127.0.0.1  # defaults to 127.0.0.1; port is fixed at 5000
FLASK_DEBUG=0         # 1 enables the Werkzeug debugger — local use only!
COOKIE_SECURE=0       # set to 1 only when serving over HTTPS
```

> Keep real credentials out of version control. The tracked `.env` contains local values — replace them for your own setup and do not commit secrets.

### 4. Set up the database
1. Create the `app` database (or whatever `DB_NAME` you configured).
2. Import `app.sql` into it:
   ```bash
   mysql -u root -p app < app.sql
   ```
   (phpMyAdmin's **Import** works too.)
3. Load the logo images into the `images` table as BLOBs:
   ```bash
   python scripts/migrate_images.py
   ```
   This creates the `images` table if your database predates it. The app reads all logos from the BLOB table and serves them publicly at `/images/<key>` (`site_logo`, `login_logo`, `register_logo`); the `settings.site_logo` base64 row is legacy and unused. The dashboard image is stored but not rendered.

### 5. Run the app
```bash
python main.py
```
Open <http://127.0.0.1:5000>. Use `FLASK_HOST=0.0.0.0` in `.env` if you need to reach it from another machine (keep debug off in that case).

## 👥 Default account

Importing `app.sql` creates this admin account:

- **Username**: `adminuser`
- **Password**: `password`
- **Email**: `name@example.com`

Regular users must register through `/register`, then enter the 6-digit code emailed to them at `/verify` before they can log in. Username changes are normalized to lowercase; passwords must be at least 8 characters and at most 72 bytes (a bcrypt limit).

## 🔐 Security & design notes

- All SQL values use `%s` parameters; only fixed whitelists (`SORT_COLUMNS`, `ALLOWED_ROLES`, image keys) are allowed to influence SQL text or served resources.
- Global CSRF protection means every POST form includes a hidden `csrf_token` field.
- Passwords are hashed with bcrypt; login uses a dummy hash for unknown users so response time does not reveal valid usernames.
- Connections are `autocommit=False`: write helpers explicitly commit/rollback and close.
- Categories come from `static/json/categories.json`, re-read on every call — not from MySQL.
- Verification codes (`email_code`, `delete_code`) live in `users` with a 15-minute expiry; `ensure_code_columns()` migrates older databases that lack those columns.
- Verification is `python main.py` plus manual browser checks (or Flask's test client with `WTF_CSRF_ENABLED=False`).
