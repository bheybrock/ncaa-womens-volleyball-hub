-- S3 migration: ESPN scores, schedule and AVCA poll. Safe to run repeatedly.
-- (The extra column on `games` is added by load_espn.py, since SQLite has no "ADD COLUMN IF NOT EXISTS".)

CREATE TABLE IF NOT EXISTS espn_teams (
    espn_team_id  INTEGER PRIMARY KEY,   -- ESPN's own team id
    location      TEXT,                  -- e.g. "Nebraska"
    display_name  TEXT,
    abbreviation  TEXT,
    ncaa_team_id  INTEGER REFERENCES teams(team_id)  -- NULL when no match was found
);

CREATE TABLE IF NOT EXISTS espn_games (
    espn_game_id  INTEGER PRIMARY KEY,
    game_date     TEXT NOT NULL,         -- YYYY-MM-DD (US Eastern, as ESPN lists it)
    start_utc     TEXT,
    status        TEXT,                  -- scheduled / in_progress / final
    home_espn_id  INTEGER NOT NULL REFERENCES espn_teams(espn_team_id),
    away_espn_id  INTEGER NOT NULL REFERENCES espn_teams(espn_team_id),
    home_sets     INTEGER,               -- sets won
    away_sets     INTEGER,
    home_rank     INTEGER,               -- AVCA rank at game time, if ranked
    away_rank     INTEGER,
    venue         TEXT,
    ncaa_game_id  INTEGER REFERENCES games(game_id)   -- NULL when not matched to an NCAA game
);

CREATE TABLE IF NOT EXISTS avca_poll (
    poll_date     TEXT NOT NULL,         -- YYYY-MM-DD
    headline      TEXT,                  -- e.g. "... Top 25 Poll: Week 16"
    rank          INTEGER NOT NULL,
    previous_rank INTEGER,
    espn_team_id  INTEGER NOT NULL REFERENCES espn_teams(espn_team_id),
    points        REAL,
    first_place_votes INTEGER,
    record        TEXT,
    PRIMARY KEY (poll_date, rank)
);

CREATE INDEX IF NOT EXISTS idx_espn_games_date ON espn_games(game_date);
