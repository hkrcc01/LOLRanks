"""JSONL 数据包的原子写入、校验与读取。"""

from __future__ import annotations

import hashlib
import json
import os
import re
import uuid
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterable

from .models import MatchRecord, SCHEMA_VERSION


@dataclass(slots=True)
class BatchManifest:
    schema_version: str
    batch_id: str
    source: str
    generated_at: str
    data_file: str
    sha256: str
    records: int
    areas: list[int]
    queue_ids: list[int]

    @classmethod
    def from_dict(cls, data: dict) -> "BatchManifest":
        return cls(
            schema_version=str(data.get("schema_version") or ""),
            batch_id=str(data.get("batch_id") or ""),
            source=str(data.get("source") or ""),
            generated_at=str(data.get("generated_at") or ""),
            data_file=str(data.get("data_file") or ""),
            sha256=str(data.get("sha256") or ""),
            records=int(data.get("records", 0)),
            areas=[int(value) for value in data.get("areas", [])],
            queue_ids=[int(value) for value in data.get("queue_ids", [])],
        )


def file_sha256(path: str | Path) -> str:
    digest = hashlib.sha256()
    with Path(path).open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def write_batch(
    matches: Iterable[MatchRecord],
    output_dir: str | Path,
    source: str,
    batch_id: str | None = None,
) -> tuple[Path, Path, BatchManifest]:
    """先写临时文件，完成后再原子更名为 ready。"""
    records = list(matches)
    if not records:
        raise ValueError("不能导出空数据包")
    for match in records:
        match.validate()

    output = Path(output_dir)
    output.mkdir(parents=True, exist_ok=True)
    identifier = batch_id or (
        datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        + "_"
        + uuid.uuid4().hex[:8]
    )
    if identifier in {".", ".."} or not re.fullmatch(r"[A-Za-z0-9._-]+", identifier):
        raise ValueError("batch_id 只能包含字母、数字、点、下划线和连字符")
    ready_path = output / f"{identifier}.jsonl.ready"
    data_tmp = output / f"{identifier}.jsonl.tmp"
    manifest_path = output / f"{identifier}.manifest.json"
    manifest_tmp = output / f"{identifier}.manifest.tmp"
    if ready_path.exists() or manifest_path.exists():
        raise ValueError(f"批次 {identifier} 已存在，拒绝覆盖")

    with data_tmp.open("w", encoding="utf-8", newline="\n") as stream:
        for match in records:
            envelope = {
                "schema_version": SCHEMA_VERSION,
                "record_type": "match",
                "source": source,
                "match": match.to_dict(),
            }
            stream.write(json.dumps(envelope, ensure_ascii=False, separators=(",", ":")))
            stream.write("\n")
        stream.flush()
        os.fsync(stream.fileno())
    os.replace(data_tmp, ready_path)

    manifest = BatchManifest(
        schema_version=SCHEMA_VERSION,
        batch_id=identifier,
        source=source,
        generated_at=datetime.now(timezone.utc).isoformat(timespec="seconds"),
        data_file=ready_path.name,
        sha256=file_sha256(ready_path),
        records=len(records),
        areas=sorted({match.area_id for match in records}),
        queue_ids=sorted({match.queue_id for match in records}),
    )
    manifest_tmp.write_text(
        json.dumps(asdict(manifest), ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    os.replace(manifest_tmp, manifest_path)
    return ready_path, manifest_path, manifest


def read_batch(manifest_path: str | Path) -> tuple[BatchManifest, list[MatchRecord]]:
    manifest_file = Path(manifest_path)
    payload = json.loads(manifest_file.read_text(encoding="utf-8"))
    manifest = BatchManifest.from_dict(payload)
    if manifest.schema_version != SCHEMA_VERSION:
        raise ValueError(
            f"不支持的数据版本 {manifest.schema_version}，当前为 {SCHEMA_VERSION}"
        )
    if not manifest.batch_id or not manifest.data_file:
        raise ValueError("数据包 manifest 缺少必填字段")
    data_path = manifest_file.parent / manifest.data_file
    if not data_path.is_file():
        raise ValueError(f"数据文件不存在: {data_path}")
    actual_hash = file_sha256(data_path)
    if actual_hash != manifest.sha256:
        raise ValueError(f"数据包 {manifest.batch_id} SHA256 校验失败")

    matches: list[MatchRecord] = []
    with data_path.open("r", encoding="utf-8") as stream:
        for line_no, line in enumerate(stream, 1):
            if not line.strip():
                continue
            try:
                envelope = json.loads(line)
            except json.JSONDecodeError as exc:
                raise ValueError(f"{data_path.name} 第 {line_no} 行不是有效 JSON") from exc
            if envelope.get("schema_version") != SCHEMA_VERSION:
                raise ValueError(f"{data_path.name} 第 {line_no} 行版本不匹配")
            if envelope.get("record_type") != "match":
                raise ValueError(f"{data_path.name} 第 {line_no} 行记录类型不支持")
            matches.append(MatchRecord.from_dict(envelope.get("match", {})))
    if len(matches) != manifest.records:
        raise ValueError(
            f"数据包声明 {manifest.records} 条，实际读取 {len(matches)} 条"
        )
    return manifest, matches
