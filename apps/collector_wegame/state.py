"""Windows 采集器的独立爬取状态。"""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path

from contracts.models import MatchRecord

from .source import PlayerRef

SCHEMA = """
CREATE TABLE IF NOT EXISTS crawl_players (
    area_id INTEGER NOT NULL,
    player_id TEXT NOT NULL,
    display_name TEXT NOT NULL,
    status TEXT NOT NULL,
    depth INTEGER NOT NULL,
    discovered_from_match_id TEXT,
    attempts INTEGER NOT NULL DEFAULT 0,
    last_error TEXT,
    first_seen_at TEXT NOT NULL,
    last_crawled_at TEXT,
    PRIMARY KEY (area_id, player_id)
);
CREATE TABLE IF NOT EXISTS collected_matches (
    area_id INTEGER NOT NULL,
    match_id TEXT NOT NULL,
    payload_json TEXT NOT NULL,
    collected_at TEXT NOT NULL,
    exported_batch_id TEXT,
    PRIMARY KEY (area_id, match_id)
);
CREATE INDEX IF NOT EXISTS idx_crawl_status ON crawl_players(area_id, status, depth);
CREATE INDEX IF NOT EXISTS idx_export_pending ON collected_matches(exported_batch_id, collected_at);
"""


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def connect(path: str | Path) -> sqlite3.Connection:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(target)
    db.row_factory = sqlite3.Row
    db.executescript(SCHEMA)
    db.commit()
    return db


def enqueue(db: sqlite3.Connection, player: PlayerRef, depth: int, source_match: str = "") -> None:
    db.execute(
        """
        INSERT INTO crawl_players(
            area_id, player_id, display_name, status, depth,
            discovered_from_match_id, first_seen_at
        ) VALUES (?, ?, ?, 'pending', ?, ?, ?)
        ON CONFLICT(area_id, player_id) DO UPDATE SET
            display_name=excluded.display_name,
            depth=MIN(crawl_players.depth, excluded.depth)
        """,
        (player.area_id, player.player_id, player.display_name, depth, source_match or None, now_iso()),
    )


def requeue_due(db: sqlite3.Connection, area_id: int, hours: float) -> None:
    db.execute(
        "UPDATE crawl_players SET status='pending' WHERE area_id=? AND status IN ('crawling','failed')",
        (area_id,),
    )
    if hours == 0:
        return
    cutoff = (datetime.now(timezone.utc) - timedelta(hours=hours)).isoformat(timespec="seconds")
    db.execute(
        "UPDATE crawl_players SET status='pending' WHERE area_id=? AND status='done' AND last_crawled_at<?",
        (area_id, cutoff),
    )


def next_player(db: sqlite3.Connection, area_id: int) -> sqlite3.Row | None:
    return db.execute(
        "SELECT * FROM crawl_players WHERE area_id=? AND status='pending' ORDER BY depth, first_seen_at LIMIT 1",
        (area_id,),
    ).fetchone()


def set_status(db: sqlite3.Connection, area_id: int, player_id: str, status: str, error: str = "") -> None:
    db.execute(
        """
        UPDATE crawl_players SET status=?, attempts=attempts+CASE WHEN ?='crawling' THEN 1 ELSE 0 END,
        last_error=?, last_crawled_at=CASE WHEN ? IN ('done','failed') THEN ? ELSE last_crawled_at END
        WHERE area_id=? AND player_id=?
        """,
        (status, status, error or None, status, now_iso(), area_id, player_id),
    )


def has_match(db: sqlite3.Connection, area_id: int, match_id: str) -> bool:
    return db.execute(
        "SELECT 1 FROM collected_matches WHERE area_id=? AND match_id=?",
        (area_id, match_id),
    ).fetchone() is not None


def save_match(db: sqlite3.Connection, match: MatchRecord) -> None:
    db.execute(
        """
        INSERT INTO collected_matches(area_id, match_id, payload_json, collected_at)
        VALUES (?, ?, ?, ?)
        ON CONFLICT(area_id, match_id) DO UPDATE SET
            payload_json=excluded.payload_json, collected_at=excluded.collected_at
        """,
        (match.area_id, match.match_id, json.dumps(match.to_dict(), ensure_ascii=False), now_iso()),
    )


def pending_matches(db: sqlite3.Connection) -> list[MatchRecord]:
    rows = db.execute(
        "SELECT payload_json FROM collected_matches WHERE exported_batch_id IS NULL ORDER BY collected_at, area_id, match_id"
    ).fetchall()
    return [MatchRecord.from_dict(json.loads(row["payload_json"])) for row in rows]


def mark_exported(db: sqlite3.Connection, matches: list[MatchRecord], batch_id: str) -> None:
    db.executemany(
        "UPDATE collected_matches SET exported_batch_id=? WHERE area_id=? AND match_id=?",
        [(batch_id, match.area_id, match.match_id) for match in matches],
    )
