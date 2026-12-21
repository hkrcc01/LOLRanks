"""版本化数据包导入器。"""

from __future__ import annotations

import shutil
import sqlite3
from dataclasses import dataclass
from pathlib import Path

from contracts.batch import read_batch

from .database import now_iso, save_match


@dataclass(slots=True)
class ImportResult:
    batches: int = 0
    skipped_batches: int = 0
    matches: int = 0
    new_matches: int = 0


def discover_manifests(path: str | Path) -> list[Path]:
    target = Path(path)
    if target.is_file():
        return [target]
    if not target.is_dir():
        raise ValueError(f"导入路径不存在: {target}")
    return sorted(target.glob("*.manifest.json"))


def import_batches(
    db: sqlite3.Connection,
    path: str | Path,
    archive_dir: str | Path | None = None,
) -> ImportResult:
    result = ImportResult()
    manifests = discover_manifests(path)
    if not manifests:
        raise ValueError(f"未找到 *.manifest.json: {path}")

    for manifest_path in manifests:
        manifest, matches = read_batch(manifest_path)
        existing = db.execute(
            "SELECT sha256 FROM import_batches WHERE batch_id=?",
            (manifest.batch_id,),
        ).fetchone()
        if existing:
            if existing["sha256"] != manifest.sha256:
                raise ValueError(f"批次 {manifest.batch_id} 与已导入数据同名但校验值不同")
            result.skipped_batches += 1
            continue

        try:
            db.execute("BEGIN")
            for match in matches:
                result.new_matches += int(save_match(db, match, manifest.batch_id))
            db.execute(
                """
                INSERT INTO import_batches(
                    batch_id, source, schema_version, sha256, records, imported_at
                ) VALUES (?, ?, ?, ?, ?, ?)
                """,
                (
                    manifest.batch_id, manifest.source, manifest.schema_version,
                    manifest.sha256, manifest.records, now_iso(),
                ),
            )
            db.commit()
        except Exception:
            db.rollback()
            raise
        result.batches += 1
        result.matches += len(matches)

        if archive_dir:
            archive = Path(archive_dir)
            archive.mkdir(parents=True, exist_ok=True)
            data_path = manifest_path.parent / manifest.data_file
            shutil.move(str(data_path), str(archive / data_path.name))
            shutil.move(str(manifest_path), str(archive / manifest_path.name))

    return result
