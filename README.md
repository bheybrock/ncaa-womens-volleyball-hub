# NCAA Women's Volleyball Hub

A free, public website with NCAA Division I women's volleyball teams, standings, the tournament bracket, player rankings, and player pages with an **estimated** court diagram.

**Live site:** https://bheybrock.github.io/ncaa-womens-volleyball-hub/

Data comes from the NCAA (through the unofficial ncaa-api.henrygd.me) and ESPN. Court positions are estimates, not official tracking.

## How it stays up to date (nothing for you to do)

Every night (and again mid-day) a GitHub "Action" fetches new games, rebuilds the site, and publishes it. The saved data lives in the **data-seed** release of this repo (a compressed copy, about 30 MB). If the fetch fails one night (for example the data source is down), the site is still rebuilt and published from the last saved data.

## Refresh right now

1. Open the **Actions** tab on GitHub.
2. Click **Update data and publish site**, then **Run workflow**.
3. Wait a few minutes. The footer of the site shows "Games through…" so you can confirm.

Untick "Fetch new games first?" to only rebuild the site without fetching.

## Stop the nightly job after the season

Actions tab → **Update data and publish site** → the "…" menu → **Disable workflow**. The site stays online.

## For the curious: updating from your own computer

1. `python3 pipeline/refresh.py` (needs `pipeline/volleyball.db`; it is never committed because it's huge)
2. `python3 build_site.py` (writes the website into `site/`)
3. `python3 scripts/make_seed.py pipeline/volleyball.db volleyball-seed.db.gz`, then upload it with
   `gh release upload data-seed volleyball-seed.db.gz pipeline/refresh_status.json --clobber`

Website pages live in `site_src/`; the data code lives in `pipeline/`.

## Why the data is stored this way

Rebuilding everything from scratch would mean thousands of polite, slow requests (hours). So the saved data is kept as a release file and each night only fetches what's new. The big database and every play-by-play row are never committed to the repo.
