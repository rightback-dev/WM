from datetime import timedelta
from decimal import Decimal
from functools import wraps
from pathlib import Path
import os
import secrets

from dotenv import load_dotenv

# Load .env BEFORE reading os.environ below (before, this only worked by
# accident because users_query.py happened to be imported first).
load_dotenv(Path(__file__).resolve().parent / ".env")

from flask import (
    Flask, render_template, request,
    redirect, url_for, session, flash, abort, g, Response
)
from flask_wtf.csrf import CSRFProtect

from flask_mail import Mail, Message

from itsdangerous import (
    URLSafeTimedSerializer,
    SignatureExpired,
    BadSignature
)
from email_validator import (
    validate_email,
    EmailSyntaxError,
    EmailUndeliverableError
)

from utils.auth_helpers import (
    normalize_username, validate_username, validate_password,
    hash_password, check_password
)

from utils.products_query import (
    search_purchases,
    add_purchase,
    remove_purchase,
    update_purchase,
    list_products_for_combo,
    add_purchase_by_product_id,
)

from utils.depots_query import (
    list_depots,
    get_depot,
    list_depot_products,
    buy_from_depot,
)

from utils.categories_query import load_categories

from utils.images_query import get_image, has_image

from utils.users_query import (
    get_user,
    get_user_by_id,
    create_user,
    update_password,
    update_username,
    update_email,
    delete_account,
    verify_user_email,
    code_expiry,
    set_email_code,
    verify_email_code,
    set_delete_code,
    clear_delete_code,
    verify_delete_code,
)

from utils.admin_query import (
    admin_search_purchases,
    admin_get_purchase,
    admin_update_purchase,
    admin_remove_purchase,
    list_users,
    set_user_role,
    delete_user,
    SORT_COLUMNS,
    ALLOWED_ROLES,
)

from utils.validators import (
    valid_purchase_id,
    parse_int,
    validate_purchase_fields,
)

# ------------------------------- VARIABLES ------------------------------

app = Flask(__name__)
app.secret_key = os.environ["FLASK_SECRET_KEY"]
serializer = URLSafeTimedSerializer(app.secret_key)

# Session cookie hardening
app.config["SESSION_COOKIE_HTTPONLY"] = True      # JavaScript cannot read it
app.config["SESSION_COOKIE_SAMESITE"] = "Lax"     # not sent on cross-site POSTs
# Set COOKIE_SECURE=1 in .env once the site runs on HTTPS
app.config["SESSION_COOKIE_SECURE"] = os.getenv("COOKIE_SECURE", "0") == "1"
app.config["PERMANENT_SESSION_LIFETIME"] = timedelta(hours=2)

# CSRF protection for EVERY POST (forms need the hidden csrf_token field)
app.config["WTF_CSRF_TIME_LIMIT"] = 7200
csrf = CSRFProtect(app)

app.config["MAIL_SERVER"] = "smtp.gmail.com"
app.config["MAIL_PORT"] = 587
app.config["MAIL_USE_TLS"] = True

app.config["MAIL_USERNAME"] = os.environ["MAIL_USERNAME"]
app.config["MAIL_PASSWORD"] = os.environ["MAIL_PASSWORD"]
app.config["MAIL_DEFAULT_SENDER"] = os.environ["MAIL_USERNAME"]

mail = Mail(app)


class FormError(Exception):
    """A message that is SAFE to show to the user."""


# ------------------------------- UTILITIES ------------------------------

def get_filters():
    """Reads the filters from the URL (?purchase_id=12&min_price=2 ...)."""
    return {
        "purchase_id": request.args.get("purchase_id", "").strip(),
        "category": request.args.get("category", ""),
        "product": request.args.get("product", "").strip(),
        "min_price": request.args.get("min_price", ""),
        "max_price": request.args.get("max_price", ""),
        "date_from": request.args.get("date_from", ""),
        "date_to": request.args.get("date_to", "")
    }


def get_purchase_data():
    return {
        "product_name": request.form.get("product_name", "").strip(),
        "category": request.form.get("category", ""),
        "purchase_date": request.form.get("purchase_date", ""),
        "price": request.form.get("price", "")
    }

def valid_purchase(purchase_data):
    """Full validation (name, category whitelist, date range, price)."""
    clean, error = validate_purchase_fields(
        purchase_data, load_categories()
    )
    if error:
        return False, error
    # keep the cleaned values (stripped, real date/Decimal types)
    purchase_data.update(clean)
    return True, ""

def price_note(typed_price, catalogue_price):
    """Extra sentence when the product already had a different price."""
    try:
        if Decimal(str(typed_price)) == Decimal(str(catalogue_price)):
            return ""
    except Exception:
        return ""
    return (
        f" The product already exists, so its catalogue price "
        f"(€{Decimal(str(catalogue_price)):.2f}) was kept."
    )

def valid_id(purchase_id):
    if not valid_purchase_id(purchase_id):
        return False, "Invalid purchase ID"
    return True, ""

def run_search(username, filters):
    return search_purchases(
        purchase_id=filters["purchase_id"],
        category=filters["category"],
        product=filters["product"],
        min_price=filters["min_price"],
        max_price=filters["max_price"],
        date_from=filters["date_from"],
        date_to=filters["date_to"],

        username=username
    )

def verify_verification_token(token, expiration=3600):
    try:
        email = serializer.loads(
            token,
            salt="email-verification",
            max_age=expiration
        )
        return email

    except (SignatureExpired, BadSignature):
        return None
    

def make_code():
    """Six digits, always zero-padded, easy to type from an email."""
    return f"{secrets.randbelow(1_000_000):06d}"


def send_code_email(username, email, code, purpose):
    """One shared email template for verification and deletion codes."""
    subjects = {
        "verify": "Your verification code",
        "delete": "Confirm account deletion",
    }
    msg = Message(
        subject=subjects[purpose],
        sender=os.environ["MAIL_USERNAME"],
        recipients=[email]
    )

    msg.html = render_template(
        'email_template.html',
        username=username,
        code=code,
        purpose=purpose,
        expiry_minutes=15,
    )

    # The logo lives in MySQL as a BLOB, not in static/images.
    logo = get_image("site_logo")
    
    if logo:
        extension = logo["mime_type"].split("/")[-1].replace("jpeg", "jpg")
        msg.attach(
            filename=f"logo.{extension}",
            content_type=logo["mime_type"],
            data=logo["image_data"],
            disposition="inline",
            headers={'Content-ID': '<logo_image>'}
        )

    mail.send(msg)


def register_user(username, password, email):
    username = normalize_username(username)

    error = validate_username(username)
    if error:
        return False, error

    error = validate_password(password)
    if error:
        return False, error

    # Check the database, not users.json
    if get_user(username):
        return False, "Username already exists."

    password_hash = hash_password(password)

    if not create_user(username, password_hash, email):
        return False, "Username or email is already in use."

    return True, "User registered successfully."


def change_password(username, current_password, new_password):
    username = normalize_username(username)
    user = get_user(username)

    if not user:
        return False, "User not found."

    if not check_password(
        current_password,
        user["password_hash"]
    ):
        return False, "Current password is incorrect."

    error = validate_password(new_password)
    if error:
        return False, error

    new_hash = hash_password(new_password)

    if not update_password(username, new_hash):
        return False, "Error updating password."

    return True, "Password changed successfully."


def verify_user(username, password):
    username = normalize_username(username)
    user = get_user(username)

    if not user:
        return False

    return check_password(password, user["password_hash"])

def current_user():
    """The logged-in user row from the DB (cached for the current request)."""
    if "user" not in g:
        username = session.get("username") if session.get("logged_in") else None
        g.user = get_user(username) if username else None
    return g.user


def home_for(user):
    """Where to send a user after login: admins get their own dashboard."""
    if user and user.get("role") == "admin":
        return url_for("admin_dashboard")
    return url_for("dashboard")

@app.context_processor
def inject_global_vars():
    """Makes `is_admin` and `site_logo` (a URL or None) available everywhere."""
    user = current_user() if session.get("logged_in") else None
    
    logo_list = []
    for logo_key in ["site_logo", "login_logo", "register_logo"]:
        try:
            logo_url = (
                url_for("serve_image", image_key=logo_key)
                if has_image(logo_key) else None
            )
        except Exception:
            logo_url = None  # DB unavailable: render pages without a logo

        logo_list.append(logo_url)
    return {
        "is_admin": bool(user and user.get("role") == "admin"),
        "site_logo": logo_list[0],
        "login_logo": logo_list[1],
        "register_logo": logo_list[2],
    }

def login_required(f):
    @wraps(f)
    def decorated_function(*args, **kwargs):
        user = current_user()
        if not user:
            # not logged in, OR the account was deleted while logged in
            session.clear()
            return redirect(url_for("login"))
        return f(*args, **kwargs)
    return decorated_function


def admin_required(f):
    @wraps(f)
    @login_required
    def decorated_function(*args, **kwargs):
        # The role is read from the DB on every request (not from the cookie),
        # so demoting an admin takes effect immediately.
        user = current_user()
        if user.get("role") != "admin":
            return render_template(
                "403.html",
                username=session.get("username")
            ), 403          # real 403 status, not 200
        return f(*args, **kwargs)
    return decorated_function

# ------------------------------- ENDPOINTS ------------------------------

@app.route("/images/<image_key>")
def serve_image(image_key):
    """Public image route; allowed keys are whitelisted in utils/images_query.py."""
    image = get_image(image_key)
    if not image:
        abort(404)
    return Response(
        image["image_data"],
        mimetype=image["mime_type"],
        headers={"Cache-Control": "public, max-age=3600"},
    )

@app.route("/depots/<int:depot_id>/buy/<int:product_id>", methods=["GET", "POST"])
@app.route("/purchase", methods=['GET', 'POST'])
@login_required
def purchase():
    from utils.depots_query import list_depots, buy_from_depot
    from datetime import date
    
    username = session.get('username')
    current_user_obj = current_user()
    is_admin = current_user_obj.get("role") == "admin"

    products = list_products_for_combo()
    depots = list_depots()
    
    if is_admin:
        from utils.admin_query import list_users
        users = list_users()
    else:
        users = [{"id": current_user_obj["id"], "username": current_user_obj["username"]}]

    if request.method == 'POST':
        # Force the owner_id to be the logged-in user's ID
        owner_id   = current_user_obj["id"]
        #owner_id   = parse_int(request.form.get("owner_id"), None, 1, 2**31 - 1)
        depot_id   = parse_int(request.form.get("depot_id"), None, 1, 2**31 - 1)
        product_id = parse_int(request.form.get("product_id"), None, 1, 2**31 - 1)
        quantity   = parse_int(request.form.get("quantity"), 1, 1, 10000)
        
        if owner_id is None or product_id is None or depot_id is None:
            flash("Please choose a valid owner, depot, and product.", "error")
        else:
            if not is_admin and owner_id != current_user_obj["id"]:
                flash("You can only add purchases for yourself.", "error")
                return redirect(url_for('purchase'))

            owner_username = None
            for u in users:
                if u["id"] == owner_id:
                    owner_username = u["username"]
                    break
            
            if not owner_username:
                flash("Invalid owner selected.", "error")
            else:
                result = buy_from_depot(owner_username, depot_id, product_id, quantity)
                if result:
                    flash(f"Order #{result['id']} created for {quantity} unit(s).", "success")
                else:
                    flash("Could not create the order (out of stock?).", "error")
        return redirect(url_for('purchase'))

    # GET request: Check for preselected values from the cart click
    preselected_depot = request.args.get("depot")
    preselected_product = request.args.get("product")

    return render_template(
        "purchase.html",
        products=products,
        depots=depots,
        users=users,
        today=date.today().isoformat(),
        username=username,
        preselected_depot=preselected_depot,
        preselected_product=preselected_product,
    )

@app.route("/remove", methods=['GET', 'POST'])
@admin_required
@login_required
def remove():
    error = None
    success = None 
    username = session.get('username')

    if request.method == 'POST':
        purchase_id = request.form.get("purchase_id", "").strip()

        ok, message = valid_id(purchase_id)

        if ok:
            username = normalize_username(username)

            if remove_purchase(username, purchase_id):
                flash(f"purchase removed successfully.", "success")
            else:
                flash(f"Error removing purchase.", "error")
        else:   
            flash(message, "error")

        return redirect(url_for('remove'))
        
    return render_template(
        "remove.html",
        error=error,
        success=success,
        username=session.get('username')
    )

@app.route("/update", methods=['GET', 'POST'])
@app.route("/update/<int:purchase_id>", methods=['GET', 'POST'])
@admin_required
@login_required
def update(purchase_id=None):
    username = session.get('username')
    username = normalize_username(username)

    # CASE 1: User accessed via Navbar without an ID
    if purchase_id is None:
        if request.method == 'POST':
            # Handle the manual ID lookup form submission
            lookup_id = request.form.get("lookup_id", "").strip()
            ok, message = valid_id(lookup_id)
            if not ok:
                flash(message, "error")
                return redirect(url_for('update'))
            return redirect(url_for('update', purchase_id=int(lookup_id)))
            
        # Render empty lookup state
        return render_template(
            "update.html",
            purchase=None,
            categories=load_categories(),
            username=username
        )

    # CASE 2: User provided a specific Purchase ID
    ok, message = valid_id(purchase_id)
    if not ok:
        flash(message, "error")
        return redirect(url_for('dashboard'))

    # Handle Form Submission (Saving Modifications)
    if request.method == 'POST':
        purchase_data = get_purchase_data()
        valid_prod, prod_msg = valid_purchase(purchase_data)

        if valid_prod:
            result = update_purchase(username, purchase_id, purchase_data)
            if result:
                flash(
                    "Purchase updated successfully."
                    + price_note(purchase_data["price"], result["price"]),
                    "success"
                )
                return redirect(url_for('dashboard'))
            else:
                flash("Error updating purchase. Verify permissions or data formatting.", "error")
        else:
            flash(prod_msg, "error")

    # Fetch existing row values to pre-populate the edit form
    filters = {
        "purchase_id": purchase_id,
        "category": "",
        "product": "",
        "min_price": "",
        "max_price": "",
        "date_from": "",
        "date_to": ""
    }

    rows = run_search(username, filters)
    
    if not rows:
        flash("Purchase not found or unauthorized.", "error")
        return redirect(url_for('update'))

    # rows is a list from run_search; extract the single dict item safely
    current_purchase = rows[0] if isinstance(rows, list) else rows

    return render_template(
        "update.html",
        purchase=current_purchase,
        categories=load_categories(),
        username=username
    )

@app.route('/dashboard')
@login_required
def dashboard():
    username = session.get('username')
    #print(username)
    filters = get_filters()
    rows = run_search(username,filters)

    return render_template(
        "dashboard.html",
        rows=rows,
        categories=load_categories(),
        filters=filters,
        username=username
    )


# ------------------------------- ADMIN AREA ------------------------------
# Every route below uses @admin_required: no admin role -> 403.

def admin_price_note(clean, result):
    """Tells the admin when saving changed a product's catalogue price."""
    old_price = result.get("price_changed_from")
    if old_price is None:
        return ""
    return (
        f" The catalogue price of {clean['product_name']} changed from "
        f"€{old_price:.2f} to €{clean['price']:.2f} (it applies to every "
        f"order of this product)."
    )


def get_admin_filters():
    owner = request.args.get("owner", "").strip()
    if not owner.isdigit():
        owner = ""
    return {
        "owner": owner,
        "purchase_id": request.args.get("purchase_id", "").strip(),
        "category": request.args.get("category", "").strip(),
        "product": request.args.get("product", "").strip(),
        "min_price": request.args.get("min_price", ""),
        "max_price": request.args.get("max_price", ""),
        "date_from": request.args.get("date_from", ""),
        "date_to": request.args.get("date_to", ""),
    }


@app.route("/admin")
@admin_required
def admin_dashboard():
    filters = get_admin_filters()

    sort = request.args.get("sort", "date")
    if sort not in SORT_COLUMNS:
        sort = "date"
    direction = "asc" if request.args.get("dir") == "asc" else "desc"
    page = parse_int(request.args.get("page"), 1, 1, 100000)

    rows, total, pages, page = admin_search_purchases(
        filters, sort, direction, page
    )

    return render_template(
        "admin_dashboard.html",
        rows=rows,
        total=total,
        pages=pages,
        page=page,
        sort=sort,
        direction=direction,
        users=list_users(),
        categories=load_categories(),
        filters=filters,
        username=session.get("username"),
    )


def _purchase_form_values(form):
    """Re-fill the form with what the admin typed after a validation error."""
    return {
        "product": form.get("product_name", ""),
        "category": form.get("category", ""),
        "purchase_date": form.get("purchase_date", ""),
        "price": form.get("price", ""),
        "owner_id": parse_int(form.get("owner_id"), None, 1, 2**31 - 1),
    }


@app.route("/admin/purchases/<int:purchase_id>/edit", methods=["GET", "POST"])
@admin_required
@login_required
def admin_edit_purchase(purchase_id):
    purchase = admin_get_purchase(purchase_id)
    if not purchase:
        abort(404)

    categories = load_categories()

    if request.method == "POST":
        clean, error = validate_purchase_fields(request.form, categories)
        owner_id = parse_int(request.form.get("owner_id"), None, 1, 2**31 - 1)

        if not error and owner_id is None:
            error = "Please choose an owner."

        if not error:
            result = admin_update_purchase(purchase_id, clean, owner_id)
            if result:
                flash(
                    f"Purchase {purchase_id} updated."
                    + admin_price_note(clean, result),
                    "success"
                )
                return redirect(url_for("admin_dashboard"))
            error = "Could not update the purchase (does the owner exist?)."

        flash(error, "error")
        purchase.update(_purchase_form_values(request.form))

    return render_template(
        "admin_purchase_form.html",
        mode="edit",
        purchase=purchase,
        purchase_id=purchase_id,
        users=list_users(),
        categories=categories,
        username=session.get("username"),
    )


@app.route("/admin/purchases/<int:purchase_id>/delete", methods=["POST"])
@admin_required
def admin_delete_purchase(purchase_id):
    if admin_remove_purchase(purchase_id):
        flash(f"Purchase {purchase_id} deleted.", "success")
    else:
        flash("Purchase not found.", "error")
    return redirect(url_for("admin_dashboard"))


@app.route("/admin/users")
@admin_required
def admin_users():
    return render_template(
        "admin_users.html",
        users=list_users(),
        roles=ALLOWED_ROLES,
        me=current_user()["id"],
        username=session.get("username"),
    )


@app.route("/admin/users/<int:user_id>/role", methods=["POST"])
@admin_required
def admin_change_role(user_id):
    ok, message = set_user_role(
        user_id, request.form.get("role", ""), current_user()["id"]
    )
    flash(message, "success" if ok else "error")
    return redirect(url_for("admin_users"))


@app.route("/admin/users/<int:user_id>/delete", methods=["POST"])
@admin_required
def admin_delete_user(user_id):
    ok, message = delete_user(user_id, current_user()["id"])
    flash(message, "success" if ok else "error")
    return redirect(url_for("admin_users"))

# ------------------------------- DEPOTS (SHOP) ------------------------------
@app.route("/depots")
@login_required
def depots():
    search_query = request.args.get("q", "").strip()
    return render_template(
        "depots.html",
        depots=list_depots(search_query if search_query else None),
        search_query=search_query,
        username=session.get("username"),
    )


@app.route("/depots/<int:depot_id>")
@login_required
def depot_detail(depot_id):
    depot = get_depot(depot_id)
    if not depot:
        abort(404)
        
    search_query = request.args.get("q", "").strip()
    
    return render_template(
        "depot_detail.html",
        depot=depot,
        products=list_depot_products(depot_id, search_query if search_query else None),
        search_query=search_query,
        username=session.get("username"),
    )

# ------------------------------- ADMIN: DEPOT MANAGEMENT ------------------------------

@app.route("/depots/new", methods=["GET", "POST"])
@admin_required
def create_depot_view():
    if request.method == "POST":
        name = request.form.get("name", "").strip()
        city = request.form.get("city", "").strip()
        
        if not name or not city:
            flash("Name and city are required.", "error")
        else:
            from utils.depots_query import create_depot
            if create_depot(name, city):
                flash(f"Depot '{name}' created successfully.", "success")
                return redirect(url_for("depots"))
            else:
                flash("Error creating depot.", "error")
                
    return render_template("admin_depot_form.html", username=session.get("username"))


@app.route("/depots/<int:depot_id>/add-product", methods=["GET", "POST"])
@admin_required
def add_product_to_depot_view(depot_id):
    from utils.depots_query import add_product_to_depot, list_all_products, get_depot, update_product_price
    from utils.products_query import get_or_create_product
    from utils.categories_query import load_categories
    from utils.db import get_connection
    from decimal import Decimal, InvalidOperation
    
    depot = get_depot(depot_id)
    if not depot:
        abort(404)
        
    if request.method == "POST":
        product_type = request.form.get("product_type", "existing")
        quantity     = parse_int(request.form.get("quantity"), None, 1, 10000)
        
        if quantity is None:
            flash("Please enter a valid quantity.", "error")
            return redirect(url_for("add_product_to_depot_view", depot_id=depot_id))

        product_id = None
        conn = get_connection()
        try:
            with conn.cursor() as cur:
                if product_type == "existing":
                    product_id = parse_int(request.form.get("product_id"), None, 1, 2**31 - 1)
                    
                    # Handle Price Update for Existing Product
                    existing_price_str = request.form.get("existing_price", "")
                    if product_id and existing_price_str:
                        try:
                            new_price = Decimal(existing_price_str)
                            if new_price > 0:
                                update_product_price(product_id, new_price)
                        except (InvalidOperation, ValueError):
                            flash("Invalid price format. Price was not updated.", "error")
                
                elif product_type == "new":
                    new_name = request.form.get("new_name", "").strip()
                    new_category = request.form.get("new_category", "").strip()
                    new_price_str = request.form.get("new_price", "")
                    
                    if not new_name or not new_category or not new_price_str:
                        flash("Please fill in all fields for the new product.", "error")
                        return redirect(url_for("add_product_to_depot_view", depot_id=depot_id))
                        
                    try:
                        new_price = Decimal(new_price_str)
                        if new_price <= 0:
                            raise ValueError
                    except (InvalidOperation, ValueError):
                        flash("Invalid price format.", "error")
                        return redirect(url_for("add_product_to_depot_view", depot_id=depot_id))

                    # Create or fetch the product
                    product_id, _ = get_or_create_product(cur, new_name, new_category, new_price)

            if product_id is None:
                flash("Please select a product or create a new one.", "error")
            else:
                # Add to depot stock
                if add_product_to_depot(conn, depot_id, product_id, quantity):
                    flash(f"Product added to depot stock successfully.", "success")
                    return redirect(url_for("depot_detail", depot_id=depot_id))
                else:
                    flash("Error adding product to depot.", "error")
        finally:
            conn.close()
                
    return render_template(
        "admin_add_product_to_depot.html",
        depot=depot,
        products=list_all_products(),
        categories=load_categories(),
        username=session.get("username")
    )

@app.route("/depots/<int:depot_id>/manage/<int:product_id>", methods=["GET", "POST"])
@admin_required
def manage_depot_stock_view(depot_id, product_id):
    from utils.depots_query import update_depot_stock, update_product_price, get_connection
    
    if request.method == "POST":
        action = request.form.get("action") # 'add', 'remove', 'delete', or 'price'
        
        if action == "price":
            new_price = request.form.get("new_price", "")
            try:
                from decimal import Decimal
                price_val = Decimal(new_price)
                if price_val < 0:
                    raise ValueError
                update_product_price(product_id, price_val)
                flash("Product price updated successfully.", "success")
            except Exception:
                flash("Invalid price format.", "error")
                
        elif action in ["add", "remove"]:
            amount = parse_int(request.form.get("amount"), None, 1, 10000)
            if amount:
                update_depot_stock(depot_id, product_id, action, amount)
                flash("Stock updated successfully.", "success")
            else:
                flash("Invalid quantity.", "error")
                
        elif action == "delete":
            update_depot_stock(depot_id, product_id, 'delete', 0)
            flash("Product removed from depot completely.", "success")
            return redirect(url_for("depot_detail", depot_id=depot_id))
            
        return redirect(url_for("manage_depot_stock_view", depot_id=depot_id, product_id=product_id))

    # GET: Fetch current data to show in the form
    conn = get_connection()
    try:
        with conn.cursor() as cur:
            cur.execute("""
                SELECT p.name, p.price, b.quantity 
                FROM belongs b 
                JOIN products p ON p.product_id = b.product_id 
                WHERE b.depot_id = %s AND b.product_id = %s
            """, (depot_id, product_id))
            product = cur.fetchone()
            
            cur.execute("SELECT name, city FROM depots WHERE depot_id = %s", (depot_id,))
            depot = cur.fetchone()
    finally:
        conn.close()
        
    if not product:
        flash("Product not found in this depot.", "error")
        return redirect(url_for("depot_detail", depot_id=depot_id))

    return render_template(
        "admin_manage_stock.html",
        depot=depot,
        product=product,
        depot_id=depot_id,
        product_id=product_id,
        username=session.get("username")
    )

# ------------------------------- LOGIN, REGISTER, LOGOUT ------------------------------

@app.route('/')
def index():
    if session.get('logged_in'):
        return redirect(home_for(current_user()))
    return redirect(url_for('login'))

@app.route('/login', methods=['GET', 'POST'])
def login():
    if session.get('logged_in') and current_user():
        return redirect(home_for(current_user()))

    error = None

    if request.method == 'POST':
        username = request.form.get('username')
        password = request.form.get('password')

        user = get_user(normalize_username(username))

        # check_password() always runs (with a dummy hash when the user does
        # not exist) so the response time does not reveal valid usernames.
        password_ok = check_password(
            password,
            user["password_hash"] if user else None
        )

        if not user or not password_ok:
            error = "Invalid credentials."

        elif not user["email_verified"]:
            error = "Please verify your email to activate your account!"

        else:
            session.clear()
            session.permanent = True            # uses PERMANENT_SESSION_LIFETIME
            session['logged_in'] = True
            session['username'] = normalize_username(username)

            return redirect(home_for(user))

    return render_template('login.html', error=error)

@app.route('/verify', methods=['GET', 'POST'])
def verify_code():
    """Enter the 6-digit code emailed after registration."""
    error = None

    if request.method == 'POST':
        username = normalize_username(request.form.get('username'))
        code = (request.form.get('code') or '').strip()

        if request.form.get('action') == 'resend':
            account = get_user(username)
            if not account or not account['email']:
                error = "No account with that username and email was found."
            else:
                try:
                    new_code = make_code()
                    send_code_email(
                        username, account['email'], new_code, "verify"
                    )
                    set_email_code(account['email'], new_code, code_expiry())
                    flash("A fresh code has been emailed to you.", "success")
                except Exception:
                    app.logger.exception("Resend verification email failed")
                    error = "Could not send the email. Check your mail settings and try again."
        elif not code.isdigit() or len(code) != 6:
            error = "Enter the 6-digit code from your email."
        elif verify_email_code(username, code):
            flash("Email verified! You can now log in.", "success")
            return redirect(url_for('login'))
        else:
            error = "That code is invalid or has expired. Please try again."

    return render_template('verify_code.html', error=error)


@app.route('/verify/<token>')
def verify_email(token):
    """Legacy link support for verification emails sent before codes."""
    email = verify_verification_token(token)

    if not email:
        flash("Verification link is invalid or expired.", "error")
        return redirect(url_for('login'))

    if not verify_user_email(email):
        flash("Unable to verify email.", "error")
        return redirect(url_for('login'))

    flash("Email successfully verified! You can now log in.", "success")
    return redirect(url_for('login'))

@app.route('/register', methods=['GET', 'POST'])
def register():
    if session.get('logged_in') and current_user():
        return redirect(home_for(current_user()))

    error = None
    success = None 

    if request.method == 'POST':
        username = request.form.get('username')
        email = request.form.get('email')
        password = request.form.get('password')
        confirm_password = request.form.get('confirm_password')

        if confirm_password != password:
            error = "Incorrect confirmation password"
        else:
            try:
                try:
                    email_info = validate_email(email, check_deliverability=True)
                    valid_email = email_info.email
                except EmailSyntaxError:
                    raise FormError("The email format is invalid. Please check your spelling.")
                except EmailUndeliverableError:
                    raise FormError("The email domain does not exist or cannot receive mail.")

                ok, message = register_user(username, password, valid_email)

                if not ok:
                    raise FormError(message)

                try:
                    code = make_code()
                    set_email_code(valid_email, code, code_expiry())
                    send_code_email(
                        normalize_username(username), valid_email, code, "verify"
                    )
                    success = "We emailed you a 6-digit code. Enter it to verify."
                except Exception:
                    app.logger.exception("Email sending failed")
                    error = "Account created, but verification email could not be sent. Please contact support."

            except FormError as e:
                error = str(e)               # our own safe messages only
            except Exception:
                app.logger.exception("Registration failed")
                error = "Something went wrong. Please try again."

    return render_template(
        "register.html",
        error=error,
        success=success
    )

@app.route('/logout', methods=['POST'])
def logout():
    session.clear()
    return redirect(url_for('login'))


@app.route('/settings', methods=['GET', 'POST'])
@login_required
def settings():
    """Self-service account settings for any logged-in user."""
    user = current_user()
    error = None
    success = None

    if request.method == 'POST':
        action = request.form.get('action', '')
        try:
            if action == 'username':
                new_username = normalize_username(request.form.get('username'))
                error = validate_username(new_username)
                if not error:
                    existing = get_user(new_username)
                    if existing and existing['id'] != user['id']:
                        error = "Username already in use."
                    elif not update_username(user['id'], new_username):
                        error = "Could not update username."
                    else:
                        session['username'] = new_username
                        if 'user' in g:
                            del g.user
                        success = "Username updated."

            elif action == 'email':
                try:
                    email_info = validate_email(
                        (request.form.get('email') or '').strip(),
                        check_deliverability=True
                    )
                    new_email = email_info.email
                except EmailSyntaxError:
                    raise FormError("The email format is invalid.")
                except EmailUndeliverableError:
                    raise FormError("The email domain cannot receive mail.")

                if new_email == user['email']:
                    error = "That is already your email address."
                else:
                    # Send first: if mail fails, keep the old working address.
                    code = make_code()
                    try:
                        send_code_email(
                            session['username'], new_email, code, "verify"
                        )
                    except Exception:
                        app.logger.exception("Verification email failed")
                        error = (
                            "Could not send the verification email. Check "
                            "MAIL_USERNAME / MAIL_PASSWORD in .env, then "
                            "restart the app."
                        )
                    else:
                        set_email_code(new_email, code, code_expiry())
                        if not update_email(user['id'], new_email):
                            error = "Could not update email."
                        else:
                            success = (
                                "Email updated. Enter the 6-digit code from "
                                "your inbox at the Verify page."
                            )

            elif action == 'password':
                ok, message = change_password(
                    session['username'],
                    request.form.get('current_password'),
                    request.form.get('new_password'),
                )
                if ok:
                    success = message
                else:
                    error = message

            elif action == 'delete':
                confirmation = (request.form.get('confirmation') or '').strip()
                if confirmation != session['username']:
                    error = "Type your current username to continue."
                elif not user['email']:
                    error = "Add an email address before deleting your account."
                else:
                    code = make_code()
                    set_delete_code(user['id'], code, code_expiry())
                    try:
                        send_code_email(
                            session['username'], user['email'], code, "delete"
                        )
                    except Exception:
                        app.logger.exception("Deletion email failed")
                        clear_delete_code(user['id'])
                        error = (
                            "Could not send the confirmation email. Check "
                            "MAIL_USERNAME / MAIL_PASSWORD in .env, then "
                            "restart the app."
                        )
                    else:
                        flash(
                            "We emailed you a 6-digit code. Enter it to confirm deletion.",
                            "success"
                        )
                        return redirect(url_for('confirm_delete'))
            else:
                error = "Unknown action."
        except FormError as e:
            error = str(e)
        except Exception:
            app.logger.exception("Settings update failed")
            error = "Something went wrong. Please try again."

        if error:
            flash(error, 'error')
        if success:
            flash(success, 'success')
        return redirect(url_for('settings'))

    return render_template(
        'settings.html',
        username=session.get('username'),
        current_email=user['email'],
        email_verified=bool(user['email_verified']),
    )


@app.route('/settings/delete/resend', methods=['POST'])
@login_required
def resend_delete_code():
    user = current_user()
    try:
        code = make_code()
        send_code_email(session['username'], user['email'], code, "delete")
        set_delete_code(user['id'], code, code_expiry())
        flash("A fresh deletion code has been emailed to you.", "success")
    except Exception:
        app.logger.exception("Resend deletion email failed")
        flash("Could not send the email. Check your mail settings and try again.", "error")
    return redirect(url_for('confirm_delete'))


@app.route('/settings/delete', methods=['GET', 'POST'])
@login_required
def confirm_delete():
    """Final step: the 6-digit code emailed to the address proves ownership."""
    user = current_user()

    if request.method == 'POST':
        confirmation = (request.form.get('confirmation') or '').strip()
        code = (request.form.get('code') or '').strip()

        if confirmation != session['username']:
            error = "Type your current username to confirm deletion."
        elif not code.isdigit() or len(code) != 6:
            error = "Enter the 6-digit code from your email."
        elif not verify_delete_code(user['id'], code):
            error = "That code is invalid or has expired. Request a new one."
        elif not delete_account(user['id']):
            error = "Could not delete the account."
        else:
            old_username = session.get('username')
            session.clear()
            flash(
                f"Account {old_username} and its purchases were deleted.",
                "success"
            )
            return redirect(url_for('login'))

        flash(error, 'error')
        return redirect(url_for('confirm_delete'))

    return render_template(
        'confirm_delete.html',
        username=session.get('username'),
    )

# ------------------------------- RUN APPLICATION ------------------------------

if __name__ == "__main__":
    # debug=True lets anybody who can reach the port run Python code through
    # the Werkzeug debugger. Only enable it locally: FLASK_DEBUG=1 in your .env
    app.run(
        host=os.getenv("FLASK_HOST", "127.0.0.1"),
        port=5000,
        debug=os.getenv("FLASK_DEBUG", "0") == "1"
    )
