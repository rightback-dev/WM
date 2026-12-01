"""
Small helpers for passwords and usernames.
Put this file in the utils folder (or next to main.py).
"""

import re
import bcrypt

MIN_PASSWORD_LENGTH = 8
MAX_PASSWORD_BYTES = 72  # bcrypt cannot use more than 72 bytes

# 3-32 characters: letters, numbers, dot, underscore, dash
USERNAME_RE = re.compile(r"^[A-Za-z0-9_.-]{3,32}$")


def normalize_username(username):
    """Removes spaces around the name and makes it lowercase ('Mario ' -> 'mario')."""
    return (username or "").strip().lower()


def validate_username(username):
    """
    Call it AFTER normalize_username().
    Returns an error message if the username is not acceptable,
    or None if it is fine.
    """
    if not username:
        return "Username is required."
    if not USERNAME_RE.match(username):
        return "Username must be 3-32 characters: letters, numbers, . _ -"
    return None


def validate_password(password):
    if len(password) < MIN_PASSWORD_LENGTH:
        return f"Password must be at least {MIN_PASSWORD_LENGTH} characters."
    # bcrypt counts BYTES, not characters ('é' is 2 bytes, an emoji is 4)
    if len(password.encode("utf-8")) > MAX_PASSWORD_BYTES:
        return "Password is too long (maximum 72 bytes, about 72 simple characters)."
    if "\x00" in password:
        return "Password contains an invalid character."
    return None


def hash_password(password):
    """Returns the bcrypt hash as a string, ready to save in users.json."""
    hashed = bcrypt.hashpw(password.encode("utf-8"), bcrypt.gensalt())
    return hashed.decode("utf-8")


# A fake hash, used when the username doesn't exist, so that login takes
# the same time for real and fake usernames.
_DUMMY_HASH = bcrypt.hashpw(b"dummy-password", bcrypt.gensalt())


def check_password(password, stored_hash):
    """
    True if the password matches stored_hash.
    Pass stored_hash=None when the user doesn't exist: it returns False.
    """
    password_bytes = (password or "").encode("utf-8")

    # Too long (or empty) can never match, and bcrypt would raise an error.
    if not password_bytes or len(password_bytes) > MAX_PASSWORD_BYTES:
        return False

    hash_bytes = stored_hash.encode("utf-8") if stored_hash else _DUMMY_HASH

    try:
        matches = bcrypt.checkpw(password_bytes, hash_bytes)
    except ValueError:
        matches = False

    return matches and stored_hash is not None