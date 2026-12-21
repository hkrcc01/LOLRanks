"""确定性 5v5 测试数据生成器。"""

from __future__ import annotations

import random

from contracts.areas import AREA_BY_ID
from contracts.models import MatchRecord, ParticipantRecord

SPECIAL_NAMES = {
    1: ["青铜小剑", "雾隐", "北辰", "星桥", "未央", "长风", "临渊", "山鬼", "月白", "归鹤", "流火", "破晓"],
    14: ["黑玫骑士", "夜雨", "紫电", "沉舟", "秋水", "寒江", "烛影", "千寻", "青瓷", "折柳", "频繁空大", "稳健补刀"],
    30: ["男爵管家", "黄金海岸", "蓝色风暴", "银翼", "孤城", "远山", "潮汐", "浮光", "深林", "弈星", "白鹿", "飞鱼"],
}


def generate_matches(
    area_ids: list[int],
    matches_per_area: int = 18,
    queue_id: int = 9999,
) -> list[MatchRecord]:
    if matches_per_area < 1:
        raise ValueError("每区对局数必须大于 0")
    matches: list[MatchRecord] = []
    roles = ["TOP", "JUNGLE", "MIDDLE", "BOTTOM", "UTILITY"]
    for area_id in area_ids:
        if area_id not in AREA_BY_ID:
            raise ValueError(f"未知大区: {area_id}")
        names = SPECIAL_NAMES.get(area_id) or [
            f"{AREA_BY_ID[area_id].name}测试{i:02d}" for i in range(1, 13)
        ]
        players = [
            (f"mock:{area_id}:{index + 1:02d}", name)
            for index, name in enumerate(names)
        ]
        skill = {player_id: len(players) - index for index, (player_id, _) in enumerate(players)}
        rng = random.Random(20261202 + area_id)

        for match_no in range(matches_per_area):
            selected = players[:]
            rng.shuffle(selected)
            selected = selected[:10]
            teams = {100: selected[:5], 200: selected[5:]}
            power = {
                team_id: sum(skill[player_id] for player_id, _ in team)
                for team_id, team in teams.items()
            }
            winner = max(power, key=power.get)
            if match_no % 7 == 6:
                winner = 200 if winner == 100 else 100
            duration = 900 + rng.randint(0, 600)
            participants: list[ParticipantRecord] = []
            for team_id, team in teams.items():
                for role_index, (player_id, display_name) in enumerate(team):
                    rating = skill[player_id]
                    won = team_id == winner
                    kills = max(0, rng.randint(1, 5) + rating // 3 + (2 if won else 0))
                    deaths = max(1, rng.randint(1, 5) + (0 if won else 2) - rating // 6)
                    assists = rng.randint(3, 10) + (3 if won else 0)
                    participants.append(ParticipantRecord(
                        player_id=player_id,
                        display_name=display_name,
                        team_id=team_id,
                        champion_id=1 + ((match_no * 10 + role_index + team_id) % 170),
                        role=roles[role_index],
                        win=won,
                        kills=kills,
                        deaths=deaths,
                        assists=assists,
                        damage_to_champions=7000 + rating * 900 + kills * 700 + rng.randint(0, 3500),
                        damage_taken=8000 + deaths * 900 + rng.randint(0, 5000),
                        gold_earned=7000 + kills * 350 + assists * 120 + rng.randint(0, 2500),
                        minions_killed=(35 if role_index == 1 else 90) + rng.randint(0, 100),
                        vision_score=8 + (16 if role_index == 4 else 0) + rng.randint(0, 18),
                        cc_seconds=rng.randint(2, 28),
                        game_score=5.0 + rating / 3 + (1.5 if won else 0),
                        mvp=won and role_index == match_no % 5,
                        svp=(not won) and role_index == (match_no + 2) % 5,
                        items=[1001 + ((match_no + role_index + i) % 50) for i in range(6)],
                        spells=[4, 7 + role_index],
                        perks=[8000 + role_index, 8100 + match_no % 10],
                    ))
            matches.append(MatchRecord(
                area_id=area_id,
                match_id=f"mock-{area_id}-{match_no + 1:04d}",
                queue_id=queue_id,
                game_mode="UNKNOWN_TEST_MODE",
                game_type="MATCHED_GAME",
                map_id=11,
                patch="26.23.mock",
                started_at=1_765_000_000 + area_id * 10_000 + match_no * 7_200,
                duration_seconds=duration,
                participants=participants,
            ))
    return matches
