"""Load ESPN scores, schedule and the AVCA Top 25 poll into volleyball.db.

Usage:
  python3 load_espn.py                    # last 7 days of games + current poll
  python3 load_espn.py --days 14          # last 14 days
  python3 load_espn.py --ahead 3          # also the next 3 days (upcoming schedule)
  python3 load_espn.py --offline          # use only cached responses

Polite: one web request per day of games (plus one for the poll), 2 seconds apart.
Cached in cache/espn_*.json: days older than 3 days are kept for good; recent days
and the poll are re-downloaded only if the cached copy is over an hour old.
"""
import argparse
import datetime as dt
import json
import re
import sqlite3
import time
import urllib.error
import urllib.request
from pathlib import Path

BASE = "https://site.api.espn.com/apis/site/v2/sports/volleyball/womens-college-volleyball"
HERE = Path(__file__).parent
CACHE = HERE / "cache"
DB_PATH = HERE / "volleyball.db"
DELAY = 2
FRESH_SECONDS = 3600
UA = "volleyball-probe/0.1 (personal learning project)"
STATUS = {"pre": "scheduled", "in": "in_progress", "post": "final"}


def fetch(path, cache_name, permanent=False, offline=False):
    f = CACHE / cache_name
    if f.exists() and (permanent or offline or time.time() - f.stat().st_mtime < FRESH_SECONDS):
        return json.loads(f.read_text())
    if offline:
        return None
    req = urllib.request.Request(BASE + path, headers={"User-Agent": UA})
    data = None
    try:
        for attempt in range(3):
            try:
                with urllib.request.urlopen(req, timeout=30) as r:
                    data = json.load(r)
                break
            except (urllib.error.HTTPError, urllib.error.URLError):
                if attempt == 2:
                    raise
                time.sleep(DELAY * 5 * (attempt + 1))
    finally:
        time.sleep(DELAY)
    CACHE.mkdir(exist_ok=True)
    f.write_text(json.dumps(data))
    return data


def migrate(conn):
    """Apply the S3 migration (new tables plus one new column on games)."""
    conn.executescript((HERE / "espn_schema.sql").read_text())
    cols = [r[1] for r in conn.execute("PRAGMA table_info(games)")]
    if "espn_game_id" not in cols:
        conn.execute("ALTER TABLE games ADD COLUMN espn_game_id INTEGER")


def norm(s):
    s = (s or "").lower().replace("&", "and")
    s = re.sub(r"\bstate\b", "st", s)
    s = re.sub(r"\bsaint\b", "st", s)
    return re.sub(r"[^a-z0-9]", "", s)


def num(v):
    try:
        return int(float(v))
    except (TypeError, ValueError):
        return None


def upsert_team(conn, t, lookup):
    eid = int(t["id"])
    keys = {norm(t.get("location")), norm(t.get("displayName"))}
    ncaa = next((lookup[k] for k in keys if k in lookup), None)
    conn.execute(
        "INSERT INTO espn_teams(espn_team_id,location,display_name,abbreviation,ncaa_team_id) VALUES(?,?,?,?,?) "
        "ON CONFLICT(espn_team_id) DO UPDATE SET location=excluded.location,display_name=excluded.display_name,"
        "abbreviation=excluded.abbreviation,ncaa_team_id=COALESCE(excluded.ncaa_team_id,ncaa_team_id)",
        (eid, t.get("location"), t.get("displayName"), t.get("abbreviation"), ncaa),
    )
    return eid


def ncaa_lookup(conn):
    lookup = {}
    for tid, seo, short, full in conn.execute("SELECT team_id,seo_name,name_short,name_full FROM teams"):
        for name in (seo, short, full):
            if name:
                lookup.setdefault(norm(name), tid)
    return lookup


def store_day(conn, day, data, lookup):
    n = 0
    for ev in data.get("events", []):
        comp = ev["competitions"][0]
        home = next((c for c in comp["competitors"] if c["homeAway"] == "home"), None)
        away = next((c for c in comp["competitors"] if c["homeAway"] == "away"), None)
        if not home or not away:
            continue
        hid = upsert_team(conn, home["team"], lookup)
        aid = upsert_team(conn, away["team"], lookup)
        state = ev["status"]["type"]["state"]
        done = state == "post"

        def rank(c):
            for r in c.get("ranks", []):
                cur = r.get("rank", {}).get("current")
                if cur and cur <= 25:
                    return cur
            return None

        hs = num(home.get("score")) if state != "pre" else None
        as_ = num(away.get("score")) if state != "pre" else None
        status = STATUS.get(state, state)
        if done and (hs is None or as_ is None or max(hs, as_) != 3 or hs == as_):
            status = "incomplete"  # ESPN marks forfeits/cancelled/unfinished matches final with no 3-set winner
        conn.execute(
            "INSERT OR REPLACE INTO espn_games(espn_game_id,game_date,start_utc,status,home_espn_id,away_espn_id,"
            "home_sets,away_sets,home_rank,away_rank,venue,ncaa_game_id) VALUES(?,?,?,?,?,?,?,?,?,?,?,"
            "(SELECT ncaa_game_id FROM espn_games WHERE espn_game_id=?))",
            (int(ev["id"]), day.isoformat(), ev.get("date"), status, hid, aid,
             hs, as_,
             rank(home), rank(away), (comp.get("venue") or {}).get("fullName"), int(ev["id"])),
        )
        n += 1
    return n


def store_poll(conn, data, lookup):
    poll = data["rankings"][0]
    poll_date = poll["date"][:10]
    conn.execute("DELETE FROM avca_poll WHERE poll_date=?", (poll_date,))
    for r in poll["ranks"]:
        eid = upsert_team(conn, {**r["team"], "displayName": r["team"].get("location")}, lookup)
        conn.execute(
            "INSERT INTO avca_poll VALUES(?,?,?,?,?,?,?,?)",
            (poll_date, poll.get("headline"), r["current"], r.get("previous"), eid, r.get("points"),
             r.get("firstPlaceVotes"), r.get("recordSummary")),
        )
    return poll_date, len(poll["ranks"])


def match_games(conn):
    """Link ESPN games to NCAA games: same two teams, same home/away, date within a day."""
    conn.execute("UPDATE games SET espn_game_id=NULL WHERE espn_game_id IS NOT NULL AND espn_game_id NOT IN (SELECT espn_game_id FROM espn_games)")
    cands = conn.execute(
        "SELECT e.espn_game_id, g.game_id, ABS(julianday(g.game_date)-julianday(e.game_date)), "
        "(e.home_sets IS g.home_sets AND e.away_sets IS g.away_sets), e.status, g.home_sets FROM espn_games e "
        "JOIN espn_teams h ON h.espn_team_id=e.home_espn_id JOIN espn_teams a ON a.espn_team_id=e.away_espn_id "
        "JOIN games g ON g.home_team_id=h.ncaa_team_id AND g.away_team_id=a.ncaa_team_id "
        "AND ABS(julianday(g.game_date)-julianday(e.game_date))<=1"
    ).fetchall()
    # Same teams but a different final result means the sources disagree: leave both unlinked and say so.
    conflicts = [c for c in cands if not c[3] and c[4] == "final" and c[5] is not None]
    cands = [c for c in cands if c not in conflicts]
    for c in conflicts:
        print(f"  WARNING: ESPN game {c[0]} and NCAA game {c[1]} report different results; not linked")
    # Teams can meet on consecutive days: link one-to-one, best candidates (same score, then same date) first.
    cands.sort(key=lambda r: (-r[3], r[2]))
    used_e, used_g, rows = set(), set(), []
    for eid, gid, _, _, _, _ in cands:
        if eid in used_e or gid in used_g:
            continue
        used_e.add(eid)
        used_g.add(gid)
        rows.append((eid, gid))
    conn.execute("UPDATE espn_games SET ncaa_game_id=NULL")
    conn.execute("UPDATE games SET espn_game_id=NULL")
    for eid, gid in rows:
        conn.execute("UPDATE espn_games SET ncaa_game_id=? WHERE espn_game_id=?", (gid, eid))
        conn.execute("UPDATE games SET espn_game_id=? WHERE game_id=?", (eid, gid))
    return len(rows)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--days", type=int, default=7, help="days back from today (default 7)")
    ap.add_argument("--ahead", type=int, default=0, help="days ahead for upcoming games")
    ap.add_argument("--offline", action="store_true", help="use cached responses only")
    ap.add_argument("--db", default=str(DB_PATH))
    args = ap.parse_args()

    conn = sqlite3.connect(args.db)
    conn.execute("PRAGMA foreign_keys=ON")
    if not conn.execute("SELECT 1 FROM sqlite_master WHERE name='games'").fetchone():
        conn.executescript((HERE / "schema.sql").read_text())
    migrate(conn)
    lookup = ncaa_lookup(conn)

    today = dt.date.today()
    total = 0
    for off in range(-args.days, args.ahead + 1):
        day = today + dt.timedelta(days=off)
        data = fetch(f"/scoreboard?dates={day:%Y%m%d}&limit=300", f"espn_scoreboard_{day:%Y%m%d}.json",
                     permanent=(today - day).days > 3, offline=args.offline)
        if data:
            total += store_day(conn, day, data, lookup)
    print(f"Stored {total} ESPN games")

    poll = fetch("/rankings", "espn_rankings.json", offline=args.offline)
    if poll:
        date, n = store_poll(conn, poll, lookup)
        print(f"Stored AVCA poll dated {date} ({n} teams)")

    print(f"Matched {match_games(conn)} ESPN games to NCAA games")
    conn.commit()


if __name__ == "__main__":
    main()
