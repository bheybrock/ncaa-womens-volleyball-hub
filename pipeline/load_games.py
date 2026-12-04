"""Load NCAA women's volleyball games into a local SQLite database.

Usage:
  python3 load_games.py --sample                      # load the S1 sample match (no internet)
  python3 load_games.py --start 2025-11-17 --days 7   # load a week of D1 games

Polite by design: 2s between web requests, every response cached in cache/,
and games already in the database are skipped, so re-running resumes safely.
"""
import argparse
import datetime as dt
import json
import sqlite3
import time
import http.client
import urllib.error
import urllib.request
from pathlib import Path

BASE = "https://ncaa-api.henrygd.me"
HERE = Path(__file__).parent
CACHE = HERE / "cache"
DB_PATH = HERE / "volleyball.db"
SAMPLES = HERE / "samples"
DELAY = 2
UA = "volleyball-probe/0.1 (personal learning project)"


def fetch(path, cache_name, cache_ok=True):
    """Return JSON for `path`, using the cache when possible. Returns None on 404."""
    f = CACHE / cache_name
    if cache_ok and f.exists():
        return json.loads(f.read_text())
    req = urllib.request.Request(BASE + path, headers={"User-Agent": UA})
    try:
        for attempt in range(3):
            try:
                with urllib.request.urlopen(req, timeout=30) as r:
                    data = json.load(r)
                break
            except urllib.error.HTTPError as e:
                if e.code == 404:
                    return None
                if attempt == 2:
                    raise
                time.sleep(DELAY * 5 * (attempt + 1))  # back off on 429/5xx
            except (urllib.error.URLError, http.client.HTTPException, OSError):
                if attempt == 2:
                    raise
                time.sleep(DELAY * 5)
    finally:
        time.sleep(DELAY)
    CACHE.mkdir(exist_ok=True)
    f.write_text(json.dumps(data))
    return data


def num(v, cast=int):
    try:
        return cast(float(v))
    except (TypeError, ValueError):
        return None


def init_db(conn):
    conn.executescript((HERE / "schema.sql").read_text())


def upsert_team(conn, t):
    conn.execute(
        "INSERT INTO teams(team_id,seo_name,name_short,name_full,mascot,color) VALUES(?,?,?,?,?,?) "
        "ON CONFLICT(team_id) DO UPDATE SET seo_name=excluded.seo_name,name_short=excluded.name_short,"
        "name_full=excluded.name_full,mascot=excluded.mascot,color=excluded.color",
        (int(t["teamId"]), t.get("seoname"), t.get("nameShort"), t.get("nameFull"), t.get("teamName"), t.get("color")),
    )


def store_game(conn, box, pbp, game_date, start_epoch=None, home_sets=None, away_sets=None):
    gid = int(box["contestId"])
    home = next(t for t in box["teams"] if t["isHome"])
    away = next(t for t in box["teams"] if not t["isHome"])
    with conn:  # one transaction per game: all-or-nothing
        for t in box["teams"]:
            upsert_team(conn, t)
        conn.execute(
            "INSERT OR REPLACE INTO games(game_id,game_date,start_epoch,status,home_team_id,away_team_id,home_sets,away_sets) "
            "VALUES(?,?,?,?,?,?,?,?)",
            (gid, game_date, start_epoch, box.get("status"), int(home["teamId"]), int(away["teamId"]), home_sets, away_sets),
        )
        for tb in box["teamBoxscore"]:
            tid = int(tb["teamId"])
            for p in tb["playerStats"]:
                conn.execute(
                    "INSERT OR IGNORE INTO players(team_id,first_name,last_name) VALUES(?,?,?)",
                    (tid, p["firstName"], p["lastName"]),
                )
                pid = conn.execute(
                    "SELECT player_id FROM players WHERE team_id=? AND first_name=? AND last_name=?",
                    (tid, p["firstName"], p["lastName"]),
                ).fetchone()[0]
                conn.execute(
                    "INSERT OR REPLACE INTO player_game_stats VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (
                        gid, pid, tid, str(p.get("number")), p.get("position"),
                        int(bool(p.get("starter"))), int(bool(p.get("participated"))),
                        num(p.get("gamesPlayed")), num(p.get("kills")), num(p.get("attackErrors")),
                        num(p.get("attackAttempts")), num(p.get("hittingPercentage"), float),
                        num(p.get("assists")), num(p.get("setErrors")), num(p.get("setAttempts")),
                        num(p.get("serviceAces")), num(p.get("serviceErrors")), num(p.get("serveAttempts")),
                        num(p.get("digs")), num(p.get("receptionAttempts")), num(p.get("receptionErrors")),
                        num(p.get("blockSolos")), num(p.get("blockAssists")), num(p.get("blockingErrors")),
                        num(p.get("totalBlocks"), float), num(p.get("ballHandlingErrors")),
                        num(p.get("points"), float),
                    ),
                )
        conn.execute("DELETE FROM plays WHERE game_id=?", (gid,))
        seq = 0
        for period in pbp["periods"]:
            for ev in period["playbyplayStats"]:
                for pl in ev["plays"]:
                    seq += 1
                    conn.execute(
                        "INSERT INTO plays VALUES(?,?,?,?,?,?,?,?)",
                        (gid, seq, period["periodNumber"], ev.get("teamId"), pl.get("clock"),
                         pl.get("homeScore"), pl.get("visitorScore"), pl["playText"]),
                    )
        conn.execute("DELETE FROM skipped_games WHERE game_id=?", (gid,))


def load_sample(conn):
    for f in sorted(SAMPLES.glob("*_boxscore.json")):
        box = json.loads(f.read_text())
        pbp = json.loads((SAMPLES / f.name.replace("_boxscore", "_play-by-play")).read_text())
        store_game(conn, box, pbp, game_date="2025-11-25", home_sets=None, away_sets=None)
        print(f"Loaded sample game {box['contestId']}: {box['description']}")


def load_day(conn, day):
    y, m, d = day.strftime("%Y-%m-%d").split("-")
    iso = day.isoformat()
    # Don't trust a cached scoreboard for today or later: games may still be in progress.
    board = fetch(f"/scoreboard/volleyball-women/d1/{y}/{m}/{d}/all-conf", f"scoreboard_{iso}.json",
                  cache_ok=day < dt.date.today())
    if board is None:
        print(f"{iso}: no scoreboard")
        return
    finals = [g["game"] for g in board["games"] if g["game"]["gameState"] == "final"]
    print(f"{iso}: {len(finals)} final games")
    for g in finals:
        gid = int(g["gameID"])
        if conn.execute("SELECT 1 FROM games WHERE game_id=? AND home_sets IS NOT NULL", (gid,)).fetchone():
            continue
        try:
            box = fetch(f"/game/{gid}/boxscore", f"{gid}_boxscore.json")
            pbp = fetch(f"/game/{gid}/play-by-play", f"{gid}_play-by-play.json") if box else None
        except (urllib.error.URLError, http.client.HTTPException, OSError) as e:
            # Persistent server error: record it, keep going; the next run retries this game.
            conn.execute("INSERT OR REPLACE INTO skipped_games VALUES(?,?,?)", (gid, iso, f"fetch failed: {e}"))
            conn.commit()
            print(f"  skipped {gid} ({g['title']}): fetch failed: {e}")
            time.sleep(DELAY * 5)
            continue
        if not box or not pbp or not box.get("teamBoxscore"):
            conn.execute("INSERT OR REPLACE INTO skipped_games VALUES(?,?,?)", (gid, iso, "missing box score or play-by-play"))
            conn.commit()
            print(f"  skipped {gid} ({g['title']})")
            continue
        store_game(conn, box, pbp, iso, num(g.get("startTimeEpoch")),
                   num(g["home"]["score"]), num(g["away"]["score"]))
        print(f"  loaded {gid} {g['title']}")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--sample", action="store_true", help="load the S1 sample match from samples/")
    ap.add_argument("--start", help="first date, YYYY-MM-DD")
    ap.add_argument("--days", type=int, default=7)
    ap.add_argument("--db", default=str(DB_PATH))
    a = ap.parse_args()
    conn = sqlite3.connect(a.db)
    init_db(conn)
    if a.sample:
        load_sample(conn)
    if a.start:
        start = dt.date.fromisoformat(a.start)
        for i in range(a.days):
            load_day(conn, start + dt.timedelta(days=i))
    conn.close()


if __name__ == "__main__":
    main()
