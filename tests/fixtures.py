"""Use an optional local catalog fixture in tests, never the working DB directly."""
import os
from pathlib import Path
import sqlite3

from catalog.paths import DATABASE

FIXTURE_DB = Path(os.environ.get("SILPO_TEST_DB", DATABASE)).resolve()


def copy_catalog(target):
    source = sqlite3.connect(FIXTURE_DB.as_uri() + "?mode=ro", uri=True)
    dest = sqlite3.connect(target)
    try:
        source.backup(dest)
    finally:
        dest.close()
        source.close()
    return target
