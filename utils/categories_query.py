import json
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
CATEGORY_FILE = BASE_DIR / "static" / "json" / "categories.json"


def load_categories():
    if not CATEGORY_FILE.exists():
        return {"categories": {}}

    with CATEGORY_FILE.open("r", encoding="utf-8") as file:
        return json.load(file)

def save_categories(ids):
    CATEGORY_FILE.parent.mkdir(parents=True, exist_ok=True) # Creates the directories and the file if they do not exist

    with CATEGORY_FILE.open("w", encoding="utf-8") as file:
        json.dump(ids, file, indent=4)

def get_categories():
    categories = load_categories()
    return categories
