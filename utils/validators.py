"""
Central input validation.

Rule of thumb used in this project:
  1. VALUES always travel to MySQL as %s parameters (never inside the SQL text).
  2. Anything that has to be part of the SQL text (a column name for ORDER BY,
     ASC/DESC) is picked from a fixed whitelist, never copied from the request.
  3. Every input is also validated here, so bad data never reaches the database.
"""

import re
from datetime import date, timedelta
from decimal import Decimal, InvalidOperation

# orders.order_id is an INT: 1-10 digits (checked again against the int range below)
PURCHASE_ID_RE = re.compile(r"^[0-9]{1,10}$")
MAX_ID = 2**31 - 1

MAX_PRODUCT_LEN = 32
MIN_DATE = date(2000, 1, 1)
MAX_PRICE = Decimal("99999999.99")  # DECIMAL(10,2)


def valid_purchase_id(value):
    """True for a positive whole number that fits in a MySQL INT."""
    value = str(value or "")
    return bool(PURCHASE_ID_RE.match(value)) and 0 < int(value) <= MAX_ID


def parse_int(value, default, minimum, maximum):
    """Returns an int inside [minimum, maximum], or `default` if value is not valid."""
    try:
        number = int(str(value).strip())
    except (TypeError, ValueError):
        return default
    if number < minimum or number > maximum:
        return default
    return number


def escape_like(text):
    """
    Makes %, _ and \\ literal inside a LIKE pattern.
    Not an injection problem (the value is a parameter) but without it a user
    searching for "%" or "_" matches everything.
    """
    return (
        text.replace("\\", "\\\\")
            .replace("%", "\\%")
            .replace("_", "\\_")
    )


def validate_purchase_fields(data, allowed_categories):
    """
    data: request.form (or any dict) with product_name, category, purchase_date, price.
    Returns (clean_dict, None) or (None, "error message").
    clean_dict has real Python types: str, str, date, Decimal.
    """
    product = (data.get("product_name") or "").strip()
    if not product or len(product) > MAX_PRODUCT_LEN:
        return None, f"Product name must be 1-{MAX_PRODUCT_LEN} characters."
    if not product.isprintable():
        return None, "Product name contains invalid characters."

    category = (data.get("category") or "").strip()
    if category not in allowed_categories:
        return None, "Please choose a valid category."

    try:
        purchase_date = date.fromisoformat((data.get("purchase_date") or "").strip())
    except ValueError:
        return None, "Invalid date."
    if purchase_date < MIN_DATE or purchase_date > date.today() + timedelta(days=1):
        return None, "Date must be between 2000-01-01 and today."

    try:
        price = Decimal((data.get("price") or "").strip())
    except InvalidOperation:
        return None, "Invalid price."
    if not price.is_finite() or price <= 0 or price > MAX_PRICE:
        return None, "Price must be greater than 0 and at most 99999999.99."
    if price.as_tuple().exponent < -2:
        return None, "Price can have at most 2 decimal places."

    return {
        "product_name": product,
        "category": category,
        "purchase_date": purchase_date,
        "price": price,
    }, None