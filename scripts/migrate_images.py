"""
One-time migration: copy the existing static images into MySQL as BLOBs.

Run from anywhere:  python /path/to/WM/scripts/migrate_images.py
Needs the DB_* values in the repo-root .env; the images table is created
automatically for databases imported before app.sql gained that table.
"""

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from utils.images_query import (  # noqa: E402
    MIME_BY_SUFFIX,
    ensure_table,
    upsert_image,
)

# image_key -> file relative to the repo root
SOURCES = {
    "site_logo": "static/images/_logo.png",
    "dashboard": "static/images/_dashboard.png",
}


def main():
    try:
        ensure_table()
    except KeyError as exc:
        raise SystemExit(
            f"Missing DB setting {exc} in {ROOT / '.env'}; fill in the DB_* values first."
        ) from exc

    for image_key, relative_path in SOURCES.items():
        path = ROOT / relative_path
        if not path.is_file():
            print(f"SKIP {image_key}: {path} not found")
            continue

        mime_type = MIME_BY_SUFFIX.get(path.suffix.lower(), "application/octet-stream")
        if upsert_image(image_key, path.read_bytes(), mime_type):
            print(f"OK   {image_key}: {path.stat().st_size} bytes ({mime_type})")
        else:
            print(f"FAIL {image_key}: database write failed")


if __name__ == "__main__":
    main()
