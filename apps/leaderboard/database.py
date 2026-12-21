"""Ubuntu 排行榜系统的 SQLite 存储。"""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

from contracts.models import MatchRecord


SCHEMA = """
CREATE TABLE IF NOT EXISTS import_batches (
    batch_id      TEXT PRIMARY KEY,
    source        TEXT NOT NULL,
    schema_version TEXT NOT NULL,
    sha256        TEXT NOT NULL,
    records       INTEGER NOT NULL,
    imported_at   TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS players (
    area_id       INTEGER NOT NULL,
    player_id     TEXT NOT NULL,
    display_name  TEXT NOT NULL,
    first_seen_at TEXT NOT NULL,
    last_seen_at  TEXT NOT NULL,
    PRIMARY KEY (area_id, player_id)
);

CREATE TABLE IF NOT EXISTS matches (
    area_id          INTEGER NOT NULL,
    match_id         TEXT NOT NULL,
    queue_id         INTEGER NOT NULL,
    game_mode        TEXT NOT NULL,
    game_type        TEXT NOT NULL,
    map_id           INTEGER NOT NULL,
    patch            TEXT NOT NULL,
    started_at       REAL NOT NULL,
    duration_seconds INTEGER NOT NULL,
    early_surrender  INTEGER NOT NULL,
    source_batch_id  TEXT NOT NULL,
    imported_at      TEXT NOT NULL,
    PRIMARY KEY (area_id, match_id)
);

CREATE TABLE IF NOT EXISTS participants (
    area_id             INTEGER NOT NULL,
    match_id            TEXT NOT NULL,
    player_id           TEXT NOT NULL,
    display_name        TEXT NOT NULL,
    team_id             INTEGER NOT NULL,
    champion_id         INTEGER NOT NULL,
    role                TEXT NOT NULL,
    win                 INTEGER NOT NULL,
    kills               INTEGER NOT NULL,
    deaths              INTEGER NOT NULL,
    assists             INTEGER NOT NULL,
    damage_to_champions INTEGER NOT NULL,
    damage_taken        INTEGER NOT NULL,
    gold_earned         INTEGER NOT NULL,
    minions_killed      INTEGER NOT NULL,
    vision_score        INTEGER NOT NULL,
    cc_seconds          INTEGER NOT NULL,
    game_score          REAL NOT NULL,
    mvp                 INTEGER NOT NULL,
    svp                 INTEGER NOT NULL,
    afk                 INTEGER NOT NULL,
    surrendered         INTEGER NOT NULL,
    items_json          TEXT NOT NULL,
    spells_json         TEXT NOT NULL,
    perks_json          TEXT NOT NULL,
    PRIMARY KEY (area_id, match_id, player_id),
    FOREIGN KEY (area_id, match_id) REFERENCES matches(area_id, match_id)
);

CREATE TABLE IF NOT EXISTS ratings (
    area_id            INTEGER NOT NULL,
    rank_no            INTEGER NOT NULL,
    player_id          TEXT NOT NULL,
    display_name       TEXT NOT NULL,
    mu                 REAL NOT NULL,
    sigma              REAL NOT NULL,
    skill_score        REAL NOT NULL,
    games              INTEGER NOT NULL,
    wins               INTEGER NOT NULL,
    losses             INTEGER NOT NULL,
    win_rate           REAL NOT NULL,
    kills              INTEGER NOT NULL,
    deaths             INTEGER NOT NULL,
    assists            INTEGER NOT NULL,
    kda                REAL NOT NULL,
    avg_kills          REAL NOT NULL,
    avg_deaths         REAL NOT NULL,
    avg_assists        REAL NOT NULL,
    kill_participation REAL NOT NULL,
    dpm                REAL NOT NULL,
    damage_share       REAL NOT NULL,
    damage_taken_pm    REAL NOT NULL,
    gpm                REAL NOT NULL,
    cspm               REAL NOT NULL,
    vision_pm          REAL NOT NULL,
    cc_pm              REAL NOT NULL,
    damage_gold_efficiency REAL NOT NULL,
    gold_share         REAL NOT NULL,
    cs_share           REAL NOT NULL,
    damage_taken_share REAL NOT NULL,
    vision_share       REAL NOT NULL,
    kda_cv             REAL NOT NULL,
    dpm_cv             REAL NOT NULL,
    mvp_rate           REAL NOT NULL,
    svp_rate           REAL NOT NULL,
    top_damage_games   INTEGER NOT NULL,
    top_kp_games       INTEGER NOT NULL,
    top_vision_games   INTEGER NOT NULL,
    champion_pool      INTEGER NOT NULL,
    mvps               INTEGER NOT NULL,
    svps               INTEGER NOT NULL,
    last_match_at      REAL NOT NULL,
    updated_at         TEXT NOT NULL,
    PRIMARY KEY (area_id, player_id)
);

CREATE TABLE IF NOT EXISTS rating_history (
    area_id     INTEGER NOT NULL,
    match_id    TEXT NOT NULL,
    player_id   TEXT NOT NULL,
    mu          REAL NOT NULL,
    sigma       REAL NOT NULL,
    skill_score REAL NOT NULL,
    PRIMARY KEY (area_id, match_id, player_id)
);

CREATE INDEX IF NOT EXISTS idx_matches_time ON matches(area_id, started_at, match_id);
CREATE INDEX IF NOT EXISTS idx_participants_player ON participants(area_id, player_id);
CREATE INDEX IF NOT EXISTS idx_ratings_rank ON ratings(area_id, rank_no);
"""

RATING_MIGRATIONS: dict[str, str] = {
    "damage_gold_efficiency": "REAL NOT NULL DEFAULT 0",
    "gold_share": "REAL NOT NULL DEFAULT 0",
    "cs_share": "REAL NOT NULL DEFAULT 0",
    "damage_taken_share": "REAL NOT NULL DEFAULT 0",
    "vision_share": "REAL NOT NULL DEFAULT 0",
    "kda_cv": "REAL NOT NULL DEFAULT 0",
    "dpm_cv": "REAL NOT NULL DEFAULT 0",
    "mvp_rate": "REAL NOT NULL DEFAULT 0",
    "svp_rate": "REAL NOT NULL DEFAULT 0",
    "top_damage_games": "INTEGER NOT NULL DEFAULT 0",
    "top_kp_games": "INTEGER NOT NULL DEFAULT 0",
    "top_vision_games": "INTEGER NOT NULL DEFAULT 0",
}


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def connect(path: str | Path) -> sqlite3.Connection:
    db_path = Path(path)
    db_path.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(db_path)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA foreign_keys=ON")
    db.execute("PRAGMA journal_mode=WAL")
    db.executescript(SCHEMA)
    existing_columns = {
        str(row[1]) for row in db.execute("PRAGMA table_info(ratings)")
    }
    for name, definition in RATING_MIGRATIONS.items():
        if name not in existing_columns:
            db.execute(f"ALTER TABLE ratings ADD COLUMN {name} {definition}")
    db.execute("PRAGMA user_version=2")
    db.commit()
    return db


def save_match(
    db: sqlite3.Connection,
    match: MatchRecord,
    batch_id: str,
) -> bool:
    match.validate()
    existed = db.execute(
        "SELECT 1 FROM matches WHERE area_id=? AND match_id=?",
        (match.area_id, match.match_id),
    ).fetchone() is not None
    timestamp = now_iso()
    db.execute(
        """
        INSERT INTO matches(
            area_id, match_id, queue_id, game_mode, game_type, map_id, patch,
            started_at, duration_seconds, early_surrender, source_batch_id, imported_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(area_id, match_id) DO UPDATE SET
            queue_id=excluded.queue_id, game_mode=excluded.game_mode,
            game_type=excluded.game_type, map_id=excluded.map_id, patch=excluded.patch,
            started_at=excluded.started_at, duration_seconds=excluded.duration_seconds,
            early_surrender=excluded.early_surrender,
            source_batch_id=excluded.source_batch_id, imported_at=excluded.imported_at
        """,
        (
            match.area_id, match.match_id, match.queue_id, match.game_mode,
            match.game_type, match.map_id, match.patch, match.started_at,
            match.duration_seconds, int(match.early_surrender), batch_id, timestamp,
        ),
    )
    for participant in match.participants:
        db.execute(
            """
            INSERT INTO players(area_id, player_id, display_name, first_seen_at, last_seen_at)
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(area_id, player_id) DO UPDATE SET
                display_name=excluded.display_name, last_seen_at=excluded.last_seen_at
            """,
            (
                match.area_id, participant.player_id, participant.display_name,
                timestamp, timestamp,
            ),
        )
        db.execute(
            """
            INSERT INTO participants(
                area_id, match_id, player_id, display_name, team_id, champion_id,
                role, win, kills, deaths, assists, damage_to_champions, damage_taken,
                gold_earned, minions_killed, vision_score, cc_seconds, game_score,
                mvp, svp, afk, surrendered, items_json, spells_json, perks_json
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(area_id, match_id, player_id) DO UPDATE SET
                display_name=excluded.display_name, team_id=excluded.team_id,
                champion_id=excluded.champion_id, role=excluded.role, win=excluded.win,
                kills=excluded.kills, deaths=excluded.deaths, assists=excluded.assists,
                damage_to_champions=excluded.damage_to_champions,
                damage_taken=excluded.damage_taken, gold_earned=excluded.gold_earned,
                minions_killed=excluded.minions_killed, vision_score=excluded.vision_score,
                cc_seconds=excluded.cc_seconds, game_score=excluded.game_score,
                mvp=excluded.mvp, svp=excluded.svp, afk=excluded.afk,
                surrendered=excluded.surrendered, items_json=excluded.items_json,
                spells_json=excluded.spells_json, perks_json=excluded.perks_json
            """,
            (
                match.area_id, match.match_id, participant.player_id,
                participant.display_name, participant.team_id, participant.champion_id,
                participant.role, int(participant.win), participant.kills,
                participant.deaths, participant.assists, participant.damage_to_champions,
                participant.damage_taken, participant.gold_earned,
                participant.minions_killed, participant.vision_score,
                participant.cc_seconds, participant.game_score, int(participant.mvp),
                int(participant.svp), int(participant.afk), int(participant.surrendered),
                json.dumps(participant.items), json.dumps(participant.spells),
                json.dumps(participant.perks),
            ),
        )
    return not existed


def counts(db: sqlite3.Connection) -> dict[str, int]:
    return {
        table: int(db.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0])
        for table in ("import_batches", "players", "matches", "participants", "ratings")
    }
