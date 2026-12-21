"""WeGame 原始响应到共享数据协议的适配层。"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Any
from urllib.parse import unquote

from contracts.models import MatchRecord, ParticipantRecord

if TYPE_CHECKING:
    from .wegame import WegameApiClient


def _int(value: Any, default: int = 0) -> int:
    try:
        return int(value if value is not None else default)
    except (TypeError, ValueError):
        return default


def _number(value: Any, default: float = 0.0) -> float:
    try:
        return float(value if value is not None else default)
    except (TypeError, ValueError):
        return default


def _win(value: Any) -> bool:
    return value is True or value == 1 or str(value).lower() in {"win", "true", "victory"}


def _epoch(value: Any) -> float:
    number = _number(value)
    return number / 1000.0 if number > 10_000_000_000 else number


@dataclass(slots=True)
class PlayerRef:
    area_id: int
    player_id: str
    display_name: str


@dataclass(slots=True)
class MatchSummary:
    match_id: str
    queue_id: int
    started_at: float


def normalize_match(area_id: int, payload: dict[str, Any]) -> MatchRecord:
    detail = payload.get("battle_detail", payload)
    participants: list[ParticipantRecord] = []
    for raw in detail.get("player_details", []):
        items = [_int(raw.get(f"item{index}")) for index in range(7)]
        spells = [
            _int(raw.get("spell1Id", raw.get("spell1_id", raw.get("spell1")))),
            _int(raw.get("spell2Id", raw.get("spell2_id", raw.get("spell2")))),
        ]
        perks = [
            _int(raw.get(f"perk{index}"))
            for index in range(6)
            if raw.get(f"perk{index}") is not None
        ]
        participants.append(ParticipantRecord(
            player_id=str(raw.get("openid") or ""),
            display_name=unquote(str(raw.get("name") or raw.get("summoner_name") or "Unknown")),
            team_id=_int(raw.get("teamId", raw.get("team_id"))),
            champion_id=_int(raw.get("championId", raw.get("champion_id"))),
            role=str(raw.get("position") or raw.get("role") or "UNKNOWN"),
            win=_win(raw.get("win")),
            kills=_int(raw.get("championsKilled", raw.get("kills"))),
            deaths=_int(raw.get("numDeaths", raw.get("deaths"))),
            assists=_int(raw.get("assists")),
            damage_to_champions=_int(raw.get("totalDamageDealtToChampions", raw.get("totalDamageDealt"))),
            damage_taken=_int(raw.get("totalDamageTaken")),
            gold_earned=_int(raw.get("goldEarned")),
            minions_killed=_int(raw.get("minionsKilled")),
            vision_score=_int(raw.get("visionScore")),
            cc_seconds=_int(raw.get("timeCcingOthers")),
            game_score=_number(raw.get("gameScore", raw.get("game_score"))),
            mvp=bool(raw.get("wasMvp", raw.get("was_mvp", False))),
            svp=bool(raw.get("wasSvp", raw.get("was_svp", False))),
            afk=bool(raw.get("wasAfk", raw.get("was_afk", False))),
            surrendered=bool(raw.get("wasSurrender", raw.get("was_surrender", False))),
            items=[item for item in items if item],
            spells=[spell for spell in spells if spell],
            perks=[perk for perk in perks if perk],
        ))
    match = MatchRecord(
        area_id=area_id,
        match_id=str(detail.get("game_id") or ""),
        queue_id=_int(detail.get("game_queue_id")),
        game_mode=str(detail.get("game_mode") or ""),
        game_type=str(detail.get("game_type") or ""),
        map_id=_int(detail.get("map_id")),
        patch=str(detail.get("game_server_version") or ""),
        started_at=_epoch(detail.get("game_start_time")),
        duration_seconds=_int(detail.get("game_time_played")),
        participants=participants,
        early_surrender=bool(detail.get("was_early_surrender", False)),
    )
    match.validate()
    return match


class WeGameSource:
    def __init__(self, client: WegameApiClient):
        self.client = client
        self._seeds: dict[int, str] = {}

    def get_seed_player(self, area_id: int) -> PlayerRef | None:
        payload = self.client.get_summoner_info(area=area_id)
        raw = payload.get("summoner", payload)
        player_id = str(raw.get("openid") or payload.get("openid") or "")
        if not player_id:
            return None
        self._seeds[area_id] = player_id
        return PlayerRef(
            area_id, player_id,
            unquote(str(raw.get("name") or raw.get("summoner_name") or "Unknown")),
        )

    def list_matches(
        self, area_id: int, player_id: str, offset: int, limit: int
    ) -> list[MatchSummary]:
        if self._seeds.get(area_id) == player_id:
            payload = self.client.get_battle_list(
                area=area_id, offset=offset, count=limit, account_type=1
            )
        else:
            payload = self.client.get_battle_list(
                area=area_id, offset=offset, count=limit,
                player_id=player_id, account_type=2,
            )
        return [
            MatchSummary(
                str(raw.get("game_id") or ""),
                _int(raw.get("game_queue_id")),
                _epoch(raw.get("game_start_time")),
            )
            for raw in payload.get("battles", []) if raw.get("game_id")
        ]

    def get_match(self, area_id: int, match_id: str, player_id: str) -> MatchRecord:
        return normalize_match(
            area_id,
            self.client.get_battle_detail(match_id, area=area_id, openid=player_id),
        )

    def close(self) -> None:
        self.client.close()
