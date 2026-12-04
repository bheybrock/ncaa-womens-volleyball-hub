-- S5: estimated court zones. Safe to run repeatedly. Plain SQL (SQLite now, Postgres/MySQL later).
CREATE TABLE IF NOT EXISTS play_position_estimates (
    game_id      INTEGER NOT NULL REFERENCES games(game_id),
    seq          INTEGER NOT NULL,        -- matches plays.seq
    action       TEXT NOT NULL,           -- kill, assist, attack_error, ace
    team_id      INTEGER,
    player_name  TEXT NOT NULL,
    set_number   INTEGER,
    box_position TEXT,                    -- position from the box score (S, OH, MB, ...)
    est_zone     INTEGER,                 -- 1-6, NULL = could not place
    est_row      TEXT,                    -- front / back
    est_role     TEXT,                    -- outside, middle, right-side/opposite, back-row
    confidence   REAL NOT NULL,           -- 0-1, how sure we are of est_zone (0 = unplaced)
    notes        TEXT,                    -- guesses made, or why unplaced
    PRIMARY KEY (game_id, seq, action, player_name)
);
CREATE INDEX IF NOT EXISTS idx_pos_est_game ON play_position_estimates(game_id);
