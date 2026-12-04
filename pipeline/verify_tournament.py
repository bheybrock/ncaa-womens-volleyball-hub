"""Check the tournament bracket in volleyball.db.

Usage: python3 verify_tournament.py     (PASS/FAIL lines; exit code 1 if anything fails)
Skips quietly (exit 0) if no bracket has been loaded yet.
"""
import json
import os
import sqlite3
import sys
from pathlib import Path

import load_tournament as lt

HERE = Path(__file__).parent
conn = sqlite3.connect(os.environ.get("VOLLEYBALL_DB") or HERE / "volleyball.db")
fails = 0


def check(label, ok, detail=""):
    global fails
    fails += not ok
    print(f"{'PASS' if ok else 'FAIL'}  {label}" + (f"  ({detail})" if detail else ""))


q = lambda sql, *a: conn.execute(sql, a).fetchall()

if not q("SELECT 1 FROM sqlite_master WHERE name='tournament_games'") or not q("SELECT 1 FROM tournament_games"):
    print("SKIP  no tournament bracket loaded yet")
    sys.exit(0)

year, source = q("SELECT year, field_source FROM tournament_meta ORDER BY year DESC LIMIT 1")[0]
games = {r[0]: r for r in q(
    "SELECT position_id, round_no, a_seo, b_seo, a_seed, b_seed, a_score, b_score, winner, feeds_pos, feeds_slot, result_source "
    "FROM tournament_games WHERE year=?", year)}
print(f"Tournament {year} ({source} field)")

check("63 games in the bracket", len(games) == 63, f"{len(games)} found")
check("Game slots and feeds match the 64-team bracket shape",
      {p: (r, f, s) for p, r, f, s in lt.structure()} == {p: (g[1], g[9], g[10]) for p, g in games.items()})
first = [g for g in games.values() if g[1] == 1]
teams = [t for g in first for t in (g[2], g[3])]
check("First round has 64 different teams", len(first) == 32 and len(set(teams)) == 64 and None not in teams)
known = {r[0] for r in q("SELECT seo_name FROM teams")}
check("Every bracket team is a team in the database (so it can link to its page)", set(teams) <= known,
      f"{len(set(teams) - known)} unknown")

bad = []
for p, g in games.items():
    if g[8] and not (g[2] and g[3]):
        bad.append(f"{p}: winner without two teams")
    if g[8] and g[6] is not None and g[7] is not None and (max(g[6], g[7]) != 3 or g[6] == g[7] or (g[6] > g[7]) != (g[8] == "a")):
        bad.append(f"{p}: score disagrees with winner")
check("Every decided game has two teams and a consistent score", not bad, "; ".join(bad[:3]))

wrong = []
for p, g in games.items():
    if g[8] and g[9]:
        winner = g[2] if g[8] == "a" else g[3]
        nxt = games[g[9]]
        if nxt[2 if g[10] == "a" else 3] != winner:
            wrong.append(f"{winner} not advanced from {p} to {g[9]}")
check("Every winner has advanced to the next round", not wrong, "; ".join(wrong[:3]))

lost_later = []
for p, g in games.items():
    if g[8]:
        loser = g[3] if g[8] == "a" else g[2]
        if any(loser in (o[2], o[3]) for o in games.values() if o[1] > g[1]):
            lost_later.append(loser)
check("No eliminated team appears in a later round", not lost_later, ", ".join(lost_later[:3]))
dup = [r for r in range(1, 7) if len([t for g in games.values() if g[1] == r for t in (g[2], g[3]) if t])
       != len({t for g in games.values() if g[1] == r for t in (g[2], g[3]) if t})]
check("No team plays twice in the same round", not dup)

if source == "official":
    f = HERE / "cache" / f"ncaa_bracket_{year}.json"
    if f.exists():
        official = lt.parse_official(json.loads(f.read_text()), year)
        if official:
            o1 = {r["position_id"]: (r["a_seo"], r["b_seo"]) for r in official if r["round_no"] == 1}
            check("First-round matchups equal the NCAA's bracket", o1 == {p: (g[2], g[3]) for p, g in games.items() if g[1] == 1})
            nw = {r["position_id"]: r["winner"] for r in official if r["winner"]}
            check("Every NCAA-reported winner is recorded", all(games[p][8] == w for p, w in nw.items()), f"{len(nw)} reported")

disagree = q(
    """SELECT COUNT(*) FROM tournament_games t
       JOIN teams ta ON ta.seo_name=t.a_seo JOIN teams tb ON tb.seo_name=t.b_seo
       JOIN espn_teams ea ON ea.ncaa_team_id=ta.team_id JOIN espn_teams eb ON eb.ncaa_team_id=tb.team_id
       JOIN espn_games e ON e.status='final' AND e.game_date>='%s-12-01' AND
            ((e.home_espn_id=ea.espn_team_id AND e.away_espn_id=eb.espn_team_id) OR
             (e.home_espn_id=eb.espn_team_id AND e.away_espn_id=ea.espn_team_id))
       WHERE t.year=? AND t.winner IS NOT NULL AND
            t.winner != CASE WHEN (e.home_espn_id=ea.espn_team_id) = (e.home_sets>e.away_sets) THEN 'a' ELSE 'b' END""" % year,
    year)[0][0]
check("Recorded winners agree with ESPN final scores", disagree == 0, f"{disagree} differ")

done = len([g for g in games.values() if g[8]])
print(f"\n{done} of 63 games decided")
print("RESULT:", "ALL PASS" if not fails else f"{fails} FAILED")
sys.exit(1 if fails else 0)
