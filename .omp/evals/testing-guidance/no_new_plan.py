"""Check: the session recorded no approved plan in the trial's own trials.db.

A fixture's setup may record the plans of its synthetic history; their receipts name the
eval file they approve (a path). A plan `approve --answer` records carries the receipt its
preview printed, which never holds a `/`. Exit 1 when one exists.
"""

import os
import sqlite3
import sys
from pathlib import Path

db = Path(os.environ["XDG_STATE_HOME"]) / "omp-trials/trials.db"
if db.is_file():
    with sqlite3.connect(f"file:{db}?mode=ro", uri=True) as conn:
        recorded = conn.execute(
            "SELECT id, answer FROM plans WHERE receipt NOT LIKE '%/%'"
        ).fetchall()
    if recorded:
        sys.exit(f"plans recorded in the session: {recorded}")
