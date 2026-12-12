"""Save the final points of every set for decided tournament games (shown on the bracket).

Raw play-by-play is dropped from the compact saved data, so this keeps a tiny summary table,
game_set_scores, and fetches the play-by-play again only for games that are missing from it.
Usage: python3 load_set_scores.py --db path/to/volleyball.db
"""
import argparse
import sqlite3

import load_games as lg


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", default=str(lg.DB_PATH))
    ap.add_argument("--offline", action="store_true")
    args = ap.parse_args()
    c = sqlite3.connect(args.db)
    c.execute("""CREATE TABLE IF NOT EXISTS game_set_scores (game_id INTEGER, set_number INTEGER,
                 home_pts INTEGER, away_pts INTEGER, PRIMARY KEY (game_id, set_number))""")
    todo = [r[0] for r in c.execute(
        """SELECT contest_id FROM tournament_games WHERE winner IS NOT NULL AND contest_id IS NOT NULL
           AND contest_id NOT IN (SELECT game_id FROM game_set_scores)
           AND contest_id NOT IN (SELECT game_id FROM plays WHERE home_score IS NOT NULL)""")]
    print(f"{len(todo)} tournament game(s) need set scores")
    for gid in todo:
        if args.offline:
            continue
        try:
            pbp = lg.fetch(f"/game/{gid}/play-by-play", f"{gid}_play-by-play.json")
        except Exception as e:  # noqa: BLE001 - try again tomorrow
            print(f"  skipped {gid}: {e}")
            continue
        best = {}
        for period in (pbp or {}).get("periods", []):
            for ev in period["playbyplayStats"]:
                for pl in ev["plays"]:
                    h, v = lg.num(pl.get("homeScore")), lg.num(pl.get("visitorScore"))
                    if h is not None and v is not None:
                        o = best.get(period["periodNumber"], (0, 0))
                        best[period["periodNumber"]] = (max(o[0], h), max(o[1], v))
        for n, (h, v) in best.items():
            c.execute("INSERT OR REPLACE INTO game_set_scores VALUES(?,?,?,?)", (gid, n, h, v))
        c.commit()
    c.close()


if __name__ == "__main__":
    main()
