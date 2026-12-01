"""
Database functions used ONLY by the admin pages.
The routes that call these are protected by @admin_required in main.py.

SQL injection rules followed here:
  * every value  -> %s placeholder + parameters list
  * ORDER BY     -> column and direction come from fixed whitelists below
  * LIMIT/OFFSET -> integers produced by int(), never raw text
"""

from math import ceil

import pymysql

from utils.db import get_connection
from utils.validators import escape_like
from utils.products_query import (
    _to_float,
    _to_date,
    _to_id,
    _clean_row,
    get_or_create_product,
    set_product_price,
    PURCHASE_FROM,
    PURCHASE_COLUMNS,
)

PER_PAGE = 20
ALLOWED_ROLES = ("user", "admin")

# The only ORDER BY columns that can ever reach the SQL text.
SORT_COLUMNS = {
    "id": "o.order_id",
    "product": "p.name",
    "category": "p.category",
    "price": "p.price",
    "date": "o.order_date",
    "owner": "u.username",
}
DEFAULT_SORT = "date"


# ------------------------------ PURCHASES --------------------------------

_SELECT_PURCHASES = (
    "SELECT " + PURCHASE_COLUMNS + ", u.user_id AS owner_id, u.username AS owner"
    + PURCHASE_FROM
)


def admin_search_purchases(filters, sort=DEFAULT_SORT, direction="desc", page=1):
    """
    ALL purchases of ALL users.
    filters: owner ("" | "<user id>"), purchase_id, category, product,
             min_price, max_price, date_from, date_to
    Returns (rows, total_rows, total_pages, page_used).
    """
    conditions = []
    params = []

    owner = str(filters.get("owner") or "")
    if owner.isdigit():
        conditions.append("o.user_id = %s")
        params.append(int(owner))

    purchase_id = filters.get("purchase_id")
    if purchase_id not in (None, ""):
        wanted_id = _to_id(purchase_id)
        if wanted_id is None:
            conditions.append("1 = 0")      # not a number -> nothing matches
        else:
            conditions.append("o.order_id = %s")
            params.append(wanted_id)

    if filters.get("category"):
        conditions.append("p.category = %s")
        params.append(filters["category"])

    if filters.get("product"):
        conditions.append("p.name LIKE %s")
        params.append(f"%{escape_like(filters['product'])}%")

    min_price = _to_float(filters.get("min_price"))
    if min_price is not None:
        conditions.append("p.price >= %s")
        params.append(min_price)

    max_price = _to_float(filters.get("max_price"))
    if max_price is not None:
        conditions.append("p.price <= %s")
        params.append(max_price)

    date_from = _to_date(filters.get("date_from"))
    if date_from:
        conditions.append("o.order_date >= %s")
        params.append(date_from)

    date_to = _to_date(filters.get("date_to"))
    if date_to:
        conditions.append("o.order_date <= %s")
        params.append(date_to)

    where = (" WHERE " + " AND ".join(conditions)) if conditions else ""

    order_column = SORT_COLUMNS.get(sort, SORT_COLUMNS[DEFAULT_SORT])
    order_direction = "ASC" if direction == "asc" else "DESC"

    connection = get_connection()
    try:
        with connection.cursor() as cursor:
            cursor.execute(
                "SELECT COUNT(*) AS n" + PURCHASE_FROM + where,
                params,
            )
            total = cursor.fetchone()["n"]

            pages = max(1, ceil(total / PER_PAGE))
            page = min(max(int(page), 1), pages)
            offset = (page - 1) * PER_PAGE

            cursor.execute(
                _SELECT_PURCHASES
                + where
                + f" ORDER BY {order_column} {order_direction}, o.order_id DESC"
                + " LIMIT %s OFFSET %s",
                params + [PER_PAGE, offset],
            )
            rows = [_clean_row(r) for r in cursor.fetchall()]

        return rows, total, pages, page
    finally:
        connection.close()


def admin_get_purchase(purchase_id):
    purchase_id = _to_id(purchase_id)
    if purchase_id is None:
        return None

    connection = get_connection()
    try:
        with connection.cursor() as cursor:
            cursor.execute(
                _SELECT_PURCHASES + " WHERE o.order_id = %s",
                (purchase_id,),
            )
            row = cursor.fetchone()
        return _clean_row(row) if row else None
    finally:
        connection.close()


def admin_add_purchase(owner_id, data):
    """
    data = output of validate_purchase_fields().
    Returns {"id": new order_id, "price_changed_from": old price or None}
    or None if the owner does not exist.
    """
    connection = get_connection()
    try:
        with connection.cursor() as cursor:
            cursor.execute("SELECT user_id FROM users WHERE user_id = %s", (owner_id,))
            if cursor.fetchone() is None:
                connection.rollback()
                return None

            product_id, _ = get_or_create_product(
                cursor, data["product_name"], data["category"], data["price"]
            )
            # An admin decides the catalogue price.
            old_price = set_product_price(cursor, product_id, data["price"])

            cursor.execute(
                """
                INSERT INTO orders (user_id, product_id, order_date)
                VALUES (%s, %s, %s)
                """,
                (owner_id, product_id, data["purchase_date"]),
            )
            order_id = cursor.lastrowid

        connection.commit()
        return {"id": order_id, "price_changed_from": old_price}
    except Exception:
        connection.rollback()
        raise
    finally:
        connection.close()


def admin_update_purchase(purchase_id, data, owner_id):
    """
    Edits any purchase and (re)assigns its owner.
    Returns {"price_changed_from": old price or None}, or None on failure.
    """
    purchase_id = _to_id(purchase_id)
    if purchase_id is None:
        return None

    connection = get_connection()
    try:
        with connection.cursor() as cursor:
            cursor.execute(
                "SELECT order_id FROM orders WHERE order_id = %s FOR UPDATE",
                (purchase_id,),
            )
            if cursor.fetchone() is None:
                connection.rollback()
                return None

            cursor.execute("SELECT user_id FROM users WHERE user_id = %s", (owner_id,))
            if cursor.fetchone() is None:
                connection.rollback()
                return None

            product_id, _ = get_or_create_product(
                cursor, data["product_name"], data["category"], data["price"]
            )
            old_price = set_product_price(cursor, product_id, data["price"])

            cursor.execute(
                """
                UPDATE orders
                SET product_id = %s, order_date = %s, user_id = %s
                WHERE order_id = %s
                """,
                (product_id, data["purchase_date"], owner_id, purchase_id),
            )
        connection.commit()
        return {"price_changed_from": old_price}
    except pymysql.IntegrityError:
        connection.rollback()
        return None
    except Exception:
        connection.rollback()
        raise
    finally:
        connection.close()


def admin_remove_purchase(purchase_id):
    """Deletes ANY purchase (one order row). True/False."""
    purchase_id = _to_id(purchase_id)
    if purchase_id is None:
        return False

    connection = get_connection()
    try:
        with connection.cursor() as cursor:
            cursor.execute(
                "DELETE FROM orders WHERE order_id = %s", (purchase_id,)
            )
            deleted = cursor.rowcount == 1
        connection.commit()
        return deleted
    except Exception:
        connection.rollback()
        raise
    finally:
        connection.close()


# -------------------------------- USERS ----------------------------------

def list_users():
    """All users with how many purchases (orders) each one owns."""
    connection = get_connection()
    try:
        with connection.cursor() as cursor:
            cursor.execute(
                """
                SELECT u.user_id AS id, u.username, u.email, u.role,
                       u.email_verified, COUNT(o.order_id) AS purchases
                FROM users AS u
                LEFT JOIN orders AS o ON o.user_id = u.user_id
                GROUP BY u.user_id, u.username, u.email, u.role, u.email_verified
                ORDER BY u.username
                """
            )
            return cursor.fetchall()
    finally:
        connection.close()


def set_user_role(user_id, role, acting_user_id):
    """Returns (ok, message). An admin cannot change his own role."""
    if role not in ALLOWED_ROLES:
        return False, "Invalid role."
    if user_id == acting_user_id:
        return False, "You cannot change your own role."

    connection = get_connection()
    try:
        with connection.cursor() as cursor:
            cursor.execute("SELECT user_id FROM users WHERE user_id = %s", (user_id,))
            if cursor.fetchone() is None:
                return False, "User not found."
            cursor.execute(
                "UPDATE users SET role = %s WHERE user_id = %s", (role, user_id)
            )
        connection.commit()
        return True, "Role updated."
    except Exception:
        connection.rollback()
        raise
    finally:
        connection.close()


def delete_user(user_id, acting_user_id):
    """
    Deletes a user AND all of his orders (ON DELETE CASCADE removes them).
    Returns (ok, message).
    """
    if user_id == acting_user_id:
        return False, "You cannot delete your own account."

    connection = get_connection()
    try:
        with connection.cursor() as cursor:
            cursor.execute(
                "SELECT user_id FROM users WHERE user_id = %s FOR UPDATE",
                (user_id,),
            )
            if cursor.fetchone() is None:
                connection.rollback()
                return False, "User not found."

            cursor.execute("DELETE FROM users WHERE user_id = %s", (user_id,))
        connection.commit()
        return True, "User and their purchases deleted."
    except Exception:
        connection.rollback()
        raise
    finally:
        connection.close()