"""
Images stored as BLOBs in MySQL.

Keys are whitelisted so /images/<key> can never be used to fetch arbitrary
DB rows. Only these helpers read/write the `images` table.
"""

from utils.db import get_connection

ALLOWED_IMAGE_KEYS = ("site_logo", "login_logo", "register_logo")

def has_image(image_key):
    """Cheap existence check that does not transfer the BLOB."""
    if image_key not in ALLOWED_IMAGE_KEYS:
        return False
    conn = get_connection()
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT 1 FROM images WHERE image_key = %s", (image_key,))
            return cur.fetchone() is not None
    finally:
        conn.close()


def get_image(image_key):
    """Returns {'mime_type': str, 'image_data': bytes}, or None."""
    if image_key not in ALLOWED_IMAGE_KEYS:
        return None
    conn = get_connection()
    try:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT mime_type, image_data FROM images WHERE image_key = %s",
                (image_key,),
            )
            return cur.fetchone()
    finally:
        conn.close()
