"""
Database functions used by the normal-user pages.

DATABASE MODEL (from the ER diagram)
------------------------------------
    users 1 --- N orders N --- 1 products
    products N --- belongs N --- depots

    purchase ID    = orders.order_id
    product        = products.name
    category       = products.category
    price          = products.price        (the price belongs to the PRODUCT)
    purchase_date  = orders.order_date
    owner          = users (through orders.user_id)
"""

from decimal import Decimal, InvalidOperation
from datetime import date

import pymysql

from utils.db import get_connection
from utils.validators import escape_like


# ------------------------------- HELPERS ---------------------------------

def _to_float(value):
    try:
        if value is None or str(value).strip() == "":
            return None
        return float(value)
    except (TypeError, ValueError):
        return None


def _to_date(value):
    if not value:
        return None

    if isinstance(value, date):
        return value

    try:
        return date.fromisoformat(str(value))
    except (TypeError, ValueError):
        return None


def _to_id(value):
    """Returns a positive int, or None if value is not a valid ID."""
    try:
        number = int(str(value).strip())
    except (TypeError, ValueError):
        return None
    return number if 0 < number <= 2**31 - 1 else None


def _clean_row(row):
    row["price"] = float(row["price"])
    if row["purchase_date"] is not None:
        row["purchase_date"] = row["purchase_date"].isoformat()
    return row


# The tables every "purchase" query needs, written once.
PURCHASE_FROM = """
    FROM orders   AS o
    JOIN products AS p ON p.product_id = o.product_id
    JOIN users    AS u ON u.user_id    = o.user_id
"""

# Columns returned for every purchase (same names the templates already use).
PURCHASE_COLUMNS = """
    o.order_id   AS id,
    p.name       AS product,
    p.price      AS price,
    o.order_date AS purchase_date,
    p.category   AS category,
    o.quantity   AS quantity
"""


def get_or_create_product(cursor, name, category, price):
    """
    Returns (product_id, catalogue_price) of the product (name, category);
    creates it if needed. `price` is only used for a NEW product: an existing
    product keeps the price it already has.
    """
    cursor.execute(
        """
        INSERT INTO products (name, category, price)
        VALUES (%s, %s, %s)
        ON DUPLICATE KEY UPDATE product_id = LAST_INSERT_ID(product_id)
        """,
        (name, category, price),
    )
    product_id = cursor.lastrowid

    cursor.execute(
        "SELECT price FROM products WHERE product_id = %s", (product_id,)
    )
    return product_id, cursor.fetchone()["price"]


def set_product_price(cursor, product_id, price):
    """
    Changes the catalogue price. Returns the OLD price if it changed,
    otherwise None. (Used by admins only.)
    """
    cursor.execute(
        "SELECT price FROM products WHERE product_id = %s FOR UPDATE",
        (product_id,),
    )
    old_price = cursor.fetchone()["price"]
    if old_price == price:
        return None
    cursor.execute(
        "UPDATE products SET price = %s WHERE product_id = %s",
        (price, product_id),
    )
    return old_price


# ------------------------------- SEARCH ----------------------------------

def search_purchases(
    purchase_id=None,
    category=None,
    product=None,
    min_price=None,
    max_price=None,
    date_from=None,
    date_to=None,
    username=None,
):
    """Search purchases that belong to `username` (normal-user dashboard)."""

    if not username:
        return []

    min_price = _to_float(min_price)
    max_price = _to_float(max_price)
    date_from = _to_date(date_from)
    date_to = _to_date(date_to)

    conditions = ["u.username = %s"]
    params = [username]

    if purchase_id not in (None, ""):
        wanted_id = _to_id(purchase_id)
        if wanted_id is None:
            return []           # not a number -> nothing can match
        conditions.append("o.order_id = %s")
        params.append(wanted_id)

    if category:
        conditions.append("p.category = %s")
        params.append(category)

    if product:
        conditions.append("p.name LIKE %s")
        params.append(f"%{escape_like(product)}%")

    if min_price is not None:
        conditions.append("p.price >= %s")
        params.append(min_price)

    if max_price is not None:
        conditions.append("p.price <= %s")
        params.append(max_price)

    if date_from:
        conditions.append("o.order_date >= %s")
        params.append(date_from)

    if date_to:
        conditions.append("o.order_date <= %s")
        params.append(date_to)

    sql = (
        "SELECT " + PURCHASE_COLUMNS + PURCHASE_FROM +
        "WHERE " + " AND ".join(conditions) +
        " ORDER BY o.order_date DESC, o.order_id DESC"
    )

    connection = get_connection()

    try:
        with connection.cursor() as cursor:
            cursor.execute(sql, params)
            rows = cursor.fetchall()

        return [_clean_row(row) for row in rows]

    finally:
        connection.close()


# ----------------------------- ADD PURCHASE ------------------------------

def _clean_input(purchase_data):
    """Returns (product, category, date, price) or None if anything is wrong."""
    product = str(purchase_data.get("product_name", "")).strip()
    category = str(purchase_data.get("category", "")).strip()
    purchase_date = _to_date(purchase_data.get("purchase_date"))

    try:
        price = Decimal(str(purchase_data.get("price", "")))
    except (InvalidOperation, ValueError):
        return None

    if (
        not product
        or len(product) > 32
        or not category
        or not purchase_date
        or not price.is_finite()
        or price < 0
        or price > Decimal("99999999.99")
    ):
        return None
    return product, category, purchase_date, price


def add_purchase(username, purchase_data):
    """
    Creates ONE order row for `username`, in one transaction.
    Returns {"id": new order_id, "price": catalogue price used} or False.
    """
    cleaned = _clean_input(purchase_data)
    if not username or cleaned is None:
        return False
    product, category, purchase_date, price = cleaned

    connection = get_connection()

    try:
        with connection.cursor() as cursor:
            cursor.execute(
                "SELECT user_id FROM users WHERE username = %s", (username,)
            )
            user = cursor.fetchone()
            if user is None:
                connection.rollback()
                return False

            # 1. The product (existing or new).
            product_id, catalogue_price = get_or_create_product(
                cursor, product, category, price
            )

            # 2. The order.
            cursor.execute(
                """
                INSERT INTO orders (user_id, product_id, order_date)
                VALUES (%s, %s, %s)
                """,
                (user["user_id"], product_id, purchase_date),
            )
            order_id = cursor.lastrowid

        connection.commit()
        return {"id": order_id, "price": catalogue_price}

    except Exception:
        connection.rollback()
        raise

    finally:
        connection.close()


# --------------------------- UPDATE PURCHASE -----------------------------

_OWNERSHIP_SQL = """
    SELECT o.order_id
    FROM orders AS o
    JOIN users  AS u ON u.user_id = o.user_id
    WHERE u.username = %s
      AND o.order_id = %s
    FOR UPDATE
"""


def update_purchase(username, purchase_id, purchase_data):
    """
    Update a purchase only if it belongs to the logged-in user.
    Returns {"price": catalogue price of the product} or False.
    """
    purchase_id = _to_id(purchase_id)
    cleaned = _clean_input(purchase_data)

    if not username or purchase_id is None or cleaned is None:
        return False
    product, category, purchase_date, price = cleaned

    connection = get_connection()

    try:
        with connection.cursor() as cursor:
            cursor.execute(_OWNERSHIP_SQL, (username, purchase_id))
            if cursor.fetchone() is None:
                connection.rollback()
                return False

            product_id, catalogue_price = get_or_create_product(
                cursor, product, category, price
            )

            cursor.execute(
                """
                UPDATE orders
                SET product_id = %s, order_date = %s
                WHERE order_id = %s
                """,
                (product_id, purchase_date, purchase_id),
            )

        connection.commit()
        return {"price": catalogue_price}

    except pymysql.IntegrityError:
        connection.rollback()
        return False

    except Exception:
        connection.rollback()
        raise

    finally:
        connection.close()


# --------------------------- REMOVE PURCHASE -----------------------------

def remove_purchase(username, purchase_id):
    """Remove a purchase only if it belongs to the user."""
    purchase_id = _to_id(purchase_id)

    if not username or purchase_id is None:
        return False

    connection = get_connection()

    try:
        with connection.cursor() as cursor:
            cursor.execute(_OWNERSHIP_SQL, (username, purchase_id))
            if cursor.fetchone() is None:
                connection.rollback()
                return False

            cursor.execute(
                "DELETE FROM orders WHERE order_id = %s", (purchase_id,)
            )
            if cursor.rowcount != 1:
                connection.rollback()
                return False

        connection.commit()
        return True

    except Exception:
        connection.rollback()
        raise

    finally:
        connection.close()


# --------------------------- COMBO BOX ------------------------------
def list_products_for_combo():
    """Every product in stock, with its depot, for the /purchase page."""
    conn = get_connection()
    try:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT p.product_id AS id, p.name, p.category, p.price,
                       d.depot_id, d.name AS depot_name,
                       b.quantity AS stock
                FROM belongs AS b
                JOIN products AS p ON p.product_id = b.product_id
                JOIN depots AS d ON d.depot_id = b.depot_id
                WHERE b.quantity > 0
                ORDER BY d.name, p.category, p.name
                """
            )
            rows = cur.fetchall()
        for r in rows:
            r["price"] = float(r["price"])
        return rows
    finally:
        conn.close()

def add_purchase_by_product_id(username, product_id, purchase_date):
    """
    /purchase POST handler. Adds ONE order row for the chosen product.
    Returns {"id": order_id, "price": catalogue_price} or False.
    """
    product_id = _to_id(product_id)
    purchase_date = _to_date(purchase_date)
    if not username or product_id is None or not purchase_date:
        return False

    conn = get_connection()
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT user_id FROM users WHERE username = %s", (username,))
            u = cur.fetchone()
            if u is None:
                conn.rollback()
                return False

            cur.execute("SELECT price FROM products WHERE product_id = %s", (product_id,))
            p = cur.fetchone()
            if p is None:
                conn.rollback()
                return False

            cur.execute(
                "INSERT INTO orders (user_id, product_id, order_date) "
                "VALUES (%s, %s, %s)",
                (u["user_id"], product_id, purchase_date),
            )
            order_id = cur.lastrowid

        conn.commit()
        return {"id": order_id, "price": p["price"]}
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()