"""One command to bring volleyball.db up to date.

Usage:
  python3 refresh.py                # catch up since the last successful run
  python3 refresh.py --days 3       # ignore the saved status, look back 3 days
  python3 refresh.py --offline      # ESPN step uses cached data only (NCAA step may still fetch)

What it does, in order:
  1. NCAA games for each day since the last successful run (new games only)
  2. ESPN scores/schedule + the current AVCA poll
  3. Team conferences (one request; used to group the teams page)
  4. Tournament bracket: official NCAA field (or a projected one), results, winners advanced
  5. Position estimates for games that don't have any yet
  6. verify.py, verify_espn.py and verify_tournament.py

Safety: all work happens on a COPY of the database. The copy replaces the real
file only if every step and every check passed, so a crash, a network failure or
a failed check can never leave volleyball.db half-updated. The previous file is
kept as volleyball.db.prev. Re-running is always safe (nothing is added twice).

Polite: the loaders wait 2 seconds between requests and back off on errors;
responses are cached in cache/. At most --max-days days are fetched per run
(default 14); a longer gap is caught up over several runs.
Last-run result: refresh_status.json. Full log of each run: refresh_logs/.
"""
import argparse
import datetime as dt
import json
import os
import sqlite3
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).parent
DB = HERE / "volleyball.db"
STATUS = HERE / "refresh_status.json"
LOCK = HERE / "refresh.lock"
CACHE = HERE / "cache"
LOGS = HERE / "refresh_logs"
DEFAULT_DAYS = 7
OVERLAP = 2  # re-check the last couple of days: games finish late and scores get corrected


def read_status():
    try:
        return json.loads(STATUS.read_text())
    except (OSError, ValueError):
        return {}


def write_status(d):
    tmp = STATUS.with_suffix(".tmp")
    tmp.write_text(json.dumps(d, indent=2))
    os.replace(tmp, STATUS)


def counts(db):
    c = sqlite3.connect(db)
    try:
        def n(sql):
            try:
                return c.execute(sql).fetchone()[0]
            except sqlite3.Error:
                return 0
        return {"games": n("select count(*) from games"), "skipped": n("select count(*) from skipped_games"),
                "espn_games": n("select count(*) from espn_games"), "poll_rows": n("select count(*) from avca_poll"),
                "estimated_games": n("select count(distinct game_id) from play_position_estimates"),
                "tournament_decided": n("select count(*) from tournament_games where winner is not null")}
    finally:
        c.close()


def run(cmd, env, log, label):
    log(f"--- {label}")
    p = subprocess.run([sys.executable, *cmd], cwd=HERE, env=env, capture_output=True, text=True)
    for line in (p.stdout + p.stderr).splitlines():
        log("    " + line)
    if p.returncode:
        raise RuntimeError(f"{label} failed (exit {p.returncode})")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--days", type=int, help="look back this many days instead of using the saved status")
    ap.add_argument("--max-days", type=int, default=14, help="most days of NCAA games fetched per run")
    ap.add_argument("--ci", action="store_true", help="skip the checks that compare against cached source files (used by the nightly GitHub job, which starts with an empty cache)")
    ap.add_argument("--offline", action="store_true", help="ESPN step uses cached data only")
    args = ap.parse_args()

    LOGS.mkdir(exist_ok=True)
    stamp = dt.datetime.now().strftime("%Y%m%d-%H%M%S")
    logfile = open(LOGS / f"refresh-{stamp}.log", "w")

    def log(msg):
        print(msg, flush=True)
        logfile.write(msg + "\n")
        logfile.flush()

    # One refresh at a time (a stale lock older than 6 hours is ignored).
    if LOCK.exists() and time.time() - LOCK.stat().st_mtime < 6 * 3600:
        log("Another refresh appears to be running (refresh.lock). Exiting without changes.")
        return 2
    LOCK.write_text(str(os.getpid()))

    today = dt.date.today()
    status = read_status()
    started = dt.datetime.now().isoformat(timespec="seconds")
    work = HERE / "volleyball.db.work"
    try:
        if args.days is not None:
            start = today - dt.timedelta(days=args.days)
        elif status.get("covered_through"):
            start = dt.date.fromisoformat(status["covered_through"]) - dt.timedelta(days=OVERLAP)
        else:
            start = today - dt.timedelta(days=DEFAULT_DAYS)
        start = min(start, today)
        n_days = min((today - start).days + 1, args.max_days)
        through = start + dt.timedelta(days=n_days - 1)
        log(f"Refresh started {started}. NCAA window: {start} to {through} ({n_days} days)")

        # Scoreboards fetched while games were still in progress must not be reused.
        for i in range(n_days):
            day = start + dt.timedelta(days=i)
            if (today - day).days <= OVERLAP:
                (CACHE / f"scoreboard_{day}.json").unlink(missing_ok=True)

        # Work on a copy so the real database is only replaced after everything passed.
        for f in (work, Path(str(work) + "-journal")):
            f.unlink(missing_ok=True)
        if DB.exists():
            src, dst = sqlite3.connect(DB), sqlite3.connect(work)
            src.backup(dst)
            src.close()
            dst.close()
        before = counts(work) if work.exists() else counts(":memory:")
        env = dict(os.environ, VOLLEYBALL_DB=str(work))

        run(["load_games.py", "--start", str(start), "--days", str(n_days), "--db", str(work)], env, log, "1/7 NCAA games")
        espn = ["load_espn.py", "--days", str(max(2, (today - start).days)), "--db", str(work)]
        run(espn + (["--offline"] if args.offline else []), env, log, "2/7 ESPN scores + AVCA poll")
        run(["load_conferences.py", "--db", str(work)] + (["--offline"] if args.offline else []), env, log, "3/7 team conferences")
        run(["load_tournament.py", "--db", str(work)] + (["--offline"] if args.offline else []), env, log, "4/7 tournament bracket + results")
        run(["load_set_scores.py", "--db", str(work)] + (["--offline"] if args.offline else []), env, log, "4b/7 tournament set scores")

        sys.path.insert(0, str(HERE))
        import position_estimator as pe
        c = sqlite3.connect(work)
        pe.migrate(c)
        new = [r[0] for r in c.execute(
            "SELECT game_id FROM games WHERE game_id NOT IN (SELECT DISTINCT game_id FROM play_position_estimates) ORDER BY game_id")]
        log(f"--- 5/7 Position estimates for {len(new)} new game(s)")
        for gid in new:
            log(f"    game {gid}: {pe.estimate_game(c, gid)} estimates")
        ok = c.execute("PRAGMA integrity_check").fetchone()[0]
        c.close()
        if ok != "ok":
            raise RuntimeError(f"database integrity check failed: {ok}")

        if not args.ci:
            run(["verify.py"], env, log, "6/7 verify.py")
            run(["verify_espn.py"], env, log, "6/7 verify_espn.py")
        run(["verify_tournament.py"], env, log, "7/7 verify_tournament.py")

        after = counts(work)
        if DB.exists():
            os.replace(DB, HERE / "volleyball.db.prev")
        os.replace(work, DB)
        status.update(last_run=started, last_result="success", error=None, covered_through=str(through),
                      last_success=dt.datetime.now().isoformat(timespec="seconds"), before=before, after=after)
        write_status(status)
        log("\nSUMMARY: SUCCESS")
        for k in after:
            log(f"  {k}: {before[k]} -> {after[k]} ({after[k] - before[k]:+d})")
        if through < today:
            log(f"  Caught up through {through}; run again to continue to today.")
        return 0
    except Exception as e:  # noqa: BLE001 - report anything, never touch the real DB
        status.update(last_run=started, last_result="failed", error=str(e))
        write_status(status)
        log(f"\nSUMMARY: FAILED - {e}\n  volleyball.db was NOT changed. Fix the problem (or just try again later); progress is cached.")
        return 1
    finally:
        for f in (work, Path(str(work) + "-journal")):
            f.unlink(missing_ok=True)
        LOCK.unlink(missing_ok=True)
        logfile.close()


if __name__ == "__main__":
    sys.exit(main())
