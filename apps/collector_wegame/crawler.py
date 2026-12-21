"""Windows 采集器的目标模式玩家扩散。"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from pathlib import Path

from contracts.batch import write_batch

from .source import PlayerRef, WeGameSource
from .state import (
    enqueue, has_match, mark_exported, next_player, pending_matches,
    requeue_due, save_match, set_status,
)


@dataclass(slots=True)
class CrawlResult:
    players: int
    new_matches: int
    exported_matches: int
    batch_path: Path | None


def crawl_and_export(
    source: WeGameSource,
    db: sqlite3.Connection,
    area_ids: list[int],
    queue_ids: set[int],
    output_dir: str | Path,
    max_players_per_area: int = 100,
    max_games_per_player: int = 500,
    recrawl_hours: float = 24,
    progress=print,
) -> CrawlResult:
    processed = 0
    new_matches = 0
    for area_id in area_ids:
        requeue_due(db, area_id, recrawl_hours)
        seed = source.get_seed_player(area_id)
        if seed is None:
            progress(f"  - 大区 {area_id}: 无角色，跳过")
            continue
        enqueue(db, seed, 0)
        db.commit()
        area_processed = 0
        while max_players_per_area == 0 or area_processed < max_players_per_area:
            row = next_player(db, area_id)
            if row is None:
                break
            player_id = str(row["player_id"])
            name = str(row["display_name"])
            depth = int(row["depth"])
            set_status(db, area_id, player_id, "crawling")
            db.commit()
            try:
                offset = 0
                scanned = 0
                while scanned < max_games_per_player:
                    limit = min(10, max_games_per_player - scanned)
                    summaries = source.list_matches(area_id, player_id, offset, limit)
                    if not summaries:
                        break
                    for summary in summaries:
                        scanned += 1
                        if summary.queue_id not in queue_ids or has_match(db, area_id, summary.match_id):
                            continue
                        match = source.get_match(area_id, summary.match_id, player_id)
                        if match.queue_id not in queue_ids:
                            continue
                        save_match(db, match)
                        new_matches += 1
                        for participant in match.participants:
                            enqueue(
                                db,
                                PlayerRef(area_id, participant.player_id, participant.display_name),
                                depth + 1,
                                match.match_id,
                            )
                    db.commit()
                    offset += len(summaries)
                    if len(summaries) < limit:
                        break
                set_status(db, area_id, player_id, "done")
                processed += 1
                area_processed += 1
                progress(f"  - {name}: 扫描 {scanned} 场，深度 {depth}")
            except Exception as exc:
                set_status(db, area_id, player_id, "failed", str(exc))
                progress(f"  ! {name}: {exc}")
            db.commit()

    export_records = pending_matches(db)
    if not export_records:
        return CrawlResult(processed, new_matches, 0, None)
    ready, _manifest, meta = write_batch(export_records, output_dir, source="wegame")
    mark_exported(db, export_records, meta.batch_id)
    db.commit()
    return CrawlResult(processed, new_matches, len(export_records), ready)
