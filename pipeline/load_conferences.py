"""Load each team's conference from ESPN into volleyball.db.

Usage:
  python3 load_conferences.py                # current season
  python3 load_conferences.py --season 2026
  python3 load_conferences.py --offline      # cached response only

One web request (ESPN's standings list every conference with its teams).
Safe to re-run. Teams ESPN lists under no conference are left blank; the
website groups them under "Independent / Other".
"""
import argparse
import datetime as dt
import re
import sqlite3

import load_espn as le

STANDINGS = "https://site.web.api.espn.com/apis/v2/sports/volleyball/womens-college-volleyball/standings"


def current_season(today=None):
    today = today or dt.date.today()
    return today.year if today.month >= 7 else today.year - 1  # volleyball season starts in August


def migrate(conn):
    le.migrate(conn)
    cols = [r[1] for r in conn.execute("PRAGMA table_info(espn_teams)")]
    if "conference" not in cols:
        conn.execute("ALTER TABLE espn_teams ADD COLUMN conference TEXT")


def fetch_standings(season, offline=False):
    saved = le.BASE
    le.BASE = STANDINGS
    try:
        return le.fetch(f"?season={season}&level=3", f"espn_conferences_{season}.json", offline=offline)
    finally:
        le.BASE = saved


ABBREV = {"ill": "illinois", "ky": "kentucky", "mich": "michigan", "ga": "georgia", "fla": "florida", "ala": "alabama",
          "ark": "arkansas", "colo": "colorado", "ind": "indiana", "tenn": "tennessee", "miss": "mississippi",
          "val": "valley", "caro": "carolina", "wash": "washington", "minn": "minnesota", "conn": "connecticut",
          "mo": "missouri", "ariz": "arizona", "la": "louisiana", "so": "southern", "st": "state", "col": "college",
          "of": "of", "nc": "north carolina"}


# ESPN name -> NCAA seo_name, for the few teams no spelling rule can match.
ALIASES = {"San José State": "san-jose-st", "USC": "southern-california", "IU Indianapolis": "iu-indy",
           "Fairleigh Dickinson": "fdu", "UT Rio Grande Valley": "utrgv", "Central Connecticut": "central-conn-st",
           "Miami": "miami-fl", "UL Monroe": "la-monroe", "North Carolina A&T": "nc-at",
           "Queens University": "queens-nc", "SE Louisiana": "southeastern-la", "Southern": "southern-u",
           "Cal State Bakersfield": "bakersfield"}


def expand(name):
    """'Eastern Ill.' -> 'Eastern Illinois'"""
    words = re.sub(r"\(.*?\)", "", name or "").replace(".", ". ").split()
    return " ".join(ABBREV.get(w.rstrip(".").lower(), w) if w.endswith(".") else w for w in words)


def fuzzy_lookup(conn):
    """Extra NCAA name spellings (abbreviations expanded, 'University of' dropped) for hard-to-match teams."""
    look = {}
    for tid, short, full in conn.execute("SELECT team_id,name_short,name_full FROM teams"):
        forms = {expand(short), expand(full)}
        for f in list(forms):
            forms.add(re.sub(r"^(the )?university of (the )?|\buniversity\b|\bcollege of\b", "", f, flags=re.I))
        if full and "(" in full:
            forms.add(re.sub(r"^(the )?university of (the )?|\buniversity\b", "", full, flags=re.I).replace("(", "").replace(")", ""))
        for f in forms:
            look.setdefault(le.norm(f), tid)
    return look


def match_leftovers(conn):
    """Try harder to link ESPN teams that have a conference but no NCAA team yet."""
    look = fuzzy_lookup(conn)
    fixed = 0
    for eid, loc, disp in conn.execute(
            "SELECT espn_team_id,location,display_name FROM espn_teams WHERE ncaa_team_id IS NULL AND conference IS NOT NULL").fetchall():
        alias = conn.execute("SELECT team_id FROM teams WHERE seo_name=?", (ALIASES.get(loc),)).fetchone()
        tid = (alias[0] if alias else None) or look.get(le.norm(loc)) or look.get(le.norm(expand(loc)))
        if tid and not conn.execute("SELECT 1 FROM espn_teams WHERE ncaa_team_id=?", (tid,)).fetchone():
            conn.execute("UPDATE espn_teams SET ncaa_team_id=? WHERE espn_team_id=?", (tid, eid))
            fixed += 1
    return fixed


def store_conferences(conn, data, lookup):
    """Return (teams given a conference, conferences seen)."""
    n, confs = 0, set()
    for division in data.get("children", []):
        if division.get("name", "").startswith("Non-NCAA"):
            continue
        for conf in division.get("children", []):
            name = conf.get("name")
            if not name or "Independent" in name:
                continue  # not a real conference
            for e in conf.get("standings", {}).get("entries", []):
                eid = le.upsert_team(conn, e["team"], lookup)
                conn.execute("UPDATE espn_teams SET conference=? WHERE espn_team_id=?", (name, eid))
                n += 1
                confs.add(name)
    return n, len(confs)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--season", type=int, default=current_season())
    ap.add_argument("--offline", action="store_true")
    ap.add_argument("--db", default=str(le.DB_PATH))
    args = ap.parse_args()
    conn = sqlite3.connect(args.db)
    migrate(conn)
    data = fetch_standings(args.season, args.offline)
    if not data:
        print("No conference data available (offline and not cached)")
        return
    n, c = store_conferences(conn, data, le.ncaa_lookup(conn))
    fixed = match_leftovers(conn)
    conn.commit()
    unmatched = conn.execute("SELECT COUNT(*) FROM espn_teams WHERE conference IS NOT NULL AND ncaa_team_id IS NULL").fetchone()[0]
    print(f"Stored conferences for {n} teams in {c} conferences ({unmatched} ESPN teams not matched to an NCAA team)")


if __name__ == "__main__":
    main()
