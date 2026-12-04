-- Plain SQL that works in SQLite now and in Postgres/MySQL later (minor type tweaks only).

CREATE TABLE IF NOT EXISTS teams (
    team_id     INTEGER PRIMARY KEY,   -- NCAA's own team id
    seo_name    TEXT,                  -- e.g. "clemson"
    name_short  TEXT,
    name_full   TEXT,
    mascot      TEXT,
    color       TEXT
);

CREATE TABLE IF NOT EXISTS games (
    game_id       INTEGER PRIMARY KEY, -- NCAA's own game id
    game_date     TEXT NOT NULL,       -- YYYY-MM-DD
    start_epoch   INTEGER,
    status        TEXT,                -- final, etc.
    home_team_id  INTEGER NOT NULL REFERENCES teams(team_id),
    away_team_id  INTEGER NOT NULL REFERENCES teams(team_id),
    home_sets     INTEGER,             -- sets won
    away_sets     INTEGER
);

-- The API has no player ids, so a player = team + first + last name.
CREATE TABLE IF NOT EXISTS players (
    player_id   INTEGER PRIMARY KEY AUTOINCREMENT,
    team_id     INTEGER NOT NULL REFERENCES teams(team_id),
    first_name  TEXT NOT NULL,
    last_name   TEXT NOT NULL,
    UNIQUE (team_id, first_name, last_name)
);

-- One row per player listed in a game's box score (including players who did not play).
CREATE TABLE IF NOT EXISTS player_game_stats (
    game_id             INTEGER NOT NULL REFERENCES games(game_id),
    player_id           INTEGER NOT NULL REFERENCES players(player_id),
    team_id             INTEGER NOT NULL REFERENCES teams(team_id),
    jersey_number       TEXT,
    position            TEXT,
    starter             INTEGER,
    participated        INTEGER,
    sets_played         INTEGER,
    kills               INTEGER,
    attack_errors       INTEGER,
    attack_attempts     INTEGER,
    hitting_pct         REAL,
    assists             INTEGER,
    set_errors          INTEGER,
    set_attempts        INTEGER,
    service_aces        INTEGER,
    service_errors      INTEGER,
    serve_attempts      INTEGER,
    digs                INTEGER,
    reception_attempts  INTEGER,
    reception_errors    INTEGER,
    block_solos         INTEGER,
    block_assists       INTEGER,
    blocking_errors     INTEGER,
    total_blocks        REAL,
    ball_handling_errors INTEGER,
    points              REAL,
    PRIMARY KEY (game_id, player_id)
);

-- Raw play-by-play, kept as-is (text only) for later position estimation.
CREATE TABLE IF NOT EXISTS plays (
    game_id        INTEGER NOT NULL REFERENCES games(game_id),
    seq            INTEGER NOT NULL,   -- order within the game
    set_number     INTEGER,
    team_id        INTEGER,            -- team the entry belongs to
    clock          TEXT,
    home_score     INTEGER,
    visitor_score  INTEGER,
    play_text      TEXT NOT NULL,
    PRIMARY KEY (game_id, seq)
);

-- Games seen on a scoreboard but not stored (e.g. no box score published).
CREATE TABLE IF NOT EXISTS skipped_games (
    game_id    INTEGER PRIMARY KEY,
    game_date  TEXT,
    reason     TEXT
);

CREATE INDEX IF NOT EXISTS idx_games_date ON games(game_date);
CREATE INDEX IF NOT EXISTS idx_stats_player ON player_game_stats(player_id);
