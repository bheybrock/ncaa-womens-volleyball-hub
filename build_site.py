"""Turn the volleyball database into the static website in site/.

Usage:
  python3 build_site.py                       # reads pipeline/volleyball.db, writes site/
  python3 build_site.py --db other.db --out site

The website itself (site_src/) is plain HTML + JavaScript. This script copies it
and writes compact JSON data files into site/data/. Team and player pages get
their own small JSON file, so the browser only downloads what it needs.
The database is only ever read.
"""
import argparse
import datetime as dt
import json
import shutil
import sqlite3
import sys
from pathlib import Path

HERE = Path(__file__).parent
OTHER = "Independent / Other"
LOW_CONFIDENCE = 0.4
REGION_STARTS = {401: 101, 402: 109, 403: 117, 404: 125}


def dump(path, obj):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(obj, separators=(",", ":"), ensure_ascii=False))


def pct(w, l):
    return w / (w + l) if w + l else 0.0


def region_of(pos):
    rnd, i = divmod(pos, 100)
    if rnd == 1:
        return 400 + (i - 1) // 8 + 1
    if rnd == 2:
        return 400 + (i - 1) // 4 + 1
    if rnd == 3:
        return 400 + (i - 1) // 2 + 1
    return pos if rnd == 4 else None


def has_table(c, name):
    return c.execute("SELECT 1 FROM sqlite_master WHERE name = ?", (name,)).fetchone() is not None


def build_teams(c):
    conf_sql = "(SELECT MAX(e.conference) FROM espn_teams e WHERE e.ncaa_team_id = t.team_id)"
    rows = c.execute(
        f"""SELECT t.team_id, t.name_short, t.name_full, t.mascot, t.color, {conf_sql} AS conference,
                  (SELECT COUNT(*) FROM players p WHERE p.team_id = t.team_id) AS player_count,
                  (SELECT COUNT(*) FROM games g WHERE t.team_id IN (g.home_team_id, g.away_team_id)) AS game_count
           FROM teams t ORDER BY t.name_short COLLATE NOCASE""").fetchall()
    return [{"id": r["team_id"], "name": r["name_short"], "full": r["name_full"], "mascot": r["mascot"],
             "color": r["color"], "conf": r["conference"] or OTHER, "players": r["player_count"],
             "games": r["game_count"]} for r in rows]


def build_standings(c):
    teams = {r["espn_team_id"]: dict(r) for r in c.execute(
        """SELECT e.espn_team_id, e.location, e.conference, e.ncaa_team_id, t.name_short
           FROM espn_teams e LEFT JOIN teams t ON t.team_id = e.ncaa_team_id""")}
    cutoff = None
    if has_table(c, "tournament_games"):
        cutoff = c.execute("SELECT MIN(start_date) FROM tournament_games WHERE round_no = 1").fetchone()[0]
    rank = {r[0]: r[1] for r in c.execute(
        "SELECT espn_team_id, rank FROM avca_poll WHERE poll_date = (SELECT MAX(poll_date) FROM avca_poll)")}
    for t in teams.values():
        t.update(w=0, l=0, cw=0, cl=0, sw=0, sl=0, rank=rank.get(t["espn_team_id"]))
    for g in c.execute("SELECT game_date, home_espn_id, away_espn_id, home_sets, away_sets FROM espn_games WHERE status = 'final'"):
        h, a = teams.get(g["home_espn_id"]), teams.get(g["away_espn_id"])
        if not h or not a:
            continue
        hw = g["home_sets"] > g["away_sets"]
        same_conf = bool(h["conference"] and h["conference"] == a["conference"]
                         and (cutoff is None or g["game_date"] < cutoff))
        for me, win, sw, sl in ((h, hw, g["home_sets"], g["away_sets"]), (a, not hw, g["away_sets"], g["home_sets"])):
            me["w" if win else "l"] += 1
            me["sw"] += sw
            me["sl"] += sl
            if same_conf:
                me["cw" if win else "cl"] += 1
    out = []
    for t in teams.values():
        if t["w"] + t["l"] == 0:
            continue
        out.append({"id": t["ncaa_team_id"], "name": t["name_short"] or t["location"],
                    "conf": t["conference"] or OTHER, "rank": t["rank"], "w": t["w"], "l": t["l"],
                    "cw": t["cw"], "cl": t["cl"], "sw": t["sw"], "sl": t["sl"]})
    return out


def tournament_set_scores(c):
    """{game_id: [[home_pts, away_pts], ...]}: final points of each set, from the kept summary table and any raw plays."""
    queries = []
    if has_table(c, "game_set_scores"):
        queries.append("SELECT game_id, set_number, home_pts, away_pts FROM game_set_scores")
    queries.append("""SELECT game_id, set_number, MAX(home_score), MAX(visitor_score) FROM plays
                      WHERE home_score IS NOT NULL AND set_number IS NOT NULL GROUP BY game_id, set_number""")
    by = {}
    for q in queries:
        for gid, n, h, v in c.execute(q):
            by.setdefault(gid, {})[n] = [h, v]
    return {g: [d[n] for n in sorted(d)] for g, d in by.items()}


def build_bracket(c):
    if not has_table(c, "tournament_games"):
        return None
    meta = c.execute("SELECT year, field_source, updated_at FROM tournament_meta ORDER BY year DESC LIMIT 1").fetchone()
    if meta is None:
        return None
    ids = {r["seo_name"]: r["team_id"] for r in c.execute("SELECT seo_name, team_id FROM teams")}
    games = {}
    sets_by_game = tournament_set_scores(c)
    for r in c.execute("SELECT * FROM tournament_games WHERE year = ? ORDER BY position_id", (meta["year"],)):
        games[r["position_id"]] = {
            "pos": r["position_id"], "date": r["start_date"], "time": r["start_time"], "status": r["status"],
            "a": [r["a_name"], r["a_seed"], r["a_score"], ids.get(r["a_seo"])],
            "b": [r["b_name"], r["b_seed"], r["b_score"], ids.get(r["b_seo"])],
            "w": r["winner"]}
        ps = sets_by_game.get(r["contest_id"])
        if ps and r["winner"]:
            home = c.execute("SELECT home_team_id FROM games WHERE game_id = ?", (r["contest_id"],)).fetchone()
            flip = bool(home) and home[0] != ids.get(r["a_seo"])
            games[r["position_id"]]["sets"] = [[p[1], p[0]] if flip else [p[0], p[1]] for p in ps]
    if len(games) != 63:
        return None
    regions = []
    for final, first in REGION_STARTS.items():
        seed1 = next((games[p][s][0] for p in range(first, first + 8) for s in "ab" if games[p][s][1] == 1), None)
        regions.append({"final": final, "name": f"{seed1 or 'Region'} region",
                        "rounds": [[p for p in sorted(games) if p // 100 == rnd and region_of(p) == final]
                                   for rnd in (1, 2, 3, 4)]})
    return {"year": meta["year"], "source": meta["field_source"], "updated": meta["updated_at"],
            "games": games, "regions": regions}


def build_players(c, teams):
    conf = {t["id"]: t["conf"] for t in teams}
    rows = c.execute(
        """SELECT p.player_id, p.first_name, p.last_name, p.team_id,
                  SUM(s.sets_played) AS sets, SUM(s.kills) AS kills, SUM(s.digs) AS digs,
                  SUM(s.assists) AS assists, SUM(s.service_aces) AS aces, SUM(s.service_errors) AS errors
           FROM players p JOIN player_game_stats s ON s.player_id = p.player_id
           GROUP BY p.player_id HAVING sets IS NOT NULL""").fetchall()
    return [[r["player_id"], r["first_name"], r["last_name"], r["team_id"], r["sets"], r["kills"] or 0,
             r["digs"] or 0, r["assists"] or 0, r["aces"] or 0, r["errors"] or 0] for r in rows if r["team_id"] in conf]


def build_team_and_player_files(c, out):
    teams = {r["team_id"]: dict(r) for r in c.execute("SELECT * FROM teams")}
    # Team pages: roster with jersey, position, kills, digs.
    roster = {}
    for r in c.execute(
            """SELECT p.team_id, p.player_id, p.first_name, p.last_name,
                      MAX(s.jersey_number) AS jersey, MAX(s.position) AS position,
                      SUM(s.kills) AS kills, SUM(s.digs) AS digs
               FROM players p LEFT JOIN player_game_stats s ON s.player_id = p.player_id
               GROUP BY p.player_id
               ORDER BY CAST(MAX(s.jersey_number) AS INTEGER), p.last_name"""):
        roster.setdefault(r["team_id"], []).append(
            [r["player_id"], r["first_name"], r["last_name"], r["jersey"], r["position"], r["kills"] or 0, r["digs"] or 0])
    for tid, t in teams.items():
        dump(out / "team" / f"{tid}.json", {"id": tid, "name": t["name_short"], "full": t["name_full"],
                                            "mascot": t["mascot"], "color": t["color"], "players": roster.get(tid, [])})

    # Player pages: per-game stats + estimated court dots.
    games = {}
    for r in c.execute(
            """SELECT s.player_id, g.game_id, g.game_date, s.kills, s.digs, s.assists, s.service_aces, s.service_errors,
                      CASE WHEN g.home_team_id = p.team_id THEN a.name_short ELSE h.name_short END AS opponent,
                      CASE WHEN g.home_team_id = p.team_id THEN 'vs' ELSE '@' END AS venue
               FROM player_game_stats s
               JOIN players p ON p.player_id = s.player_id
               JOIN games g ON g.game_id = s.game_id
               JOIN teams h ON h.team_id = g.home_team_id
               JOIN teams a ON a.team_id = g.away_team_id
               ORDER BY g.game_date, g.game_id"""):
        games.setdefault(r["player_id"], []).append(
            [r["game_id"], r["game_date"], r["venue"], r["opponent"], r["kills"] or 0, r["digs"] or 0,
             r["assists"] or 0, r["service_aces"] or 0, r["service_errors"] or 0])
    dots, unplaced = {}, {}
    for r in c.execute(
            """SELECT p.player_id, e.game_id, e.action, e.est_zone, e.confidence
               FROM play_position_estimates e
               JOIN players p ON p.team_id = e.team_id AND (p.first_name || ' ' || p.last_name) = e.player_name
               WHERE e.action IN ('kill', 'assist') ORDER BY e.game_id, e.seq"""):
        pid = r["player_id"]
        if r["est_zone"] is None:
            u = unplaced.setdefault(pid, [0, 0])
            u[0 if r["action"] == "kill" else 1] += 1
        else:
            # [game id, 0=kill/1=assist, zone 1-6, confidence percent]
            dots.setdefault(pid, []).append([r["game_id"], 0 if r["action"] == "kill" else 1, r["est_zone"],
                                             round(r["confidence"] * 100)])
    n = 0
    for p in c.execute("SELECT p.player_id, p.first_name, p.last_name, p.team_id FROM players p"):
        pid, t = p["player_id"], teams.get(p["team_id"])
        if pid not in games or t is None:
            continue
        dump(out / "player" / f"{pid}.json", {
            "id": pid, "first": p["first_name"], "last": p["last_name"], "team_id": p["team_id"],
            "team": t["name_short"], "color": t["color"], "games": games[pid],
            "dots": dots.get(pid, []), "unplaced": unplaced.get(pid, [0, 0])})
        n += 1
    return n


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--db", default=str(HERE / "pipeline" / "volleyball.db"))
    ap.add_argument("--out", default=str(HERE / "site"))
    args = ap.parse_args()
    if not Path(args.db).exists():
        sys.exit(f"Database not found: {args.db}")
    out = Path(args.out)
    if out.exists():
        shutil.rmtree(out)
    shutil.copytree(HERE / "site_src", out)
    data = out / "data"

    c = sqlite3.connect("file:" + str(Path(args.db).resolve()) + "?mode=ro", uri=True)
    c.row_factory = sqlite3.Row
    teams = build_teams(c)
    standings = build_standings(c)
    bracket = build_bracket(c)
    players = build_players(c, teams)
    dump(data / "teams.json", teams)
    dump(data / "standings.json", standings)
    dump(data / "bracket.json", bracket)
    dump(data / "players.json", players)
    n_players = build_team_and_player_files(c, data)
    through = c.execute("SELECT MAX(game_date) FROM games").fetchone()[0]
    dump(data / "meta.json", {"built": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%d %H:%M UTC"),
                              "games_through": through, "teams": len(teams), "players": len(players),
                              "low_confidence": LOW_CONFIDENCE})
    c.close()

    # Basic sanity checks so a bad refresh never gets published.
    problems = []
    if len(teams) < 300:
        problems.append(f"only {len(teams)} teams")
    if len(standings) < 300:
        problems.append(f"only {len(standings)} teams with results")
    if len(players) < 5000:
        problems.append(f"only {len(players)} players")
    if bracket is None:
        problems.append("no complete 63-game bracket")
    if problems:
        sys.exit("Sanity check FAILED, site not trustworthy: " + "; ".join(problems))
    size = sum(f.stat().st_size for f in out.rglob("*") if f.is_file()) / 1e6
    print(f"Built {out}: {len(teams)} teams, {len(players)} ranked players, {n_players} player pages, "
          f"{size:.1f} MB, games through {through}")


if __name__ == "__main__":
    main()
