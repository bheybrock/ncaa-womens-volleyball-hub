"""S5: estimate court zones for kills, assists, attack errors and aces.

Public data never says where a player stood, so this PRODUCES ESTIMATES.
See POSITION_ESTIMATOR.md for the assumptions and known failure cases.

Usage:
  python3 position_estimator.py run              # (re)build estimates for every game in the DB
  python3 position_estimator.py run --game ID    # one game
  python3 position_estimator.py report [--game ID] [--out FILE.html]
                                                 # 10 sampled plays + coverage stats

Zones are the standard 1-6: front row = 4 (left), 3 (middle), 2 (right);
back row = 5 (left), 6 (middle), 1 (right, where the server stands).
"""
import argparse
import html
import itertools
import math
import random
import re
import sqlite3
import sys
from collections import defaultdict
from pathlib import Path

HERE = Path(__file__).parent
DB_PATH = HERE / "volleyball.db"
MIGRATION = HERE / "migrations" / "s5_position_estimates.sql"
FRONT = {2, 3, 4}
ZONE_LABEL = {
    1: "right back", 2: "right front", 3: "middle front",
    4: "left front", 5: "left back", 6: "middle back",
}
# Index in the serving-order list -> zone. List[0] is the server (zone 1).
# A side-out moves everyone one step: the player in zone 2 becomes the server.
IDX_ZONE = [1, 2, 3, 4, 5, 6]
IMPLICIT_SUB_PENALTY = -2.5
LATER_SET_FACTOR = 0.7     # lineup for sets 2+ is assumed, not published
MAX_CONF = 0.95


def family(pos):
    """Box-score position -> S (setter), MB, OH (any hitter), DB (libero / defensive)."""
    p = (pos or "").upper()
    if p.startswith("S"):
        return "S"
    if p.startswith("MB") or p == "MH":
        return "MB"
    if p in ("L", "DS", "L/DS") or p.startswith("L"):
        return "DB"
    if p in ("OH", "OPP", "RS", "H"):
        return "OH"
    return "OH"


def migrate(conn):
    conn.executescript(MIGRATION.read_text())


# ----------------------------------------------------------------- parsing
KILL = re.compile(r"^Kill by (.+?)(?: \(from (.+?)\))?\.?$")
ERR = re.compile(r"^(Attack error|Bad set|Ball handling error|Reception error)(?: by (.+?))?(?: \(block.*\))?\.?$")
ACE = re.compile(r"^Service ace \((.+?)\)\.?$")
SUBS = re.compile(r"^(.+?) subs: (.+?)\.?$")
START = re.compile(r"^(.+?) starters: (.+)$")


def load_game(conn, gid):
    g = conn.execute("SELECT home_team_id, away_team_id FROM games WHERE game_id=?", (gid,)).fetchone()
    home, away = g
    roster = {}  # (team, name) -> family
    for tid, fn, ln, pos in conn.execute(
        """SELECT s.team_id, p.first_name, p.last_name, s.position FROM player_game_stats s
           JOIN players p USING(player_id) WHERE s.game_id=?""", (gid,)):
        roster[(tid, f"{fn} {ln}")] = (family(pos), pos)
    plays = conn.execute(
        "SELECT seq,set_number,team_id,home_score,visitor_score,play_text FROM plays WHERE game_id=? ORDER BY seq",
        (gid,)).fetchall()
    return home, away, roster, plays


def team_of(roster, name, teams):
    for t in teams:
        if (t, name) in roster:
            return t
    return None


# ----------------------------------------------------------------- simulation
class Court:
    """One team's six players in serving order, with substitution guesses."""

    def __init__(self, order, roster, team):
        self.order = list(order)
        self.roster = roster
        self.team = team
        self.penalty = 0.0
        self.libero_for = {}  # defensive sub -> player they replaced
        self.flags = set()

    def fam(self, name):
        if name.startswith("?"):
            return name[1:]
        return self.roster.get((self.team, name), ("OH", None))[0]

    def zone(self, name):
        return IDX_ZONE[self.order.index(name)] if name in self.order else None

    def rotate(self):
        self.order = self.order[1:] + self.order[:1]
        # a defensive sub that reaches the front row must swap back out (libero rule)
        for i, n in enumerate(self.order):
            if IDX_ZONE[i] in FRONT and self.fam(n) == "DB" and n in self.libero_for:
                self.order[i] = self.libero_for.pop(n)
                self.flags.add("libero_swap")
            elif IDX_ZONE[i] in FRONT and self.fam(n) == "DB":
                self.order[i] = "?MB"
                self.flags.add("libero_swap_guess")

    def sub_in(self, name):
        if name in self.order:
            return
        f = self.fam(name)
        idxs = range(6)
        if f == "DB":
            cands = [i for i in idxs if IDX_ZONE[i] not in FRONT and self.fam(self.order[i]) == "MB"]
            cands = cands or [i for i in idxs if IDX_ZONE[i] not in FRONT and self.fam(self.order[i]) in ("OH", "DB")]
        else:
            cands = [i for i in idxs if self.fam(self.order[i]) == f]
            if f == "OH":
                cands += [i for i in idxs if self.fam(self.order[i]) == "DB"]
        if not cands:
            cands = [i for i in idxs if self.fam(self.order[i]) != "S"]
        i = cands[0]
        if f == "DB":
            self.libero_for[name] = self.order[i]
        self.order[i] = name
        self.flags.add("sub_guess")

    def ensure(self, name):
        """Make sure a named player is on court; returns True if we had to guess."""
        if name in self.order:
            return False
        # a placeholder of the same role is the natural stand-in
        f = self.fam(name)
        for i, n in enumerate(self.order):
            if n == "?" + f:
                self.order[i] = name
                self.flags.add("placeholder_filled")
                return False
        self.sub_in(name)
        self.penalty += IMPLICIT_SUB_PENALTY
        self.flags.add("implicit_sub")
        return True


def build_rallies(plays, home, away):
    """Group a game's rows per set into ordered events."""
    sets = defaultdict(list)
    for seq, setn, tid, hs, vs, txt in plays:
        sets[setn].append((seq, tid, hs, vs, txt))
    return sets


def starters_for_set(rows, team_name_prefix_to_id):
    out = {}
    for seq, tid, hs, vs, txt in rows:
        m = START.match(txt)
        if m and tid not in out:
            out[tid] = [n.strip() for n in m.group(2).split(",")]
    return out


def likelihood(role_fam, zone, kind):
    front = zone in FRONT
    if kind == "ace":
        return math.log(0.97 if zone == 1 else 0.03)
    if kind in ("kill", "attack_error"):
        if role_fam == "MB":
            return math.log(0.97 if front else 0.03)
        if role_fam == "OH":
            return math.log(0.9 if front else 0.1)
        if role_fam == "DB":
            return math.log(0.05 if front else 0.95)
    return 0.0  # assists / setter attacks carry no information


def structure_prior(six, roster, team):
    fams = [roster.get((team, n), ("OH", None))[0] for n in six]
    lp = 0.0
    mbs = [i for i, f in enumerate(fams) if f == "MB"]
    if len(mbs) == 2 and (mbs[1] - mbs[0]) != 3:
        lp -= 3.0
    for i, f in enumerate(fams):
        if f == "DB" and IDX_ZONE[i] in FRONT:
            lp -= 8.0
    s = [i for i, f in enumerate(fams) if f == "S"]
    ohs = [i for i, f in enumerate(fams) if f == "OH"]
    if len(s) == 1 and len(ohs) == 2 and abs(ohs[0] - ohs[1]) != 3:
        lp -= 1.0  # outsides usually sit opposite each other
    return lp


def team_events(rows, team, teams, roster):
    """Chronological events for one team: ('point', winner_team, actions) / ('sub', name)."""
    ev = []
    for seq, tid, hs, vs, txt in rows:
        if START.match(txt):
            continue
        m = SUBS.match(txt)
        if m:
            if tid == team:
                ev.append(("sub", m.group(2).strip()))
            continue
        actions = []
        mk = KILL.match(txt)
        me = ERR.match(txt)
        ma = ACE.match(txt)
        if mk:
            actions.append(("kill", mk.group(1)))
            if mk.group(2) and mk.group(2) != mk.group(1):
                actions.append(("assist", mk.group(2)))
        elif me and me.group(2):
            actions.append(("attack_error" if me.group(1) == "Attack error" else "other_error", me.group(2)))
        elif ma and ma.group(1) != "Team":
            actions.append(("ace", ma.group(1)))
        if hs is None and vs is None:
            continue
        ev.append(("point", tid, [(k, n, seq) for k, n in actions]))
    return ev


def simulate(order, events, team, first_server, roster):
    """Run one candidate starting order. Returns (score, placements, court flags)."""
    court = Court(order, roster, team)
    server = first_server
    score = 0.0
    placed = {}  # (seq, kind, name) -> (zone, flags_at_time)
    for e in events:
        if e[0] == "sub":
            court.sub_in(e[1])
            continue
        _, winner, actions = e
        for kind, name, seq in actions:
            if roster.get((team, name)) is None:
                continue  # belongs to the other team (or unknown)
            guessed = court.ensure(name)
            z = court.zone(name)
            if z is None:
                continue
            score += likelihood(court.fam(name), z, kind)
            placed[(seq, kind, name)] = (z, guessed, frozenset(court.flags))
        if winner != server:
            if winner == team:
                court.rotate()
            server = winner
    return score + court.penalty, placed


def estimate_set(rows, home, away, roster, assumed_lineup_from=None):
    """Returns {team: ({key: (zone, conf, flags)}, lineup_source)} for one set."""
    teams = (home, away)
    starters = starters_for_set(rows, None)
    results = {}
    candidate_runs = {}  # (first_server, team) -> list of (weight_log, placements)
    team_lineups = {}
    for t in teams:
        six = starters.get(t)
        src = "published"
        if assumed_lineup_from is not None and (six is None or len(six) != 6):
            six = assumed_lineup_from.get(t)
            src = "assumed_from_set1"
        elif six is not None and len(six) != 6:
            # later sets list the whole squad used, not the six on court
            six = assumed_lineup_from.get(t) if assumed_lineup_from else None
            src = "assumed_from_set1"
        team_lineups[t] = (six, src)
    for fs in teams:
        for t in teams:
            six, src = team_lineups[t]
            if not six or len(six) != 6:
                continue
            events = team_events(rows, t, teams, roster)
            runs = []
            for perm in itertools.permutations(six):
                if perm[0] != six[0] and False:
                    pass
                prior = structure_prior(perm, roster, t)
                sc, placed = simulate(perm, events, t, fs, roster)
                runs.append((prior + sc, placed))
            candidate_runs[(fs, t)] = runs
    # evidence for each possible first server (both teams must agree)
    ev = {}
    for fs in teams:
        tot = 0.0
        for t in teams:
            runs = candidate_runs.get((fs, t))
            if runs:
                m = max(r[0] for r in runs)
                tot += m + math.log(sum(math.exp(r[0] - m) for r in runs))
        ev[fs] = tot
    m = max(ev.values())
    pfs = {fs: math.exp(ev[fs] - m) for fs in teams}
    z = sum(pfs.values())
    pfs = {fs: v / z for fs, v in pfs.items()}
    for t in teams:
        six, src = team_lineups[t]
        if not six:
            results[t] = ({}, "missing")
            continue
        votes = defaultdict(lambda: defaultdict(float))
        flagsum = defaultdict(lambda: defaultdict(float))
        for fs in teams:
            runs = candidate_runs[(fs, t)]
            mm = max(r[0] for r in runs)
            ws = [math.exp(r[0] - mm) for r in runs]
            tot = sum(ws)
            for (sc, placed), w in zip(runs, ws):
                p = pfs[fs] * w / tot
                for key, (zone, guessed, flags) in placed.items():
                    votes[key][zone] += p
                    if guessed:
                        flagsum[key]["implicit_sub"] += p
                    for f in flags:
                        flagsum[key][f] += p
        out = {}
        for key, zv in votes.items():
            zone, mass = max(zv.items(), key=lambda kv: kv[1])
            total = sum(zv.values())
            conf = mass / total
            fl = sorted(f for f, v in flagsum[key].items() if v / total > 0.5)
            if "implicit_sub" in fl:
                conf *= 0.6
            if "sub_guess" in fl:
                conf *= 0.8
            if src != "published":
                conf *= LATER_SET_FACTOR
                fl.append("lineup_assumed")
            out[key] = (zone, min(conf, MAX_CONF), fl)
        results[t] = (out, src)
    return results


def explain(zone, fam, pos):
    row = "front" if zone in FRONT else "back"
    if zone in FRONT:
        role = {4: "outside", 3: "middle", 2: "right-side/opposite"}[zone]
    else:
        role = "back-row"
    return row, ZONE_LABEL[zone], role


def estimate_game(conn, gid):
    home, away, roster, plays = load_game(conn, gid)
    sets = build_rallies(plays, home, away)
    rows_out = []
    unplaced = []
    set1_lineup = {}
    for setn in sorted(sets):
        rows = sets[setn]
        if setn == min(sets):
            set1_lineup = {t: n for t, n in starters_for_set(rows, None).items() if len(n) == 6}
        res = estimate_set(rows, home, away, roster, assumed_lineup_from=set1_lineup)
        by_seq = {r[0]: r for r in rows}
        for seq, tid, hs, vs, txt in rows:
            actions = []
            mk = KILL.match(txt)
            me = ERR.match(txt)
            ma = ACE.match(txt)
            if mk:
                actions.append(("kill", mk.group(1)))
                if mk.group(2) and mk.group(2) != mk.group(1):
                    actions.append(("assist", mk.group(2)))
            elif me and me.group(2):
                actions.append(("attack_error" if me.group(1) == "Attack error" else "other_error", me.group(2)))
            elif ma and ma.group(1) != "Team":
                actions.append(("ace", ma.group(1)))
            for kind, name in actions:
                if kind == "other_error":
                    continue
                t = team_of(roster, name, (home, away))
                if t is None:
                    rows_out.append((gid, seq, kind, None, name, setn, None, None, None, None, 0.0, "name_not_in_roster"))
                    continue
                out, src = res.get(t, ({}, "missing"))
                got = out.get((seq, kind, name))
                fam_, pos = roster[(t, name)]
                if got is None:
                    why = "no_lineup" if src == "missing" else "not_on_court"
                    rows_out.append((gid, seq, kind, t, name, setn, pos, None, None, None, 0.0, why))
                    continue
                zone, conf, fl = got
                row, label, role = explain(zone, fam_, pos)
                rows_out.append((gid, seq, kind, t, name, setn, pos, zone, row, role, round(conf, 3), ",".join(fl)))
    conn.execute("DELETE FROM play_position_estimates WHERE game_id=?", (gid,))
    conn.executemany(
        """INSERT INTO play_position_estimates
           (game_id, seq, action, team_id, player_name, set_number, box_position,
            est_zone, est_row, est_role, confidence, notes)
           VALUES (?,?,?,?,?,?,?,?,?,?,?,?)""", rows_out)
    conn.commit()
    return len(rows_out)


# ----------------------------------------------------------------- reporting
def coverage(conn, gid=None):
    where = "WHERE action IN ('kill','assist')" + (f" AND game_id={int(gid)}" if gid else "")
    q = f"""SELECT action, COUNT(*), SUM(est_zone IS NOT NULL), SUM(confidence>=0.5), SUM(confidence>=0.8)
            FROM play_position_estimates {where} GROUP BY action"""
    rows = conn.execute(q).fetchall()
    reasons = conn.execute(
        f"SELECT notes, COUNT(*) FROM play_position_estimates {where} AND est_zone IS NULL GROUP BY notes", ).fetchall()
    return rows, reasons


def pick_report_game(conn):
    r = conn.execute(
        """SELECT game_id FROM play_position_estimates GROUP BY game_id
           ORDER BY SUM(est_zone IS NOT NULL) DESC LIMIT 1""").fetchone()
    return r[0] if r else None


def build_report(conn, gid, out):
    names = dict(conn.execute("SELECT team_id, name_short FROM teams"))
    g = conn.execute("SELECT game_date, home_team_id, away_team_id FROM games WHERE game_id=?", (gid,)).fetchone()
    plays = {r[0]: r for r in conn.execute(
        "SELECT seq,set_number,home_score,visitor_score,play_text FROM plays WHERE game_id=?", (gid,))}
    est = conn.execute(
        """SELECT seq,action,team_id,player_name,box_position,est_zone,est_row,est_role,confidence,notes
           FROM play_position_estimates WHERE game_id=? AND est_zone IS NOT NULL AND action IN ('kill','assist')
           ORDER BY seq""", (gid,)).fetchall()
    bykey = defaultdict(list)
    for e in est:
        bykey[e[0]].append(e)
    seqs = sorted(bykey)
    random.Random(7).shuffle(seqs)
    sample = sorted(seqs[:10])
    cov, reasons = coverage(conn)
    cov_g, _ = coverage(conn, gid)

    def cov_table(rows):
        t = "<table><tr><th>Action</th><th>Plays</th><th>Placed</th><th>% placed</th><th>% placed with confidence &ge; 50%</th><th>&ge; 80%</th></tr>"
        for a, n, p, c5, c8 in rows:
            n, p, c5, c8 = n or 0, p or 0, c5 or 0, c8 or 0
            t += f"<tr><td>{a}</td><td>{n}</td><td>{p}</td><td>{100*p/n:.0f}%</td><td>{100*c5/n:.0f}%</td><td>{100*c8/n:.0f}%</td></tr>"
        return t + "</table>"

    body = ""
    for s in sample:
        seq, setn, hs, vs, txt = plays[s]
        body += f"<div class=play><div class=txt>Set {setn}, score {hs}-{vs}: <b>{html.escape(txt)}</b></div><ul>"
        for e in bykey[s]:
            _, action, tid, nm, pos, z, row, role, conf, notes = e
            who = "hitter" if action == "kill" else "setter (assist)"
            body += (f"<li>{who} <b>{html.escape(nm)}</b> ({names.get(tid)}, box-score position {pos}) &rarr; "
                     f"<b>zone {z}</b> ({ZONE_LABEL[z]}, {row} row, acting as {role}) &middot; confidence {conf:.0%}"
                     f"{' &middot; <i>' + html.escape(notes) + '</i>' if notes else ''}</li>")
        body += "</ul></div>"
    page = f"""<!doctype html><meta charset=utf-8><title>Position estimates</title>
<style>body{{background:#0f1218;color:#e6e9ef;font:15px/1.5 -apple-system,Segoe UI,sans-serif;max-width:900px;margin:2rem auto;padding:0 1rem}}
h1,h2{{color:#fff}}.play{{background:#181d27;border:1px solid #2a3140;border-radius:8px;padding:.6rem 1rem;margin:.7rem 0}}
table{{border-collapse:collapse;width:100%}}td,th{{border:1px solid #2a3140;padding:.35rem .6rem;text-align:left}}th{{background:#181d27}}
.note{{color:#aab3c5}}</style>
<h1>Position estimator &ndash; sanity check</h1>
<p class=note>Game {gid}: {names.get(g[1])} vs {names.get(g[2])} on {g[0]}. Zones are ESTIMATES (no public source gives real court position).
Zone 1 = right back (server), then clockwise: 2 right front, 3 middle front, 4 left front, 5 left back, 6 middle back.
Read each line: does the zone make sense for the player's role? Middles should hit from zone 3 (front row), outsides from zone 4, setters mostly assist.</p>
<h2>10 sampled plays</h2>{body}
<h2>Coverage &ndash; this game</h2>{cov_table(cov_g)}
<h2>Coverage &ndash; every game loaded</h2>{cov_table(cov)}
<p class=note>Plays left unplaced, by reason: {', '.join(f'{r or "?"}: {c}' for r, c in reasons) or 'none'}.
&ldquo;Dig&rdquo; plays are not in the public play-by-play text, so digs cannot be placed.</p>"""
    Path(out).write_text(page)
    return out, sample, cov, reasons


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["run", "report"])
    ap.add_argument("--game", type=int)
    ap.add_argument("--db", default=str(DB_PATH))
    ap.add_argument("--out", default=str(HERE / "position_report.html"))
    a = ap.parse_args()
    conn = sqlite3.connect(a.db)
    migrate(conn)
    if a.cmd == "run":
        ids = [a.game] if a.game else [r[0] for r in conn.execute("SELECT game_id FROM games ORDER BY game_id")]
        for i, gid in enumerate(ids, 1):
            n = estimate_game(conn, gid)
            print(f"[{i}/{len(ids)}] game {gid}: {n} estimates", flush=True)
    else:
        gid = a.game or pick_report_game(conn)
        if gid is None:
            sys.exit("No estimates yet - run 'python3 position_estimator.py run' first.")
        out, sample, cov, reasons = build_report(conn, gid, a.out)
        print("Report:", out)
        for r in cov:
            print(f"{r[0]}: {r[2]}/{r[1]} placed ({100*(r[2] or 0)/r[1]:.0f}%)")


if __name__ == "__main__":
    main()
