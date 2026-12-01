"""
One single place that knows how to connect to MySQL.
(Before, get_connection() was copy-pasted in users_query.py and products_query.py
with different defaults.)
"""

import os
from pathlib import Path

import pymysql
from dotenv import load_dotenv

load_dotenv(Path(__file__).resolve().parent.parent / ".env")


def get_connection():
    # os.environ[...] (not getenv) -> the app fails loudly at startup if a
    # variable is missing instead of silently using a wrong default host.
    return pymysql.connect(
        host=os.environ["DB_HOST"],
        port=int(os.getenv("DB_PORT", "3306")),
        user=os.environ["DB_USER"],
        password=os.environ["DB_PASSWORD"],
        database=os.getenv("DB_NAME", "app"),
        charset="utf8mb4",
        cursorclass=pymysql.cursors.DictCursor,
        autocommit=False,
    )
