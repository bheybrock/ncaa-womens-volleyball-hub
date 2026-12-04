"""Load the NCAA Division I women's volleyball tournament bracket into volleyball.db.

Usage:
  python3 load_tournament.py                # official bracket (or a PROJECTED one if the field isn't out yet)
  python3 load_tournament.py --season 2026
  python3 load_tournament.py --projected    # force a projected field (for testing)
  python3 load_tournament.py --offline      # cached responses only

What it does (safe to re-run, nothing is ever added twice):
  1. Downloads the official bracket from the NCAA (via the same unofficial API as the games data):
     one request, cached for an hour.
  2. If the NCAA has not published the 64-team field yet, builds a clearly labeled PROJECTED field from
     the AVCA poll and win-loss records. The real field replaces it automatically as soon as it appears.
  3. Fills in results: winners from the NCAA bracket, and (as a backup) from ESPN final scores
     already stored in the database.
  4. Advances every winner into the next round of the bracket.

Table: tournament_games, one row per game slot (63 games). Team slot "a" is the top team, "b" the bottom.
"""
import argparse
import datetime as dt
import json
import sqlite3
import time

import load_conferences as lc
import load_espn as le

NCAA_API = "https://ncaa-api.henrygd.me"
FIRST_ROUND_SEED_ORDER = [1, 8, 5, 4, 3, 6, 7, 2]  # seed of the seeded team in each first-round game of a region

SCHEMA = """
CREATE TABLE IF NOT EXISTS tournament_games (
    year          INTEGER NOT NULL,
    position_id   INTEGER NOT NULL,   -- 101-132 first round, 201-216, 301-308, 401-404, 501-502, 601 final
    round_no      INTEGER NOT NULL,   -- 1 first round ... 6 championship
    contest_id    INTEGER,
    start_date    TEXT,               -- YYYY-MM-DD or NULL when not scheduled yet
    start_time    TEXT,
    status        TEXT,               -- scheduled / live / final
    a_seo TEXT, a_name TEXT, a_seed INTEGER, a_score INTEGER,
    b_seo TEXT, b_name TEXT, b_seed INTEGER, b_score INTEGER,
    winner        TEXT,               -- 'a', 'b' or NULL
    result_source TEXT,               -- 'ncaa' or 'espn' (where the result came from)
    feeds_pos     INTEGER,            -- game the winner moves to
    feeds_slot    TEXT,               -- 'a' or 'b' in that game
    PRIMARY KEY (year, position_id)
);
CREATE TABLE IF NOT EXISTS tournament_meta (
    year INTEGER PRIMARY KEY,
    field_source TEXT NOT NULL,       -- 'official' or 'projected'
    updated_at TEXT
);
"""


def migrate(conn):
    conn.executescript(SCHEMA)


def structure():
    """(position, round, feeds_position, feeds_slot) for the 63-game, 64-team bracket."""
    out = []
    counts = {1: 32, 2: 16, 3: 8, 4: 4, 5: 2, 6: 1}
    for rnd, n in counts.items():
        for i in range(1, n + 1):
            pos = rnd * 100 + i
            if rnd == 6:
                out.append((pos, rnd, None, None))
            else:
                out.append((pos, rnd, (rnd + 1) * 100 + (i + 1) // 2, "a" if i % 2 else "b"))
    return out


def fetch_bracket(season, offline=False):
    saved = le.BASE
    le.BASE = NCAA_API
    try:
        return le.fetch(f"/brackets/volleyball-women/d1/{season}", f"ncaa_bracket_{season}.json", offline=offline)
    finally:
        le.BASE = saved


def parse_date(s):
    try:
        return dt.datetime.strptime(s, "%m/%d/%Y").date().isoformat()
    except (TypeError, ValueError):
        return None


def parse_official(data, season):
    """Return game rows from the NCAA bracket JSON, or None if the field isn't published."""
    champs = [c for c in (data or {}).get("championships", []) if c.get("season") == season] or \
             (data or {}).get("championships", [])
    if not champs:
        return None
    rows = []
    for g in champs[0].get("games", []):
        pos = g["bracketPositionId"]
        row = {"position_id": pos, "round_no": pos // 100, "contest_id": g.get("contestId"),
               "start_date": parse_date(g.get("startDate")),
               "start_time": g.get("startTime") if g.get("hasStartTime") else None,
               "feeds_pos": g.get("victorBracketPositionId"),
               "feeds_slot": {"Top": "a", "Bottom": "b"}.get(g.get("victorGamePosition")),
               "winner": None, "result_source": None}
        for t in g.get("teams", []):
            slot = "a" if t.get("isTop") else "b"
            row[f"{slot}_seo"], row[f"{slot}_name"] = t.get("seoname"), t.get("nameShort")
            row[f"{slot}_seed"] = t.get("seed")
            row[f"{slot}_score"] = t.get("score") if isinstance(t.get("score"), int) else None
            if t.get("isWinner"):
                row["winner"], row["result_source"] = slot, "ncaa"
        state = (g.get("statusCodeDisplay") or "").lower()
        row["status"] = "final" if row["winner"] else ("live" if state in ("live", "in") else "scheduled")
        rows.append(row)
    first = [r for r in rows if r["round_no"] == 1]
    if len(first) != 32 or not all(r.get("a_seo") and r.get("b_seo") for r in first):
        return None  # bracket skeleton only: field not announced yet
    return rows


def projected_field(conn):
    """64 teams: AVCA-ranked teams first, then the best records. Seeds 1-8 in each of 4 regions."""
    latest = conn.execute("SELECT MAX(poll_date) FROM avca_poll").fetchone()[0]
    rows = conn.execute(
        """SELECT t.seo_name, t.name_short, p.rank,
                  SUM(CASE WHEN (e.home_espn_id=x.espn_team_id AND e.home_sets>e.away_sets)
                             OR (e.away_espn_id=x.espn_team_id AND e.away_sets>e.home_sets) THEN 1 ELSE 0 END) AS w,
                  COUNT(e.espn_game_id) AS n
           FROM espn_teams x JOIN teams t ON t.team_id = x.ncaa_team_id
           LEFT JOIN avca_poll p ON p.espn_team_id = x.espn_team_id AND p.poll_date = ?
           LEFT JOIN espn_games e ON e.status='final' AND x.espn_team_id IN (e.home_espn_id, e.away_espn_id)
           GROUP BY x.espn_team_id""", (latest,)).fetchall()
    rows = [r for r in rows if r[4] >= 12]
    rows.sort(key=lambda r: (r[2] if r[2] else 99, -(r[3] / r[4]), -r[4]))
    top = rows[:64]
    if len(top) < 64:
        return None
    seeded, unseeded = top[:32], top[32:]
    placed = {}  # (region 0-3, seed) -> team
    for line in range(8):  # seed lines 1..8, snaking across regions
        group = seeded[line * 4:line * 4 + 4]
        order = range(4) if line % 2 == 0 else range(3, -1, -1)
        for team, region in zip(group, order):
            placed[(region, line + 1)] = team
    foes = {}  # best unseeded team faces the weakest seeded team
    for i, team in enumerate(reversed(seeded)):
        foes[id(team)] = unseeded[i]
    out = {}
    for region in range(4):
        for k, seed in enumerate(FIRST_ROUND_SEED_ORDER):
            team = placed[(region, seed)]
            foe = foes[id(team)]
            pos = 101 + region * 8 + k
            top_is_seed = k % 2 == 0
            s, f = (team, foe)
            out[pos] = {"a": (s if top_is_seed else f), "b": (f if top_is_seed else s), "seeded": "a" if top_is_seed else "b",
                        "seed": seed}
    rows_out = []
    for pos, rnd, fpos, fslot in structure():
        row = {"position_id": pos, "round_no": rnd, "contest_id": None, "start_date": None, "start_time": None,
               "status": "scheduled", "feeds_pos": fpos, "feeds_slot": fslot, "winner": None, "result_source": None}
        if pos in out:
            for slot in "ab":
                t = out[pos][slot]
                row[f"{slot}_seo"], row[f"{slot}_name"] = t[0], t[1]
                row[f"{slot}_seed"] = out[pos]["seed"] if out[pos]["seeded"] == slot else None
        rows_out.append(row)
    return rows_out


def store(conn, season, rows, source):
    conn.execute("DELETE FROM tournament_games WHERE year=?", (season,))
    cols = ["position_id", "round_no", "contest_id", "start_date", "start_time", "status",
            "a_seo", "a_name", "a_seed", "a_score", "b_seo", "b_name", "b_seed", "b_score",
            "winner", "result_source", "feeds_pos", "feeds_slot"]
    for r in rows:
        conn.execute(f"INSERT INTO tournament_games(year,{','.join(cols)}) VALUES(?{',?' * len(cols)})",
                     (season, *[r.get(c) for c in cols]))
    conn.execute("INSERT OR REPLACE INTO tournament_meta(year, field_source, updated_at) VALUES(?,?,?)",
                 (season, source, dt.datetime.now().isoformat(timespec="seconds")))


def fill_from_espn(conn, season):
    """Backup result source: ESPN final scores for games the NCAA bracket hasn't marked yet."""
    n = 0
    start = conn.execute("SELECT MIN(start_date) FROM tournament_games WHERE year=? AND round_no=1", (season,)).fetchone()[0]
    for pos, a, b in conn.execute(
            "SELECT position_id, a_seo, b_seo FROM tournament_games WHERE year=? AND winner IS NULL "
            "AND a_seo IS NOT NULL AND b_seo IS NOT NULL ORDER BY position_id", (season,)).fetchall():
        sql = ("SELECT e.home_sets, e.away_sets, ht.seo_name FROM espn_games e "
               "JOIN espn_teams h ON h.espn_team_id=e.home_espn_id JOIN teams ht ON ht.team_id=h.ncaa_team_id "
               "JOIN espn_teams w ON w.espn_team_id=e.away_espn_id JOIN teams wt ON wt.team_id=w.ncaa_team_id "
               "WHERE e.status='final' AND e.game_date >= date(?, '-1 day') AND "
               "((ht.seo_name=? AND wt.seo_name=?) OR (ht.seo_name=? AND wt.seo_name=?)) "
               "ORDER BY e.game_date DESC LIMIT 1")
        r = conn.execute(sql, (start or f"{season}-12-01", a, b, b, a)).fetchone()
        if not r:
            continue
        hs, as_, home_seo = r
        a_sets, b_sets = (hs, as_) if home_seo == a else (as_, hs)
        conn.execute("UPDATE tournament_games SET a_score=?, b_score=?, winner=?, status='final', result_source='espn' "
                     "WHERE year=? AND position_id=?", (a_sets, b_sets, "a" if a_sets > b_sets else "b", season, pos))
        n += 1
    return n


def advance(conn, season):
    """Move every winner into the next round (round by round, so a whole path fills in)."""
    n = 0
    for pos, slot, to_pos, to_slot in conn.execute(
            "SELECT position_id, winner, feeds_pos, feeds_slot FROM tournament_games "
            "WHERE year=? AND winner IS NOT NULL AND feeds_pos IS NOT NULL ORDER BY position_id", (season,)).fetchall():
        seo, name, seed = conn.execute(
            f"SELECT {slot}_seo, {slot}_name, {slot}_seed FROM tournament_games WHERE year=? AND position_id=?",
            (season, pos)).fetchone()
        cur = conn.execute(f"SELECT {to_slot}_seo FROM tournament_games WHERE year=? AND position_id=?",
                           (season, to_pos)).fetchone()
        if cur and cur[0] != seo:
            conn.execute(f"UPDATE tournament_games SET {to_slot}_seo=?, {to_slot}_name=?, {to_slot}_seed=? "
                         "WHERE year=? AND position_id=?", (seo, name, seed, season, to_pos))
            n += 1
    return n


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--season", type=int, default=lc.current_season())
    ap.add_argument("--projected", action="store_true", help="force a projected field")
    ap.add_argument("--offline", action="store_true")
    ap.add_argument("--db", default=str(le.DB_PATH))
    args = ap.parse_args()

    conn = sqlite3.connect(args.db)
    le.migrate(conn)
    migrate(conn)
    season = args.season

    rows, source = None, "official"
    if not args.projected:
        try:
            rows = parse_official(fetch_bracket(season, args.offline), season)
        except Exception as e:  # noqa: BLE001 - keep whatever is already stored
            print(f"WARNING: could not download the NCAA bracket ({e}); keeping the stored bracket")
            if conn.execute("SELECT 1 FROM tournament_games WHERE year=?", (season,)).fetchone():
                rows = "keep"
    if rows == "keep":
        pass
    else:
        if rows is None:
            rows, source = projected_field(conn), "projected"
            if rows is None:
                print("The NCAA has not published the field and there isn't enough data to project one.")
                return
            print("The official NCAA field is not published yet: built a PROJECTED field instead.")
        store(conn, season, rows, source)
    espn = fill_from_espn(conn, season)
    moved = 0
    while True:  # repeat until nothing moves (a result may unlock the next game's ESPN lookup)
        step = advance(conn, season)
        step_espn = fill_from_espn(conn, season)
        espn += step_espn
        moved += step
        if not step and not step_espn:
            break
    meta = conn.execute("SELECT field_source FROM tournament_meta WHERE year=?", (season,)).fetchone()[0]
    done = conn.execute("SELECT COUNT(*) FROM tournament_games WHERE year=? AND winner IS NOT NULL", (season,)).fetchone()[0]
    conn.commit()
    print(f"Tournament {season}: {meta} field, {done} of 63 games decided "
          f"({espn} results from ESPN, {moved} teams advanced)")


if __name__ == "__main__":
    main()
