"""Check the ESPN data in volleyball.db against ESPN's own responses (cached) and sanity rules.

Usage: python3 verify_espn.py     (prints PASS/FAIL lines; exit code 1 if anything fails)
"""
import json
import os
import sqlite3
import sys
from pathlib import Path

HERE = Path(__file__).parent
conn = sqlite3.connect(os.environ.get("VOLLEYBALL_DB") or HERE / "volleyball.db")
fails = 0


def check(label, ok, detail=""):
    global fails
    fails += not ok
    print(f"{'PASS' if ok else 'FAIL'}  {label}" + (f"  ({detail})" if detail else ""))


q = lambda sql, *a: conn.execute(sql, a).fetchall()

# Poll
latest = q("SELECT MAX(poll_date) FROM avca_poll")[0][0]
check("An AVCA poll is stored", latest is not None)
if latest:
    ranks = [r[0] for r in q("SELECT rank FROM avca_poll WHERE poll_date=? ORDER BY rank", latest)]
    check(f"Poll {latest} has ranks 1-25", ranks[:25] == list(range(1, 26)), f"{len(ranks)} rows")
    f = HERE / "cache" / "espn_rankings.json"
    if f.exists():
        src = json.loads(f.read_text())["rankings"][0]
        check("Poll date matches ESPN", src["date"][:10] == latest)
        mine = {r[0]: r[1] for r in q("SELECT rank, espn_team_id FROM avca_poll WHERE poll_date=?", latest)}
        theirs = {r["current"]: int(r["team"]["id"]) for r in src["ranks"]}
        check("Every ranked team matches ESPN", mine == theirs)
    print("\nAVCA Top 25 (" + latest + "):")
    for r, loc, pts, rec in q("SELECT p.rank, t.location, p.points, p.record FROM avca_poll p "
                              "JOIN espn_teams t USING(espn_team_id) WHERE poll_date=? ORDER BY rank", latest):
        print(f"  {r:>2}. {loc}  {rec or ''}  {pts or ''}")
    print()

# Games
n = q("SELECT COUNT(*) FROM espn_games WHERE status='final'")[0][0]
check("Recent final games are stored", n > 0, f"{n} final games")
bad = q("SELECT COUNT(*) FROM espn_games WHERE status='final' AND (home_sets IS NULL OR away_sets IS NULL "
        "OR home_sets=away_sets OR MAX(home_sets,away_sets)<3 OR MAX(home_sets,away_sets)>3)")[0][0]
check("Every final game has a valid result (winner has 3 sets)", bad == 0, f"{bad} bad")
orphan = q("SELECT COUNT(*) FROM espn_games e LEFT JOIN espn_teams t ON t.espn_team_id=e.home_espn_id "
           "LEFT JOIN espn_teams a ON a.espn_team_id=e.away_espn_id WHERE t.espn_team_id IS NULL OR a.espn_team_id IS NULL")[0][0]
check("Every game's teams are known", orphan == 0)
dups = q("SELECT COUNT(*) FROM (SELECT ncaa_game_id FROM espn_games WHERE ncaa_game_id IS NOT NULL "
         "GROUP BY ncaa_game_id HAVING COUNT(*)>1)")[0][0]
check("No NCAA game is matched to two ESPN games", dups == 0)

# Matching: where matched, the set scores agree
mism = q("SELECT COUNT(*) FROM espn_games e JOIN games g ON g.game_id=e.ncaa_game_id "
         "WHERE e.status='final' AND g.home_sets IS NOT NULL AND (e.home_sets!=g.home_sets OR e.away_sets!=g.away_sets)")[0][0]
matched = q("SELECT COUNT(*) FROM espn_games WHERE ncaa_game_id IS NOT NULL")[0][0]
check("Matched games have the same set scores in both sources", mism == 0, f"{matched} matched, {mism} differ")

print("\nRecent games:")
for d, h, a, hs, as_, st in q("SELECT e.game_date, h.location, a.location, e.home_sets, e.away_sets, e.status "
                              "FROM espn_games e JOIN espn_teams h ON h.espn_team_id=e.home_espn_id "
                              "JOIN espn_teams a ON a.espn_team_id=e.away_espn_id ORDER BY e.game_date DESC, e.espn_game_id LIMIT 8"):
    print(f"  {d}  {a} at {h}: {as_}-{hs} ({st})")

print("\nRESULT:", "ALL PASS" if not fails else f"{fails} FAILED")
sys.exit(1 if fails else 0)
