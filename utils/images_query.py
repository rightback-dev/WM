"""
Images stored as BLOBs in MySQL.

Keys are whitelisted so /images/<key> can never be used to fetch arbitrary
DB rows. Only these helpers read/write the `images` table.
"""

from utils.db import get_connection

ALLOWED_IMAGE_KEYS = ("site_logo", "login_logo", "register_logo")

MIME_BY_SUFFIX = {
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".gif": "image/gif",
    ".webp": "image/webp",
}

# Keep in sync with the `images` table in app.sql.
CREATE_TABLE_SQL = """
CREATE TABLE IF NOT EXISTS `images` (
  `image_key` varchar(50) NOT NULL,
  `mime_type` varchar(100) NOT NULL,
  `image_data` longblob NOT NULL,
  `updated_at` timestamp NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  PRIMARY KEY (`image_key`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci
"""


def ensure_table():
    """Create the images table if an older DB does not have it yet."""
    conn = get_connection()
    try:
        with conn.cursor() as cur:
            cur.execute(CREATE_TABLE_SQL)
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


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


def upsert_image(image_key, image_data, mime_type):
    """Insert or replace one image. Returns True on success."""
    if image_key not in ALLOWED_IMAGE_KEYS:
        raise ValueError(f"Unknown image key: {image_key}")
    conn = get_connection()
    try:
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO images (image_key, mime_type, image_data)
                VALUES (%s, %s, %s)
                ON DUPLICATE KEY UPDATE
                    mime_type = VALUES(mime_type),
                    image_data = VALUES(image_data),
                    updated_at = CURRENT_TIMESTAMP
                """,
                (image_key, mime_type, image_data),
            )
        conn.commit()
        return True
    except Exception:
        conn.rollback()
        return False
    finally:
        conn.close()
