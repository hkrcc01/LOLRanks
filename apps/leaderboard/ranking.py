"""TrueSkill 主排行榜与独立表现指标计算。"""

from __future__ import annotations

import sqlite3
from collections import defaultdict
from dataclasses import dataclass, field
from statistics import fmean, pstdev

from .database import now_iso
from .skill import Rating, TrueSkill


@dataclass(slots=True)
class PlayerStats:
    display_name: str = "Unknown"
    games: int = 0
    wins: int = 0
    kills: int = 0
    deaths: int = 0
    assists: int = 0
    mvps: int = 0
    svps: int = 0
    kp_sum: float = 0.0
    dpm_sum: float = 0.0
    damage_share_sum: float = 0.0
    damage_taken_pm_sum: float = 0.0
    gpm_sum: float = 0.0
    cspm_sum: float = 0.0
    vision_pm_sum: float = 0.0
    cc_pm_sum: float = 0.0
    damage_gold_efficiency_sum: float = 0.0
    gold_share_sum: float = 0.0
    cs_share_sum: float = 0.0
    damage_taken_share_sum: float = 0.0
    vision_share_sum: float = 0.0
    match_kdas: list[float] = field(default_factory=list)
    match_dpms: list[float] = field(default_factory=list)
    top_damage_games: int = 0
    top_kp_games: int = 0
    top_vision_games: int = 0
    champions: set[int] = field(default_factory=set)
    last_match_at: float = 0.0


def _match_rows(db: sqlite3.Connection, area_id: int, match_id: str) -> list[sqlite3.Row]:
    return db.execute(
        """
        SELECT player_id, team_id, win
        FROM participants
        WHERE area_id=? AND match_id=?
        ORDER BY team_id, player_id
        """,
        (area_id, match_id),
    ).fetchall()


def _coefficient_of_variation(values: list[float]) -> float:
    if len(values) < 2:
        return 0.0
    mean = fmean(values)
    return pstdev(values) / mean if mean else 0.0


def rebuild_ratings(db: sqlite3.Connection, min_games: int = 1) -> int:
    """
    按对局时间顺序重放 TrueSkill，再计算与评分解耦的表现指标。

    主排序分是保守评分 ``mu - 3 * sigma``；KDA、DPM、视野等不会
    反向影响 TrueSkill，避免位置偏置。
    """
    if min_games < 1:
        raise ValueError("min_games 必须大于 0")

    env = TrueSkill()
    ratings: dict[tuple[int, str], Rating] = {}
    db.execute("DELETE FROM rating_history")

    matches = db.execute(
        "SELECT area_id, match_id FROM matches ORDER BY started_at, area_id, match_id"
    ).fetchall()
    for match in matches:
        area_id = int(match["area_id"])
        match_id = str(match["match_id"])
        rows = _match_rows(db, area_id, match_id)
        teams: dict[int, list[str]] = defaultdict(list)
        team_wins: dict[int, bool] = {}
        for row in rows:
            team_id = int(row["team_id"])
            player_id = str(row["player_id"])
            teams[team_id].append(player_id)
            team_wins[team_id] = bool(row["win"])
        if len(teams) != 2 or any(not members for members in teams.values()):
            continue

        team_ids = sorted(teams)
        groups = [
            [ratings.get((area_id, player_id), env.create_rating()) for player_id in teams[team_id]]
            for team_id in team_ids
        ]
        ranks = [0 if team_wins.get(team_id, False) else 1 for team_id in team_ids]
        if len(set(ranks)) == 1:
            ranks = [0 for _ in ranks]
        updated_groups = env.rate(groups, ranks=ranks)

        for team_id, updated in zip(team_ids, updated_groups):
            for player_id, rating in zip(teams[team_id], updated):
                ratings[(area_id, player_id)] = rating
                db.execute(
                    """
                    INSERT INTO rating_history(area_id, match_id, player_id, mu, sigma, skill_score)
                    VALUES (?, ?, ?, ?, ?, ?)
                    """,
                    (area_id, match_id, player_id, rating.mu, rating.sigma, env.expose(rating)),
                )

    participant_rows = db.execute(
        """
        SELECT p.*, m.duration_seconds, m.started_at
        FROM participants p
        JOIN matches m ON m.area_id=p.area_id AND m.match_id=p.match_id
        ORDER BY m.started_at, p.area_id, p.match_id, p.team_id, p.player_id
        """
    ).fetchall()

    team_kills: dict[tuple[int, str, int], int] = defaultdict(int)
    team_damage: dict[tuple[int, str, int], int] = defaultdict(int)
    team_gold: dict[tuple[int, str, int], int] = defaultdict(int)
    team_cs: dict[tuple[int, str, int], int] = defaultdict(int)
    team_damage_taken: dict[tuple[int, str, int], int] = defaultdict(int)
    team_vision: dict[tuple[int, str, int], int] = defaultdict(int)
    team_max_damage: dict[tuple[int, str, int], int] = defaultdict(int)
    team_max_vision: dict[tuple[int, str, int], int] = defaultdict(int)
    for row in participant_rows:
        key = (int(row["area_id"]), str(row["match_id"]), int(row["team_id"]))
        team_kills[key] += int(row["kills"])
        team_damage[key] += int(row["damage_to_champions"])
        team_gold[key] += int(row["gold_earned"])
        team_cs[key] += int(row["minions_killed"])
        team_damage_taken[key] += int(row["damage_taken"])
        team_vision[key] += int(row["vision_score"])
        team_max_damage[key] = max(team_max_damage[key], int(row["damage_to_champions"]))
        team_max_vision[key] = max(team_max_vision[key], int(row["vision_score"]))

    team_max_kp: dict[tuple[int, str, int], float] = defaultdict(float)
    for row in participant_rows:
        key = (int(row["area_id"]), str(row["match_id"]), int(row["team_id"]))
        participation = (int(row["kills"]) + int(row["assists"])) / max(team_kills[key], 1)
        team_max_kp[key] = max(team_max_kp[key], participation)

    stats: dict[tuple[int, str], PlayerStats] = {}
    for row in participant_rows:
        area_id = int(row["area_id"])
        player_id = str(row["player_id"])
        key = (area_id, player_id)
        item = stats.setdefault(key, PlayerStats())
        item.display_name = str(row["display_name"])
        item.games += 1
        item.wins += int(row["win"])
        item.kills += int(row["kills"])
        item.deaths += int(row["deaths"])
        item.assists += int(row["assists"])
        item.mvps += int(row["mvp"])
        item.svps += int(row["svp"])
        item.champions.add(int(row["champion_id"]))
        item.last_match_at = max(item.last_match_at, float(row["started_at"]))

        minutes = max(float(row["duration_seconds"]) / 60.0, 1 / 60)
        team_key = (area_id, str(row["match_id"]), int(row["team_id"]))
        kills = int(row["kills"])
        assists = int(row["assists"])
        damage = int(row["damage_to_champions"])
        deaths = int(row["deaths"])
        gold = int(row["gold_earned"])
        cs = int(row["minions_killed"])
        damage_taken = int(row["damage_taken"])
        vision = int(row["vision_score"])
        participation = (kills + assists) / max(team_kills[team_key], 1)
        dpm = damage / minutes
        item.kp_sum += participation
        item.dpm_sum += dpm
        item.damage_share_sum += damage / max(team_damage[team_key], 1)
        item.damage_taken_pm_sum += damage_taken / minutes
        item.gpm_sum += gold / minutes
        item.cspm_sum += cs / minutes
        item.vision_pm_sum += vision / minutes
        item.cc_pm_sum += int(row["cc_seconds"]) / minutes
        item.damage_gold_efficiency_sum += damage / max(gold, 1)
        item.gold_share_sum += gold / max(team_gold[team_key], 1)
        item.cs_share_sum += cs / max(team_cs[team_key], 1)
        item.damage_taken_share_sum += damage_taken / max(team_damage_taken[team_key], 1)
        item.vision_share_sum += vision / max(team_vision[team_key], 1)
        item.match_kdas.append((kills + assists) / max(deaths, 1))
        item.match_dpms.append(dpm)
        item.top_damage_games += int(damage > 0 and damage == team_max_damage[team_key])
        item.top_kp_games += int(participation > 0 and participation == team_max_kp[team_key])
        item.top_vision_games += int(vision > 0 and vision == team_max_vision[team_key])

    db.execute("DELETE FROM ratings")
    qualified: dict[int, list[tuple[str, PlayerStats, Rating]]] = defaultdict(list)
    for (area_id, player_id), item in stats.items():
        if item.games < min_games:
            continue
        qualified[area_id].append(
            (player_id, item, ratings.get((area_id, player_id), env.create_rating()))
        )

    timestamp = now_iso()
    total = 0
    for area_id, players in qualified.items():
        players.sort(
            key=lambda entry: (env.expose(entry[2]), entry[1].games, entry[1].wins),
            reverse=True,
        )
        for rank_no, (player_id, item, rating) in enumerate(players, 1):
            games = item.games
            db.execute(
                """
                INSERT INTO ratings(
                    area_id, rank_no, player_id, display_name, mu, sigma, skill_score,
                    games, wins, losses, win_rate, kills, deaths, assists, kda,
                    avg_kills, avg_deaths, avg_assists, kill_participation,
                    dpm, damage_share, damage_taken_pm, gpm, cspm, vision_pm,
                    cc_pm, damage_gold_efficiency, gold_share, cs_share,
                    damage_taken_share, vision_share, kda_cv, dpm_cv,
                    mvp_rate, svp_rate, top_damage_games, top_kp_games,
                    top_vision_games, champion_pool, mvps, svps,
                    last_match_at, updated_at
                ) VALUES (
                    ?, ?, ?, ?, ?, ?, ?, ?, ?, ?,
                    ?, ?, ?, ?, ?, ?, ?, ?, ?, ?,
                    ?, ?, ?, ?, ?, ?, ?, ?, ?, ?,
                    ?, ?, ?, ?, ?, ?, ?, ?, ?, ?,
                    ?, ?, ?
                )
                """,
                (
                    area_id,
                    rank_no,
                    player_id,
                    item.display_name,
                    rating.mu,
                    rating.sigma,
                    env.expose(rating),
                    games,
                    item.wins,
                    games - item.wins,
                    item.wins / games,
                    item.kills,
                    item.deaths,
                    item.assists,
                    (item.kills + item.assists) / max(item.deaths, 1),
                    item.kills / games,
                    item.deaths / games,
                    item.assists / games,
                    item.kp_sum / games,
                    item.dpm_sum / games,
                    item.damage_share_sum / games,
                    item.damage_taken_pm_sum / games,
                    item.gpm_sum / games,
                    item.cspm_sum / games,
                    item.vision_pm_sum / games,
                    item.cc_pm_sum / games,
                    item.damage_gold_efficiency_sum / games,
                    item.gold_share_sum / games,
                    item.cs_share_sum / games,
                    item.damage_taken_share_sum / games,
                    item.vision_share_sum / games,
                    _coefficient_of_variation(item.match_kdas),
                    _coefficient_of_variation(item.match_dpms),
                    item.mvps / games,
                    item.svps / games,
                    item.top_damage_games,
                    item.top_kp_games,
                    item.top_vision_games,
                    len(item.champions),
                    item.mvps,
                    item.svps,
                    item.last_match_at,
                    timestamp,
                ),
            )
            total += 1
    db.commit()
    return total
