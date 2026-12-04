"""Check the database against the saved source data. Prints a PASS/FAIL report.

Usage: python3 verify.py
Compares, from the cached/sample JSON files:
  - games per date   (scoreboard final games = games stored + games skipped)
  - players per game (box score player rows = stored player-stat rows)
  - plays per game   (play-by-play entries = stored play rows)
  - team totals      (kills/digs/assists/aces/service errors per team-game)
"""
import json
import os
import sqlite3
import sys
from pathlib import Path

HERE = Path(__file__).parent
CACHE, SAMPLES = HERE / "cache", HERE / "samples"
conn = sqlite3.connect(os.environ.get("VOLLEYBALL_DB") or HERE / "volleyball.db")
fails = 0


def check(label, expected, actual):
    global fails
    ok = expected == actual
    fails += not ok
    print(f"  {'PASS' if ok else 'FAIL'}  {label}: source={expected} db={actual}")


def source(gid, kind):
    for d in (CACHE, SAMPLES):
        f = d / f"{gid}_{kind}.json"
        if f.exists():
            return json.loads(f.read_text())


print("Games per date")
for f in sorted(CACHE.glob("scoreboard_*.json")):
    date = f.stem.split("_")[1]
    n = sum(g["game"]["gameState"] == "final" for g in json.loads(f.read_text())["games"])
    stored = conn.execute("SELECT COUNT(*) FROM games WHERE game_date=?", (date,)).fetchone()[0]
    skipped = conn.execute("SELECT COUNT(*) FROM skipped_games WHERE game_date=?", (date,)).fetchone()[0]
    check(f"{date} final games (stored + skipped)", n, stored + skipped)

games = [r[0] for r in conn.execute("SELECT game_id FROM games ORDER BY game_id")]
print(f"\nPlayers, plays and stats for {len(games)} games")
for gid in games:
    box, pbp = source(gid, "boxscore"), source(gid, "play-by-play")
    if not box or not pbp:
        check(f"game {gid} source file present", True, False)
        continue
    rows = [(tb["teamId"], p) for tb in box["teamBoxscore"] for p in tb["playerStats"]]
    check(f"game {gid} players", len(rows), conn.execute("SELECT COUNT(*) FROM player_game_stats WHERE game_id=?", (gid,)).fetchone()[0])
    plays = sum(len(e["plays"]) for per in pbp["periods"] for e in per["playbyplayStats"])
    check(f"game {gid} plays", plays, conn.execute("SELECT COUNT(*) FROM plays WHERE game_id=?", (gid,)).fetchone()[0])
    for tb in box["teamBoxscore"]:
        src = tuple(sum(int(float(p[k])) for p in tb["playerStats"]) for k in ("kills", "digs", "assists", "serviceAces", "serviceErrors"))
        db = conn.execute(
            "SELECT SUM(kills),SUM(digs),SUM(assists),SUM(service_aces),SUM(service_errors) "
            "FROM player_game_stats WHERE game_id=? AND team_id=?", (gid, int(tb["teamId"]))).fetchone()
        if src != tuple(db):
            check(f"game {gid} team {tb['teamId']} totals", src, tuple(db))

print(f"\nTotals in DB: {conn.execute('select count(*) from teams').fetchone()[0]} teams, "
      f"{len(games)} games, {conn.execute('select count(*) from players').fetchone()[0]} players, "
      f"{conn.execute('select count(*) from player_game_stats').fetchone()[0]} stat rows, "
      f"{conn.execute('select count(*) from plays').fetchone()[0]} plays, "
      f"{conn.execute('select count(*) from skipped_games').fetchone()[0]} skipped")
print("RESULT:", "PASS" if not fails else f"FAIL ({fails} problems)")
sys.exit(1 if fails else 0)
