"""Project paths independent of the current working directory."""
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
RECIPES_DIR = ROOT / "data" / "recipes"
WEB_DIR = ROOT / "web"
PAGES_DIR = WEB_DIR / "pages"
STATIC_DIR = WEB_DIR / "static"
DATABASE = ROOT / "silpo.db"
CATEGORIES_FILE = ROOT / "categories.txt"
DEVICES_FILE = ROOT / "devices.json"
PUBLIC_ORIGIN_FILE = ROOT / "public-origin.txt"
