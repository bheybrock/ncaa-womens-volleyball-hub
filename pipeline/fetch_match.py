"""Fetch ONE recent D1 women's volleyball match, save raw JSON, build an HTML page.

Source: unofficial NCAA API (ncaa-api.henrygd.me). Standard library only.
Usage: python3 fetch_match.py [YYYY-MM-DD]   (default: a known completed date)
"""
import html
import json
import sys
import time
import urllib.request
from pathlib import Path

BASE = "https://ncaa-api.henrygd.me"
HERE = Path(__file__).parent
SAMPLES = HERE / "samples"
DELAY = 2  # seconds between requests, to be polite


def get(path):
    req = urllib.request.Request(BASE + path, headers={"User-Agent": "volleyball-probe/0.1 (personal learning project)"})
    with urllib.request.urlopen(req, timeout=30) as r:
        data = json.load(r)
    time.sleep(DELAY)
    return data


def save(name, data):
    SAMPLES.mkdir(exist_ok=True)
    (SAMPLES / name).write_text(json.dumps(data, indent=2))


def build_html(box, pbp, scoreboard_game):
    e = html.escape
    teams = {str(t["teamId"]): t for t in box["teams"]}
    home = next(t for t in box["teams"] if t["isHome"])
    away = next(t for t in box["teams"] if not t["isHome"])
    g = scoreboard_game
    score = {"home": g["home"]["score"], "away": g["away"]["score"]}

    sections = []
    for tb in box["teamBoxscore"]:
        t = teams[str(tb["teamId"])]
        rows = ""
        for p in tb["playerStats"]:
            if not p.get("participated"):
                continue
            rows += (
                f"<tr><td>{e(str(p['number']))}</td><td>{e(p['firstName'])} {e(p['lastName'])}</td>"
                f"<td>{e(p['position'] or '')}</td><td>{p['kills']}</td><td>{p['digs']}</td>"
                f"<td>{p['assists']}</td><td>{p['serviceAces']}</td><td>{p['serviceErrors']}</td></tr>"
            )
        sections.append(
            f"<h2>{e(t['nameFull'])}</h2><table><tr><th>#</th><th>Player</th><th>Pos</th>"
            f"<th>Kills</th><th>Digs</th><th>Assists</th><th>Aces</th><th>Serve errors</th></tr>{rows}</table>"
        )

    plays = []
    for period in pbp["periods"]:
        for ev in period["playbyplayStats"]:
            for pl in ev["plays"]:
                score_txt = ""
                if pl.get("homeScore") is not None:
                    score_txt = f"{pl['homeScore']}-{pl['visitorScore']}"
                plays.append((period["periodDisplay"], score_txt, pl["playText"]))
    play_rows = "".join(
        f"<tr><td>{e(a)}</td><td>{e(b)}</td><td>{e(c)}</td></tr>" for a, b, c in plays[:30]
    )

    return f"""<!doctype html><html lang="en"><head><meta charset="utf-8">
<title>{e(away['nameShort'])} at {e(home['nameShort'])}</title>
<style>
body{{background:#0f1117;color:#e6e6e6;font-family:system-ui,sans-serif;max-width:900px;margin:2rem auto;padding:0 1rem}}
h1,h2{{color:#fff}} .score{{font-size:2rem;margin:.5rem 0}}
table{{border-collapse:collapse;width:100%;margin-bottom:1.5rem}}
th,td{{padding:.35rem .6rem;border-bottom:1px solid #2a2f3a;text-align:left}}
th{{background:#1a1f2b}} .note{{color:#9aa0ad;font-size:.9rem}}
</style></head><body>
<h1>{e(away['nameFull'])} at {e(home['nameFull'])}</h1>
<div class="score">{e(away['nameShort'])} {e(str(score['away']))} &ndash; {e(str(score['home']))} {e(home['nameShort'])} (sets)</div>
<p class="note">Date: {e(g.get('startDate',''))} &middot; Status: {e(g.get('currentPeriod',''))} &middot; Unofficial data from ncaa-api.henrygd.me</p>
{''.join(sections)}
<h2>First {min(30, len(plays))} plays</h2>
<table><tr><th>Set</th><th>Score (home-away)</th><th>Play</th></tr>{play_rows}</table>
</body></html>"""


def main():
    date = sys.argv[1] if len(sys.argv) > 1 else "2025-11-25"
    y, m, d = date.split("-")
    board = get(f"/scoreboard/volleyball-women/d1/{y}/{m}/{d}/all-conf")
    finals = [x["game"] for x in board["games"] if x["game"]["gameState"] == "final"]
    if not finals:
        sys.exit(f"No finished matches found for {date}. Try another date.")
    game = finals[0]
    gid = game["gameID"]
    print(f"Fetching game {gid}: {game['title']}")
    box = get(f"/game/{gid}/boxscore")
    pbp = get(f"/game/{gid}/play-by-play")
    save(f"{gid}_boxscore.json", box)
    save(f"{gid}_play-by-play.json", pbp)
    out = HERE / "match.html"
    out.write_text(build_html(box, pbp, game))
    print(f"Saved JSON to {SAMPLES} and page to {out}")


if __name__ == "__main__":
    main()
