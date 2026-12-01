"""Depot listing, searching, and stock management."""
from datetime import date

from utils.db import get_connection


def list_depots(search_term=None):
    """All depots (or filtered by product name), with a count of stocked products."""
    conn = get_connection()
    try:
        with conn.cursor() as cur:
            if search_term:
                # Join with products and belongs to filter by product name
                query = """
                    SELECT DISTINCT d.depot_id AS id, d.name, d.city,
                           (SELECT COUNT(DISTINCT b2.product_id) FROM belongs b2 WHERE b2.depot_id = d.depot_id AND b2.quantity > 0) AS products
                    FROM depots AS d
                    JOIN belongs AS b ON b.depot_id = d.depot_id
                    JOIN products AS p ON p.product_id = b.product_id
                    WHERE b.quantity > 0 AND p.name LIKE %s
                    ORDER BY d.name
                """
                cur.execute(query, (f"%{search_term}%",))
            else:
                # Standard query (all depots)
                query = """
                    SELECT d.depot_id AS id, d.name, d.city,
                           COUNT(b.product_id) AS products
                    FROM depots AS d
                    LEFT JOIN belongs AS b
                           ON b.depot_id = d.depot_id AND b.quantity > 0
                    GROUP BY d.depot_id, d.name, d.city
                    ORDER BY d.name
                """
                cur.execute(query)
            
            return cur.fetchall()
    finally:
        conn.close()


def get_depot(depot_id):
    conn = get_connection()
    try:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT depot_id AS id, name, city "
                "FROM depots WHERE depot_id = %s",
                (depot_id,),
            )
            return cur.fetchone()
    finally:
        conn.close()


def list_depot_products(depot_id, search_term=None):
    """Products with stock > 0 inside a specific depot, optionally filtered by name."""
    conn = get_connection()
    try:
        with conn.cursor() as cur:
            if search_term:
                cur.execute(
                    """
                    SELECT p.product_id AS id, p.name, p.category, p.price,
                           b.quantity
                    FROM belongs AS b
                    JOIN products AS p ON p.product_id = b.product_id
                    WHERE b.depot_id = %s AND b.quantity > 0 AND p.name LIKE %s
                    ORDER BY p.category, p.name
                    """,
                    (depot_id, f"%{search_term}%")
                )
            else:
                cur.execute(
                    """
                    SELECT p.product_id AS id, p.name, p.category, p.price,
                           b.quantity
                    FROM belongs AS b
                    JOIN products AS p ON p.product_id = b.product_id
                    WHERE b.depot_id = %s AND b.quantity > 0
                    ORDER BY p.category, p.name
                    """,
                    (depot_id,)
                )
            rows = cur.fetchall()
        for r in rows:
            r["price"] = float(r["price"])
        return rows
    finally:
        conn.close()


def buy_from_depot(username, depot_id, product_id, quantity=1):
    """
    Creates ONE order for `username`, decrements stock in this depot.
    Atomic: the UPDATE ... WHERE quantity >= %s makes the check safe.
    Returns {"id": order_id} on success, or None.
    """
    if not username or not depot_id or not product_id or quantity < 1:
        return None

    conn = get_connection()
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT user_id FROM users WHERE username = %s", (username,))
            user = cur.fetchone()
            if user is None:
                conn.rollback()
                return None

            cur.execute(
                """
                UPDATE belongs
                SET quantity = quantity - %s
                WHERE product_id = %s AND depot_id = %s AND quantity >= %s
                """,
                (quantity, product_id, depot_id, quantity),
            )
            if cur.rowcount != 1:
                conn.rollback()
                return None

            cur.execute(
                "INSERT INTO orders (user_id, product_id, order_date, quantity) "
                "VALUES (%s, %s, %s, %s)",
                (user["user_id"], product_id, date.today(), quantity),
            )
            order_id = cur.lastrowid

        conn.commit()
        return {"id": order_id}
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def create_depot(name, city):
    """Creates a new, empty depot."""
    conn = get_connection()
    try:
        with conn.cursor() as cur:
            cur.execute(
                "INSERT INTO depots (name, city) VALUES (%s, %s)",
                (name, city)
            )
        conn.commit()
        return True
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def add_product_to_depot(conn, depot_id, product_id, quantity):
    """Adds a product to a depot's stock. If it exists, it adds to the quantity."""
    try:
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO belongs (product_id, depot_id, quantity)
                VALUES (%s, %s, %s)
                ON DUPLICATE KEY UPDATE quantity = quantity + VALUES(quantity)
                """,
                (product_id, depot_id, quantity)
            )
        conn.commit()
        return True
    except Exception:
        conn.rollback()
        raise


def update_depot_stock(depot_id, product_id, action, amount):
    """
    action can be 'add', 'remove', or 'delete'.
    'amount' is ignored if action is 'delete'.
    """
    conn = get_connection()
    try:
        with conn.cursor() as cur:
            if action == 'delete':
                cur.execute(
                    "DELETE FROM belongs WHERE depot_id = %s AND product_id = %s",
                    (depot_id, product_id)
                )
            elif action == 'add':
                cur.execute(
                    "UPDATE belongs SET quantity = quantity + %s WHERE depot_id = %s AND product_id = %s",
                    (amount, depot_id, product_id)
                )
            elif action == 'remove':
                cur.execute(
                    "UPDATE belongs SET quantity = GREATEST(0, quantity - %s) WHERE depot_id = %s AND product_id = %s",
                    (amount, depot_id, product_id)
                )
        conn.commit()
        return True
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def update_product_price(product_id, new_price):
    """Updates the catalogue price of a product."""
    conn = get_connection()
    try:
        with conn.cursor() as cur:
            cur.execute(
                "UPDATE products SET price = %s WHERE product_id = %s",
                (new_price, product_id)
            )
        conn.commit()
        return True
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def list_all_products():
    """Returns all products in the catalogue, regardless of stock."""
    conn = get_connection()
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT product_id AS id, name, category, price FROM products ORDER BY name")
            return cur.fetchall()
    finally:
        conn.close()