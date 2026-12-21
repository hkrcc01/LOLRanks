"""可版本化的跨系统数据模型。"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any

SCHEMA_VERSION = "1.0"


def _integer(value: Any, field_name: str) -> int:
    try:
        return int(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{field_name} 必须是整数") from exc


def _number(value: Any, field_name: str) -> float:
    try:
        return float(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{field_name} 必须是数字") from exc


@dataclass(slots=True)
class ParticipantRecord:
    player_id: str
    display_name: str
    team_id: int
    champion_id: int
    role: str
    win: bool
    kills: int
    deaths: int
    assists: int
    damage_to_champions: int = 0
    damage_taken: int = 0
    gold_earned: int = 0
    minions_killed: int = 0
    vision_score: int = 0
    cc_seconds: int = 0
    game_score: float = 0.0
    mvp: bool = False
    svp: bool = False
    afk: bool = False
    surrendered: bool = False
    items: list[int] = field(default_factory=list)
    spells: list[int] = field(default_factory=list)
    perks: list[int] = field(default_factory=list)

    def validate(self) -> None:
        if not self.player_id:
            raise ValueError("参赛者缺少 player_id")
        if self.team_id == 0:
            raise ValueError(f"参赛者 {self.player_id} 缺少 team_id")
        for name in (
            "kills",
            "deaths",
            "assists",
            "damage_to_champions",
            "damage_taken",
            "gold_earned",
            "minions_killed",
            "vision_score",
            "cc_seconds",
        ):
            if getattr(self, name) < 0:
                raise ValueError(f"{name} 不能为负数")

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "ParticipantRecord":
        item = cls(
            player_id=str(data.get("player_id") or ""),
            display_name=str(data.get("display_name") or "Unknown"),
            team_id=_integer(data.get("team_id", 0), "team_id"),
            champion_id=_integer(data.get("champion_id", 0), "champion_id"),
            role=str(data.get("role") or "UNKNOWN"),
            win=bool(data.get("win", False)),
            kills=_integer(data.get("kills", 0), "kills"),
            deaths=_integer(data.get("deaths", 0), "deaths"),
            assists=_integer(data.get("assists", 0), "assists"),
            damage_to_champions=_integer(data.get("damage_to_champions", 0), "damage_to_champions"),
            damage_taken=_integer(data.get("damage_taken", 0), "damage_taken"),
            gold_earned=_integer(data.get("gold_earned", 0), "gold_earned"),
            minions_killed=_integer(data.get("minions_killed", 0), "minions_killed"),
            vision_score=_integer(data.get("vision_score", 0), "vision_score"),
            cc_seconds=_integer(data.get("cc_seconds", 0), "cc_seconds"),
            game_score=_number(data.get("game_score", 0), "game_score"),
            mvp=bool(data.get("mvp", False)),
            svp=bool(data.get("svp", False)),
            afk=bool(data.get("afk", False)),
            surrendered=bool(data.get("surrendered", False)),
            items=[_integer(value, "items") for value in data.get("items", [])],
            spells=[_integer(value, "spells") for value in data.get("spells", [])],
            perks=[_integer(value, "perks") for value in data.get("perks", [])],
        )
        item.validate()
        return item


@dataclass(slots=True)
class MatchRecord:
    area_id: int
    match_id: str
    queue_id: int
    game_mode: str
    game_type: str
    map_id: int
    patch: str
    started_at: float
    duration_seconds: int
    participants: list[ParticipantRecord]
    early_surrender: bool = False

    def validate(self) -> None:
        if self.area_id <= 0:
            raise ValueError("area_id 必须大于 0")
        if not self.match_id:
            raise ValueError("对局缺少 match_id")
        if self.duration_seconds <= 0:
            raise ValueError(f"对局 {self.match_id} 的时长无效")
        if len(self.participants) < 2:
            raise ValueError(f"对局 {self.match_id} 参赛者不足")
        player_ids = [participant.player_id for participant in self.participants]
        if len(player_ids) != len(set(player_ids)):
            raise ValueError(f"对局 {self.match_id} 存在重复玩家")
        for participant in self.participants:
            participant.validate()

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "MatchRecord":
        participants = [
            ParticipantRecord.from_dict(item)
            for item in data.get("participants", [])
            if isinstance(item, dict)
        ]
        match = cls(
            area_id=_integer(data.get("area_id", 0), "area_id"),
            match_id=str(data.get("match_id") or ""),
            queue_id=_integer(data.get("queue_id", 0), "queue_id"),
            game_mode=str(data.get("game_mode") or ""),
            game_type=str(data.get("game_type") or ""),
            map_id=_integer(data.get("map_id", 0), "map_id"),
            patch=str(data.get("patch") or ""),
            started_at=_number(data.get("started_at", 0), "started_at"),
            duration_seconds=_integer(data.get("duration_seconds", 0), "duration_seconds"),
            participants=participants,
            early_surrender=bool(data.get("early_surrender", False)),
        )
        match.validate()
        return match
