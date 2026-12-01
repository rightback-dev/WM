from datetime import datetime, timedelta

import pymysql

from utils.db import get_connection


def get_user(username):
    connection = get_connection()
    try:
        with connection.cursor() as cursor:
            cursor.execute(
                """
                SELECT user_id AS id, username, password_hash, role, email, email_verified
                FROM users
                WHERE username = %s
                """,
                (username,)
            )
            return cursor.fetchone()
    finally:
        connection.close()

def verify_user_email(email):

    connection = get_connection()

    try:
        with connection.cursor() as cursor:
            cursor.execute(
                """
                UPDATE users
                SET email_verified = TRUE
                WHERE email = %s
                """,
                (email,)
            )

            updated = cursor.rowcount > 0

        connection.commit()
        return updated

    except Exception:
        connection.rollback()
        raise

    finally:
        connection.close()

def create_user(username, password_hash, email):
    connection = get_connection()
    try:
        with connection.cursor() as cursor:
            cursor.execute(
                """
                INSERT INTO users (
                    username,
                    password_hash,
                    email,
                    email_verified
                )
                VALUES (%s, %s, %s, FALSE)
                """,
                (username, password_hash, email)
            )
        connection.commit()
        return True
    except pymysql.IntegrityError:
        connection.rollback()
        return False
    except Exception:
        connection.rollback()
        raise
    finally:
        connection.close()


def update_password(username, password_hash):
    connection = get_connection()
    try:
        with connection.cursor() as cursor:
            cursor.execute(
                """
                UPDATE users
                SET password_hash = %s
                WHERE username = %s
                """,
                (password_hash, username)
            )
            updated = cursor.rowcount > 0

        connection.commit()
        return updated
    except Exception:
        connection.rollback()
        raise
    finally:
        connection.close()


def get_user_by_id(user_id):
    connection = get_connection()
    try:
        with connection.cursor() as cursor:
            cursor.execute(
                """
                SELECT user_id AS id, username, role, email, email_verified
                FROM users WHERE user_id = %s
                """,
                (user_id,)
            )
            return cursor.fetchone()
    finally:
        connection.close()


def update_username(user_id, username):
    connection = get_connection()
    try:
        with connection.cursor() as cursor:
            cursor.execute(
                "UPDATE users SET username = %s WHERE user_id = %s",
                (username, user_id)
            )
            updated = cursor.rowcount > 0
        connection.commit()
        return updated
    except pymysql.IntegrityError:
        connection.rollback()
        return False
    except Exception:
        connection.rollback()
        raise
    finally:
        connection.close()


def update_email(user_id, email):
    """Changing email always resets verification (a new link must be used)."""
    connection = get_connection()
    try:
        with connection.cursor() as cursor:
            cursor.execute(
                """
                UPDATE users SET email = %s, email_verified = FALSE
                WHERE user_id = %s
                """,
                (email, user_id)
            )
            updated = cursor.rowcount > 0
        connection.commit()
        return updated
    except pymysql.IntegrityError:
        connection.rollback()
        return False
    except Exception:
        connection.rollback()
        raise
    finally:
        connection.close()


def delete_account(user_id):
    """Permanently removes the user; orders are removed by ON DELETE CASCADE."""
    connection = get_connection()
    try:
        with connection.cursor() as cursor:
            cursor.execute("DELETE FROM users WHERE user_id = %s", (user_id,))
            deleted = cursor.rowcount > 0
        connection.commit()
        return deleted
    except Exception:
        connection.rollback()
        raise
    finally:
        connection.close()


def ensure_code_columns():
    """One-time migration for databases imported before the code columns existed."""
    connection = get_connection()
    try:
        with connection.cursor() as cursor:
            cursor.execute(
                """
                SELECT COLUMN_NAME FROM information_schema.COLUMNS
                WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'users'
                """
            )
            columns = {row["COLUMN_NAME"] for row in cursor.fetchall()}
            additions = (
                ("email_code", "ADD COLUMN `email_code` varchar(6) DEFAULT NULL"),
                ("email_code_expires", "ADD COLUMN `email_code_expires` datetime DEFAULT NULL"),
                ("delete_code", "ADD COLUMN `delete_code` varchar(6) DEFAULT NULL"),
                ("delete_code_expires", "ADD COLUMN `delete_code_expires` datetime DEFAULT NULL"),
            )
            for name, ddl in additions:
                if name not in columns:
                    cursor.execute(f"ALTER TABLE users {ddl}")
        connection.commit()
    except Exception:
        connection.rollback()
        raise
    finally:
        connection.close()


def code_expiry(minutes=15):
    return datetime.now() + timedelta(minutes=minutes)


def set_email_code(email, code, expires_at):
    ensure_code_columns()
    connection = get_connection()
    try:
        with connection.cursor() as cursor:
            cursor.execute(
                """
                UPDATE users SET email_code = %s, email_code_expires = %s
                WHERE email = %s
                """,
                (code, expires_at, email)
            )
        connection.commit()
    except Exception:
        connection.rollback()
        raise
    finally:
        connection.close()


def verify_email_code(username, code):
    """Checks the 6-digit code and marks the account verified in one transaction."""
    ensure_code_columns()
    connection = get_connection()
    try:
        with connection.cursor() as cursor:
            cursor.execute(
                """
                SELECT user_id AS id FROM users
                WHERE username = %s AND email_code = %s
                  AND email_code_expires > %s
                """,
                (username, code, datetime.now())
            )
            row = cursor.fetchone()
            if not row:
                connection.rollback()
                return False
            cursor.execute(
                """
                UPDATE users SET email_verified = TRUE,
                    email_code = NULL, email_code_expires = NULL
                WHERE user_id = %s
                """,
                (row["id"],)
            )
        connection.commit()
        return True
    except Exception:
        connection.rollback()
        raise
    finally:
        connection.close()


def set_delete_code(user_id, code, expires_at):
    ensure_code_columns()
    connection = get_connection()
    try:
        with connection.cursor() as cursor:
            cursor.execute(
                """
                UPDATE users SET delete_code = %s, delete_code_expires = %s
                WHERE user_id = %s
                """,
                (code, expires_at, user_id)
            )
        connection.commit()
    except Exception:
        connection.rollback()
        raise
    finally:
        connection.close()


def clear_delete_code(user_id):
    ensure_code_columns()
    connection = get_connection()
    try:
        with connection.cursor() as cursor:
            cursor.execute(
                """
                UPDATE users SET delete_code = NULL, delete_code_expires = NULL
                WHERE user_id = %s
                """,
                (user_id,)
            )
        connection.commit()
    except Exception:
        connection.rollback()
        raise
    finally:
        connection.close()


def verify_delete_code(user_id, code):
    ensure_code_columns()
    connection = get_connection()
    try:
        with connection.cursor() as cursor:
            cursor.execute(
                """
                SELECT user_id AS id FROM users
                WHERE user_id = %s AND delete_code = %s
                  AND delete_code_expires > %s
                """,
                (user_id, code, datetime.now())
            )
            valid = cursor.fetchone() is not None
            if valid:
                cursor.execute(
                    """
                    UPDATE users SET delete_code = NULL, delete_code_expires = NULL
                    WHERE user_id = %s
                    """,
                    (user_id,)
                )
        connection.commit()
        return valid
    except Exception:
        connection.rollback()
        raise
    finally:
        connection.close()
