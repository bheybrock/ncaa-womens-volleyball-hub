"""Shrink the full database into a small "seed" file for the nightly job.

Usage: python3 scripts/make_seed.py [source.db] [output.db.gz]

The nightly GitHub job needs the existing data but not the ~1 million raw play-by-play
lines (they are only used while estimating a game, and old games are already done).
This copies the database, drops those lines and the notes column, and compresses it.
The original database is never changed.
"""
import gzip
import os
import shutil
import sqlite3
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent.parent
src = Path(sys.argv[1]) if len(sys.argv) > 1 else HERE / "pipeline" / "volleyball.db"
dst = Path(sys.argv[2]) if len(sys.argv) > 2 else HERE / "volleyball-seed.db.gz"

with tempfile.TemporaryDirectory() as tmp:
    work = Path(tmp) / "seed.db"
    a, b = sqlite3.connect(f"file:{src.resolve()}?mode=ro", uri=True), sqlite3.connect(work)
    a.backup(b)
    a.close()
    b.execute("CREATE TABLE IF NOT EXISTS game_set_scores (game_id INTEGER, set_number INTEGER, home_pts INTEGER, away_pts INTEGER, PRIMARY KEY (game_id, set_number))")
    b.execute("""INSERT OR REPLACE INTO game_set_scores SELECT game_id, set_number, MAX(home_score), MAX(visitor_score)
                 FROM plays WHERE home_score IS NOT NULL AND set_number IS NOT NULL GROUP BY game_id, set_number""")
    b.execute("DELETE FROM plays")
    b.execute("DELETE FROM play_position_estimates WHERE action NOT IN ('kill', 'assist')")
    b.execute("UPDATE play_position_estimates SET notes = NULL")
    b.commit()
    b.execute("VACUUM")
    b.close()
    with open(work, "rb") as f_in, gzip.open(dst, "wb", compresslevel=9) as f_out:
        shutil.copyfileobj(f_in, f_out)
print(f"Wrote {dst} ({os.path.getsize(dst) / 1e6:.1f} MB)")
