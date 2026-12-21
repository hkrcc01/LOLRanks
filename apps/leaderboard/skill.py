"""无第三方依赖的经典两队 TrueSkill 更新公式。"""

from __future__ import annotations

import math
from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class Rating:
    mu: float = 25.0
    sigma: float = 25.0 / 3.0


class TrueSkill:
    """
    适用于无平局的两队比赛。

    参数采用 TrueSkill 常见默认值：
    ``mu=25, sigma=25/3, beta=25/6, tau=25/300``。
    """

    def __init__(
        self,
        mu: float = 25.0,
        sigma: float = 25.0 / 3.0,
        beta: float = 25.0 / 6.0,
        tau: float = 25.0 / 300.0,
    ):
        self.mu = mu
        self.sigma = sigma
        self.beta = beta
        self.tau = tau

    def create_rating(self) -> Rating:
        return Rating(self.mu, self.sigma)

    @staticmethod
    def expose(rating: Rating) -> float:
        return rating.mu - 3.0 * rating.sigma

    @staticmethod
    def _pdf(value: float) -> float:
        return math.exp(-(value**2) / 2.0) / math.sqrt(2.0 * math.pi)

    @staticmethod
    def _cdf(value: float) -> float:
        return 0.5 * (1.0 + math.erf(value / math.sqrt(2.0)))

    def rate(
        self,
        rating_groups: list[list[Rating]],
        ranks: list[int],
    ) -> list[list[Rating]]:
        if len(rating_groups) != 2 or len(ranks) != 2:
            raise ValueError("当前 TrueSkill 实现只接受两支队伍")
        if ranks[0] == ranks[1]:
            return rating_groups
        winner_index = 0 if ranks[0] < ranks[1] else 1
        loser_index = 1 - winner_index
        winner = rating_groups[winner_index]
        loser = rating_groups[loser_index]
        if not winner or not loser:
            raise ValueError("队伍不能为空")

        # tau 使长时间序列中的不确定度不至于完全消失。
        winner_dynamic = [Rating(r.mu, math.sqrt(r.sigma**2 + self.tau**2)) for r in winner]
        loser_dynamic = [Rating(r.mu, math.sqrt(r.sigma**2 + self.tau**2)) for r in loser]
        delta_mu = sum(r.mu for r in winner_dynamic) - sum(r.mu for r in loser_dynamic)
        variance = (
            sum(r.sigma**2 for r in winner_dynamic)
            + sum(r.sigma**2 for r in loser_dynamic)
            + 2.0 * self.beta**2
        )
        c = math.sqrt(variance)
        t = delta_mu / c
        v = self._pdf(t) / max(self._cdf(t), 1e-300)
        w = v * (v + t)

        def update(team: list[Rating], direction: float) -> list[Rating]:
            updated: list[Rating] = []
            for rating in team:
                sigma_sq = rating.sigma**2
                mu = rating.mu + direction * (sigma_sq / c) * v
                shrink = max(1.0 - (sigma_sq / variance) * w, 1e-12)
                updated.append(Rating(mu, rating.sigma * math.sqrt(shrink)))
            return updated

        result: list[list[Rating]] = [[], []]
        result[winner_index] = update(winner_dynamic, 1.0)
        result[loser_index] = update(loser_dynamic, -1.0)
        return result
