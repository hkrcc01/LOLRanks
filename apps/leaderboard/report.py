"""离线排行榜报告生成器。

不启动 HTTP 服务，每次生成一个自包含 HTML 报告、排行榜 CSV、
逐场明细 CSV 和可校验的 manifest。
"""

from __future__ import annotations

import csv
import hashlib
import html
import json
import math
import os
import sqlite3
from collections import Counter, defaultdict
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, Iterable

from contracts.areas import AREA_BY_ID


@dataclass(frozen=True, slots=True)
class ReportBundle:
    directory: Path
    html: Path
    leaderboard_csv: Path
    matches_csv: Path
    manifest: Path


def _safe_name(value: str) -> str:
    result = "".join(char if char.isalnum() or char in "-_" else "_" for char in value)
    return result.strip("_") or "report"


def _atomic_text(path: Path, text: str, encoding: str = "utf-8") -> None:
    temporary = path.with_suffix(path.suffix + ".tmp")
    with temporary.open("w", encoding=encoding, newline="\n") as stream:
        stream.write(text)
        stream.flush()
        os.fsync(stream.fileno())
    os.replace(temporary, path)


def _atomic_csv(path: Path, header: list[str], rows: Iterable[Iterable[object]]) -> None:
    temporary = path.with_suffix(path.suffix + ".tmp")
    with temporary.open("w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow(header)
        writer.writerows(rows)
        stream.flush()
        os.fsync(stream.fileno())
    os.replace(temporary, path)


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _date(epoch: float | int | None, include_time: bool = False) -> str:
    if not epoch:
        return "—"
    value = datetime.fromtimestamp(float(epoch), timezone.utc).astimezone()
    return value.strftime("%Y-%m-%d %H:%M" if include_time else "%Y-%m-%d")


def _percent(value: float) -> str:
    return f"{value * 100:.1f}%"


def _number(value: float, digits: int = 1) -> str:
    return f"{value:.{digits}f}"


def _percentile(values: list[float], value: float) -> int:
    if not values:
        return 0
    below = sum(candidate < value for candidate in values)
    equal = sum(math.isclose(candidate, value) for candidate in values)
    return round((below + equal / 2) / len(values) * 100)


def _chart_label(value: object, limit: int = 11) -> str:
    text = str(value)
    return text if len(text) <= limit else f"{text[:limit - 1]}…"


def _linear_points(values: list[float], left: float, right: float) -> list[float]:
    if not values:
        return []
    low, high = min(values), max(values)
    if math.isclose(low, high):
        return [(left + right) / 2 for _ in values]
    return [left + (value - low) / (high - low) * (right - left) for value in values]


def _histogram_svg(values: list[float]) -> str:
    if not values:
        return '<div class="chart-empty">暂无可视化数据</div>'
    bins = min(8, max(4, round(math.sqrt(len(values)))))
    low, high = min(values), max(values)
    width = (high - low) / bins if high > low else 1.0
    counts = [0] * bins
    for value in values:
        index = min(int((value - low) / width), bins - 1) if width else 0
        counts[index] += 1
    max_count = max(counts) or 1
    bars = []
    labels = []
    for index, count in enumerate(counts):
        x = 46 + index * (620 / bins)
        bar_width = 620 / bins - 8
        height = count / max_count * 150
        y = 184 - height
        bars.append(
            f'<rect x="{x:.1f}" y="{y:.1f}" width="{bar_width:.1f}" height="{height:.1f}" rx="4" />'
        )
        labels.append(
            f'<text x="{x + bar_width / 2:.1f}" y="207" text-anchor="middle">{low + index * width:.1f}</text>'
        )
    return (
        '<svg class="chart" viewBox="0 0 700 230" role="img" aria-label="TrueSkill 分布">'
        '<line class="axis" x1="42" y1="184" x2="676" y2="184" />'
        f'<g class="bars">{"".join(bars)}</g><g class="chart-labels">{"".join(labels)}</g>'
        '</svg>'
    )


def _scatter_svg(rows: list[dict[str, object]]) -> str:
    if not rows:
        return '<div class="chart-empty">暂无可视化数据</div>'
    dpm = [float(row["dpm"]) for row in rows]
    win_rates = [float(row["win_rate"]) for row in rows]
    xs = _linear_points(dpm, 58, 668)
    ys = _linear_points(win_rates, 182, 26)
    points = []
    for row, x, y in zip(rows, xs, ys):
        name = html.escape(str(row["display_name"]))
        points.append(
            f'<circle cx="{x:.1f}" cy="{y:.1f}" r="5"><title>{name} · DPM {float(row["dpm"]):.0f} · 胜率 {_percent(float(row["win_rate"]))}</title></circle>'
        )
    return (
        '<svg class="chart" viewBox="0 0 700 230" role="img" aria-label="输出与胜率关系">'
        '<line class="axis" x1="48" y1="190" x2="680" y2="190" />'
        '<line class="axis" x1="48" y1="20" x2="48" y2="190" />'
        '<text class="axis-title" x="364" y="220" text-anchor="middle">DPM →</text>'
        '<text class="axis-title" transform="translate(15 112) rotate(-90)" text-anchor="middle">胜率 →</text>'
        f'<g class="points">{"".join(points)}</g></svg>'
    )


def _volume_svg(day_counts: list[tuple[str, int]]) -> str:
    if not day_counts:
        return '<div class="chart-empty">暂无可视化数据</div>'
    visible = day_counts[-14:]
    maximum = max(value for _, value in visible) or 1
    slot = 620 / len(visible)
    bars, labels = [], []
    for index, (day, count) in enumerate(visible):
        x = 50 + index * slot
        bar_width = max(slot - 7, 4)
        height = count / maximum * 148
        bars.append(
            f'<rect x="{x:.1f}" y="{184 - height:.1f}" width="{bar_width:.1f}" height="{height:.1f}" rx="4"><title>{day}: {count} 场</title></rect>'
        )
        if index == 0 or index == len(visible) - 1 or len(visible) <= 7 or index % 2 == 0:
            labels.append(
                f'<text x="{x + bar_width / 2:.1f}" y="207" text-anchor="middle">{html.escape(day[5:])}</text>'
            )
    return (
        '<svg class="chart" viewBox="0 0 700 230" role="img" aria-label="对局量趋势">'
        '<line class="axis" x1="42" y1="184" x2="680" y2="184" />'
        f'<g class="bars">{"".join(bars)}</g><g class="chart-labels">{"".join(labels)}</g></svg>'
    )


def _radar_svg(scores: list[int]) -> str:
    center_x, center_y, radius = 92.0, 84.0, 62.0
    angles = [-math.pi / 2 + index * 2 * math.pi / 5 for index in range(5)]

    def polygon(scale_values: list[float]) -> str:
        return " ".join(
            f"{center_x + math.cos(angle) * radius * scale:.1f},{center_y + math.sin(angle) * radius * scale:.1f}"
            for angle, scale in zip(angles, scale_values)
        )

    rings = "".join(
        f'<polygon points="{polygon([level] * 5)}" />' for level in (0.25, 0.5, 0.75, 1.0)
    )
    axes = "".join(
        f'<line x1="{center_x}" y1="{center_y}" x2="{center_x + math.cos(angle) * radius:.1f}" y2="{center_y + math.sin(angle) * radius:.1f}" />'
        for angle in angles
    )
    labels = ((92, 10, "输出"), (165, 66, "发育"), (142, 160, "参团"), (42, 160, "视野"), (16, 66, "生存"))
    label_svg = "".join(
        f'<text x="{x}" y="{y}" text-anchor="middle">{label}</text>' for x, y, label in labels
    )
    data_points = polygon([max(0.05, score / 100) for score in scores])
    return (
        '<svg class="radar" viewBox="0 0 184 172" role="img" aria-label="玩家表现百分位">'
        f'<g class="radar-grid">{rings}{axes}</g><polygon class="radar-data" points="{data_points}" />'
        f'<g class="radar-labels">{label_svg}</g></svg>'
    )


def _streak(results: list[int]) -> int:
    """返回当前连胜（正数）或连败（负数）的场数。"""
    if not results:
        return 0
    outcome = results[0]
    length = 0
    for result in results:
        if result != outcome:
            break
        length += 1
    return length if outcome else -length


def _streak_text(value: float) -> str:
    streak = int(value)
    if streak > 0:
        return f"{streak} 连胜"
    if streak < 0:
        return f"{abs(streak)} 连败"
    return "—"


MetricSpec = tuple[str, str, Callable[[float], str], bool]
SpecialtyGroup = tuple[str, str, str, list[MetricSpec]]


def _specialty_groups() -> list[SpecialtyGroup]:
    return [
        (
            "战斗表现",
            "击杀参与、生存和对局荣誉",
            "#c95757",
            [
                ("KDA", "kda", lambda value: _number(value, 2), True),
                ("场均击杀", "avg_kills", lambda value: _number(value, 2), True),
                ("场均助攻", "avg_assists", lambda value: _number(value, 2), True),
                ("生存能力", "avg_deaths", lambda value: f"{_number(value, 2)} 死亡", False),
                ("MVP 率", "mvp_rate", _percent, True),
            ],
        ),
        (
            "输出能力",
            "伤害规模、团队贡献与经济转化",
            "#2f6fed",
            [
                ("分均输出", "dpm", lambda value: _number(value, 0), True),
                ("团队伤害占比", "damage_share", _percent, True),
                ("伤害经济转化", "damage_gold_efficiency", lambda value: _number(value, 2), True),
                ("稳定输出指数", "output_stability", lambda value: _number(value, 0), True),
                ("队内输出第一率", "top_damage_rate", _percent, True),
            ],
        ),
        (
            "发育能力",
            "经济、补刀与英雄使用广度",
            "#d79b28",
            [
                ("分均经济", "gpm", lambda value: _number(value, 0), True),
                ("分均补刀", "cspm", lambda value: _number(value, 2), True),
                ("团队经济占比", "gold_share", _percent, True),
                ("团队补刀占比", "cs_share", _percent, True),
                ("英雄池", "champion_pool", lambda value: f"{int(value)} 个", True),
            ],
        ),
        (
            "团队贡献",
            "参团、视野、控制和承伤",
            "#10a5a5",
            [
                ("参团率", "kill_participation", _percent, True),
                ("分均视野", "vision_pm", lambda value: _number(value, 2), True),
                ("团队视野占比", "vision_share", _percent, True),
                ("分均控制", "cc_pm", lambda value: _number(value, 2), True),
                ("团队承伤占比", "damage_taken_share", _percent, True),
            ],
        ),
        (
            "状态与稳定性",
            "近期状态、样本规模和表现波动",
            "#7a5af8",
            [
                ("近 10 场胜率", "recent_win_rate", _percent, True),
                ("当前连胜", "current_win_streak", _streak_text, True),
                ("近 10 场评分变化", "rating_trend", lambda value: f"{value:+.2f}", True),
                ("参赛场次", "games", lambda value: f"{int(value)} 场", True),
                ("稳定 KDA 指数", "kda_stability", lambda value: _number(value, 2), True),
            ],
        ),
    ]


def _ordered_metric_rows(
    rows: list[dict[str, object]], key: str, descending: bool, limit: int
) -> list[dict[str, object]]:
    if descending:
        return sorted(
            rows,
            key=lambda row: (float(row[key]), int(row["games"])),
            reverse=True,
        )[:limit]
    return sorted(
        rows,
        key=lambda row: (float(row[key]), -int(row["games"])),
    )[:limit]


def _ranking_bar_svg(
    rows: list[dict[str, object]], metric: MetricSpec, color: str
) -> str:
    title, key, formatter, descending = metric
    ordered = _ordered_metric_rows(rows, key, descending, 8)
    if not ordered:
        return '<div class="chart-empty">暂无可视化数据</div>'
    values = [float(row[key]) for row in ordered]
    low, high = min(values), max(values)
    chart_rows = []
    for index, (row, value) in enumerate(zip(ordered, values), 1):
        score = 1.0 if math.isclose(low, high) else (
            (value - low) / (high - low) if descending else (high - value) / (high - low)
        )
        width = 108 + score * 382
        y = 29 + (index - 1) * 32
        full_name = html.escape(str(row["display_name"]))
        name = html.escape(_chart_label(row["display_name"]))
        chart_rows.append(
            f'<text class="specialty-label" x="126" y="{y + 14}" text-anchor="end">{index}. {name}</text>'
            f'<rect class="specialty-track" x="140" y="{y}" width="490" height="20" rx="5" />'
            f'<rect class="specialty-bar" x="140" y="{y}" width="{width:.1f}" height="20" rx="5" fill="{color}">'
            f'<title>{full_name} · {title} {html.escape(formatter(value))}</title></rect>'
            f'<text class="specialty-value" x="642" y="{y + 14}">{html.escape(formatter(value))}</text>'
        )
    height = 42 + len(ordered) * 32
    return (
        f'<svg class="specialty-chart" data-chart="specialty-ranking" viewBox="0 0 700 {height}" '
        f'role="img" aria-label="{html.escape(title)}前八名横向条形图">'
        f'{"".join(chart_rows)}</svg>'
    )


def _specialty_heatmap_svg(rows: list[dict[str, object]]) -> str:
    groups = _specialty_groups()
    visible = rows[:10]
    if not visible:
        return '<div class="chart-empty">暂无可视化数据</div>'
    group_scores: dict[tuple[str, str], int] = {}
    for group_title, _, _, metrics in groups:
        for row in visible:
            percentiles = []
            for _, key, _, descending in metrics:
                values = [float(candidate[key]) for candidate in rows]
                score = _percentile(values, float(row[key]))
                percentiles.append(score if descending else max(0, 100 - score))
            group_scores[(str(row["player_id"]), group_title)] = round(
                sum(percentiles) / len(percentiles)
            )

    start_x, cell_width, cell_gap = 196, 91, 5
    elements = []
    for group_index, (group_title, _, _, _) in enumerate(groups):
        x = start_x + group_index * (cell_width + cell_gap)
        elements.append(
            f'<text class="heat-head" x="{x + cell_width / 2:.1f}" y="24" '
            f'text-anchor="middle">{html.escape(group_title[:2])}</text>'
        )
    for row_index, row in enumerate(visible, 1):
        y = 38 + (row_index - 1) * 32
        full_name = html.escape(str(row["display_name"]))
        name = html.escape(_chart_label(row["display_name"]))
        elements.append(
            f'<text class="heat-player" x="182" y="{y + 18}" text-anchor="end">'
            f'{row_index}. {name}</text>'
        )
        for group_index, (group_title, _, color, _) in enumerate(groups):
            score = group_scores[(str(row["player_id"]), group_title)]
            x = start_x + group_index * (cell_width + cell_gap)
            opacity = 0.12 + score / 100 * 0.78
            text_class = "heat-score heat-light" if score >= 62 else "heat-score"
            elements.append(
                f'<rect x="{x}" y="{y}" width="{cell_width}" height="25" rx="5" '
                f'fill="{color}" opacity="{opacity:.2f}"><title>{full_name} · {group_title}百分位 {score}</title></rect>'
                f'<text class="{text_class}" x="{x + cell_width / 2:.1f}" y="{y + 18}" '
                f'text-anchor="middle">{score}</text>'
            )
    height = 48 + len(visible) * 32
    return (
        f'<svg class="specialty-heatmap" data-chart="specialty-heatmap" viewBox="0 0 700 {height}" '
        'role="img" aria-label="综合榜前十名五维专项百分位热力图">'
        f'{"".join(elements)}</svg>'
    )


def _category_cards(rows: list[dict[str, object]]) -> str:
    groups = _specialty_groups()
    group_html = []
    for group_index, (group_title, description, color, metrics) in enumerate(groups, 1):
        cards = []
        for title, key, formatter, descending in metrics:
            ordered = _ordered_metric_rows(rows, key, descending, 10)
            values = [float(row[key]) for row in ordered]
            low, high = (min(values), max(values)) if values else (0.0, 0.0)
            items = "".join(
                '<li style="--bar:{bar:.1f}%;--accent:{color}"><span class="cat-fill"></span>'
                '<span class="cat-rank">{rank}</span><span class="cat-name">{name}</span>'
                '<span class="cat-value">{value}</span></li>'.format(
                    rank=rank,
                    name=html.escape(str(row["display_name"])),
                    value=formatter(float(row[key])),
                    color=color,
                    bar=(
                        100.0 if math.isclose(low, high) else 24.0 + 76.0 * (
                            (float(row[key]) - low) / (high - low) if descending
                            else (high - float(row[key])) / (high - low)
                        )
                    ),
                )
                for rank, row in enumerate(ordered, 1)
            )
            cards.append(
                f'<article class="category"><h4>{title}</h4><ol>{items or "<li>暂无数据</li>"}</ol></article>'
            )
        group_html.append(
            '<article class="specialty-group">'
            f'<div class="specialty-title"><span style="background:{color}">{group_index:02d}</span>'
            f'<div><h3>{group_title}</h3><p>{description}</p></div></div>'
            f'<div class="specialty-visual"><div><h4>{metrics[0][0]} TOP 8</h4>'
            f'<p>条长按当前榜内数值区间缩放，用于观察差距。</p></div>'
            f'{_ranking_bar_svg(rows, metrics[0], color)}</div>'
            f'<div class="categories">{"".join(cards)}</div></article>'
        )
    return "".join(group_html)


def _report_html(
    *,
    area_name: str,
    area_network: str,
    generated: datetime,
    rows: list[dict[str, object]],
    all_player_count: int,
    min_games: int,
    top_n: int,
    summary: dict[str, object],
    recent: dict[str, list[int]],
    trends: dict[str, float],
    day_counts: list[tuple[str, int]],
) -> str:
    metric_values = {
        key: [float(row[key]) for row in rows]
        for key in ("dpm", "gpm", "kill_participation", "vision_pm", "avg_deaths")
    }

    table_rows = []
    for index, row in enumerate(rows[:top_n], 1):
        player_id = str(row["player_id"])
        recent_results = recent.get(player_id, [])[:10]
        recent_rate = sum(recent_results) / len(recent_results) if recent_results else 0
        delta = trends.get(player_id, 0.0)
        trend_class = "up" if delta > 0.01 else "down" if delta < -0.01 else "flat"
        trend_text = f"{delta:+.2f}" if abs(delta) > 0.01 else "持平"
        table_rows.append(
            "<tr>"
            f'<td><span class="rank rank-{index if index <= 3 else "n"}">{index}</span></td>'
            f'<td class="player"><strong>{html.escape(str(row["display_name"]))}</strong><small>{html.escape(player_id)}</small></td>'
            f'<td class="primary">{float(row["skill_score"]):.2f}<small>μ {float(row["mu"]):.2f} · σ {float(row["sigma"]):.2f}</small></td>'
            f'<td>{int(row["games"])}</td><td>{int(row["wins"])}-{int(row["losses"])}</td>'
            f'<td>{_percent(float(row["win_rate"]))}</td><td>{float(row["kda"]):.2f}</td>'
            f'<td>{_percent(float(row["kill_participation"]))}</td><td>{float(row["dpm"]):.0f}</td>'
            f'<td>{_percent(recent_rate)}<small>{len(recent_results)} 场</small></td>'
            f'<td><span class="trend {trend_class}">{trend_text}</span></td>'
            "</tr>"
        )

    profile_cards = []
    for index, row in enumerate(rows[: min(5, len(rows))], 1):
        player_id = str(row["player_id"])
        recent_results = recent.get(player_id, [])[:10]
        recent_rate = sum(recent_results) / len(recent_results) if recent_results else 0
        radar_scores = [
            _percentile(metric_values["dpm"], float(row["dpm"])),
            _percentile(metric_values["gpm"], float(row["gpm"])),
            _percentile(metric_values["kill_participation"], float(row["kill_participation"])),
            _percentile(metric_values["vision_pm"], float(row["vision_pm"])),
            100 - _percentile(metric_values["avg_deaths"], float(row["avg_deaths"])),
        ]
        profile_cards.append(
            '<article class="profile">'
            f'<div class="profile-head"><span class="profile-rank">#{index}</span><div><h3>{html.escape(str(row["display_name"]))}</h3>'
            f'<p>{int(row["games"])} 场 · {_percent(float(row["win_rate"]))} 胜率 · 近10场 {_percent(recent_rate)}</p></div></div>'
            f'{_radar_svg(radar_scores)}'
            '<div class="profile-metrics">'
            f'<span><b>{float(row["skill_score"]):.2f}</b>保守分</span>'
            f'<span><b>{float(row["kda"]):.2f}</b>KDA</span>'
            f'<span><b>{float(row["dpm"]):.0f}</b>DPM</span>'
            f'<span><b>{int(row["mvps"])}/{int(row["svps"])}</b>MVP/SVP</span>'
            "</div></article>"
        )

    warnings = []
    if int(summary["abnormal_matches"]):
        warnings.append(f'{int(summary["abnormal_matches"])} 场队伍或参赛人数异常')
    if int(summary["afk_records"]):
        warnings.append(f'{int(summary["afk_records"])} 条挂机标记')
    if int(summary["early_surrenders"]):
        warnings.append(f'{int(summary["early_surrenders"])} 场提前投降')
    warning_html = "、".join(warnings) if warnings else "未发现明显的结构异常"
    queue_text = "、".join(str(value) for value in summary["queue_ids"]) or "—"
    insufficient = max(all_player_count - len(rows), 0)

    return f'''<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>{html.escape(area_name)}·未知模式排行榜报告</title>
<style>
:root{{--ink:#142033;--muted:#66758a;--line:#dce3eb;--paper:#fff;--soft:#f4f7fa;--navy:#102a43;--blue:#2f6fed;--cyan:#10a5a5;--gold:#d79b28;--red:#c74747;--green:#17845b}}
*{{box-sizing:border-box}}html{{scroll-behavior:smooth}}body{{margin:0;background:#e9eef4;color:var(--ink);font:14px/1.55 system-ui,-apple-system,"Segoe UI","Microsoft YaHei",sans-serif}}
.page{{width:min(1320px,calc(100% - 32px));margin:24px auto 64px;background:var(--paper);box-shadow:0 20px 60px #1b314729}}
.cover{{min-height:440px;padding:68px 72px 52px;color:white;background:linear-gradient(130deg,#0b2037 0%,#153d5b 55%,#0d7476 130%);position:relative;overflow:hidden}}
.cover:after{{content:"";position:absolute;width:430px;height:430px;border:80px solid #ffffff0b;border-radius:50%;right:-120px;top:-180px}}.eyebrow{{font-weight:700;letter-spacing:.14em;color:#8de0d6}}h1{{font-size:44px;line-height:1.12;margin:18px 0 14px;max-width:760px}}.lead{{font-size:17px;color:#c5d5e4;max-width:780px}}.cover-meta{{display:flex;gap:36px;position:absolute;bottom:52px;left:72px}}.cover-meta span{{display:grid;color:#aec2d3}}.cover-meta b{{color:white;font-size:16px}}
.toc{{padding:20px 72px;background:#0b1f33;color:#b8cad9;display:flex;gap:24px;flex-wrap:wrap}}.toc a{{color:inherit;text-decoration:none}}.toc a:hover{{color:white}}
.content{{padding:46px 60px 70px}}section{{margin-bottom:48px;scroll-margin-top:20px}}.section-head{{display:flex;justify-content:space-between;align-items:end;gap:24px;margin-bottom:18px}}h2{{margin:0;font-size:25px;color:var(--navy)}}.section-head p{{margin:0;color:var(--muted)}}
.summary{{display:grid;grid-template-columns:repeat(5,1fr);gap:12px}}.stat{{padding:20px;border:1px solid var(--line);border-radius:12px;background:linear-gradient(155deg,#fff,#f7f9fb)}}.stat small{{color:var(--muted)}}.stat b{{display:block;font-size:26px;margin-top:6px;color:var(--navy)}}
.scope{{display:grid;grid-template-columns:1.4fr 1fr;gap:16px;margin-top:16px}}.note{{padding:20px 22px;border-radius:12px;background:var(--soft);border-left:4px solid var(--blue)}}.note h3{{margin:0 0 8px}}.note p{{margin:5px 0;color:var(--muted)}}.quality{{border-left-color:var(--cyan)}}
.table-wrap{{overflow:auto;border:1px solid var(--line);border-radius:12px}}table{{width:100%;border-collapse:collapse;min-width:1050px}}th{{font-size:12px;color:var(--muted);background:#f5f7fa;text-align:right;padding:11px 12px;border-bottom:1px solid var(--line);white-space:nowrap}}th:nth-child(2),td:nth-child(2){{text-align:left}}td{{text-align:right;padding:12px;border-bottom:1px solid #edf0f4;white-space:nowrap}}tbody tr:last-child td{{border-bottom:0}}tbody tr:hover{{background:#f7faff}}td small,.player small,.primary small{{display:block;color:var(--muted);font-size:11px}}.rank{{display:inline-grid;place-items:center;min-width:27px;height:27px;border-radius:8px;background:#edf1f5;font-weight:800}}.rank-1{{background:#f5d88e}}.rank-2{{background:#dce4ea}}.rank-3{{background:#e7c2a3}}.primary{{font-weight:800;color:var(--blue)}}.trend{{font-weight:700}}.up{{color:var(--green)}}.down{{color:var(--red)}}.flat{{color:var(--muted)}}
.specialty-overview{{border:1px solid var(--line);border-radius:14px;padding:20px;margin-bottom:22px;background:linear-gradient(145deg,#fff,#f5f8fc)}}.specialty-overview h3{{margin:0;color:var(--navy)}}.specialty-overview p{{margin:3px 0 10px;color:var(--muted);font-size:12px}}.specialty-heatmap{{display:block;width:100%;height:auto;max-height:390px}}.heat-head{{font-size:11px;font-weight:800;fill:#526176}}.heat-player{{font-size:11px;fill:#26364b}}.heat-score{{font-size:11px;font-weight:800;fill:#24364b;pointer-events:none}}.heat-light{{fill:white}}
.specialty-groups{{display:grid;gap:22px}}.specialty-group{{border:1px solid var(--line);border-radius:14px;padding:20px;background:#fbfcfe}}.specialty-title{{display:flex;align-items:center;gap:12px;margin-bottom:15px}}.specialty-title>span{{display:grid;place-items:center;width:38px;height:38px;border-radius:10px;color:white;font-weight:900}}.specialty-title h3{{margin:0;color:var(--navy);font-size:19px}}.specialty-title p{{margin:1px 0 0;color:var(--muted);font-size:12px}}.specialty-visual{{display:grid;grid-template-columns:190px 1fr;align-items:center;gap:12px;border:1px solid var(--line);border-radius:11px;padding:14px;margin-bottom:12px;background:white}}.specialty-visual h4{{margin:0;font-size:15px;color:var(--navy)}}.specialty-visual p{{margin:3px 0;color:var(--muted);font-size:11px}}.specialty-chart{{display:block;width:100%;height:auto;max-height:310px}}.specialty-track{{fill:#edf1f5}}.specialty-bar{{opacity:.9}}.specialty-label{{font-size:11px;fill:#35465b}}.specialty-value{{font-size:11px;font-weight:800;fill:#26364b}}.categories{{display:grid;grid-template-columns:repeat(5,1fr);gap:10px}}.category{{border:1px solid var(--line);border-radius:10px;padding:14px;background:white}}.category h4{{margin:0 0 10px;font-size:14px}}.category ol{{list-style:none;padding:0;margin:0}}.category li{{position:relative;display:grid;grid-template-columns:24px minmax(0,1fr) auto;gap:6px;padding:7px 4px;border-top:1px solid #edf0f4;font-size:12px;overflow:hidden}}.cat-fill{{position:absolute;inset:2px auto 2px 0;width:var(--bar);background:var(--accent);opacity:.11;border-radius:4px}}.category li>span:not(.cat-fill){{position:relative;z-index:1}}.cat-rank{{font-weight:800;color:var(--gold)}}.cat-name{{overflow:hidden;text-overflow:ellipsis;white-space:nowrap}}.cat-value{{font-weight:700;white-space:nowrap}}
.charts{{display:grid;grid-template-columns:repeat(3,1fr);gap:14px}}.chart-card{{border:1px solid var(--line);border-radius:12px;padding:16px}}.chart-card h3{{margin:0}}.chart-card p{{margin:3px 0;color:var(--muted);font-size:12px}}.chart{{width:100%;height:auto;margin-top:8px}}.axis{{stroke:#bdc8d5;stroke-width:1}}.bars rect{{fill:#2f6fed}}.points circle{{fill:#10a5a5;opacity:.78;stroke:white;stroke-width:1.5}}.chart-labels text,.axis-title{{font-size:10px;fill:#718096}}.chart-empty{{height:220px;display:grid;place-items:center;color:var(--muted)}}
.profiles{{display:grid;grid-template-columns:repeat(5,1fr);gap:12px}}.profile{{border:1px solid var(--line);border-radius:12px;overflow:hidden}}.profile-head{{display:flex;gap:10px;padding:15px 15px 4px}}.profile-rank{{font-size:18px;font-weight:900;color:var(--gold)}}.profile h3{{margin:0}}.profile p{{margin:2px 0;color:var(--muted);font-size:11px}}.radar{{width:100%;height:160px}}.radar-grid polygon,.radar-grid line{{fill:none;stroke:#d9e1e9;stroke-width:1}}.radar-data{{fill:#2f6fed33;stroke:#2f6fed;stroke-width:2}}.radar-labels text{{font-size:10px;fill:#66758a}}.profile-metrics{{display:grid;grid-template-columns:1fr 1fr;background:var(--soft)}}.profile-metrics span{{padding:10px;border:1px solid white;color:var(--muted);font-size:10px}}.profile-metrics b{{display:block;color:var(--ink);font-size:14px}}
.method{{display:grid;grid-template-columns:1fr 1fr;gap:16px}}.method article{{padding:20px;border:1px solid var(--line);border-radius:12px}}.method h3{{margin-top:0}}.method ul{{margin:0;padding-left:20px;color:var(--muted)}}footer{{padding:24px 60px;background:#102a43;color:#b8cad9;display:flex;justify-content:space-between;gap:24px}}
@media(max-width:1180px){{.categories{{grid-template-columns:repeat(3,1fr)}}}}
@media(max-width:1000px){{.summary{{grid-template-columns:repeat(3,1fr)}}.charts,.categories{{grid-template-columns:1fr 1fr}}.profiles{{grid-template-columns:repeat(2,1fr)}}}}
@media(max-width:680px){{.page{{width:100%;margin:0;box-shadow:none}}.cover{{padding:44px 24px;min-height:500px}}h1{{font-size:34px}}.cover-meta{{left:24px;bottom:38px;flex-direction:column;gap:8px}}.toc,.content{{padding-left:20px;padding-right:20px}}.summary,.scope,.charts,.categories,.profiles,.method,.specialty-visual{{grid-template-columns:1fr}}.specialty-group,.specialty-overview{{padding:14px}}footer{{padding:24px 20px;display:block}}}}
@media print{{body{{background:white}}.page{{width:100%;margin:0;box-shadow:none}}.toc{{display:none}}.cover{{min-height:265mm;break-after:page}}.content{{padding:24px}}section{{break-inside:auto}}.stat,.note,.category,.chart-card,.profile,.method article,.specialty-overview,.specialty-visual{{break-inside:avoid}}.categories{{grid-template-columns:repeat(3,1fr)}}.specialty-group{{break-before:page}}.specialty-group:first-child{{break-before:auto}}.profiles{{grid-template-columns:repeat(3,1fr)}}a{{color:inherit}}}}
</style></head><body><main class="page">
<header class="cover"><div class="eyebrow">LOL UNKNOWN MODE · OFFLINE REPORT</div><h1>{html.escape(area_name)}<br>未知模式排行榜报告</h1><p class="lead">用胜负驱动的 TrueSkill 衡量长期实力，用输出、发育、参团与视野解释玩家表现。评分与表现指标分离，避免因位置差异直接修正主排名。</p><div class="cover-meta"><span>大区<b>{html.escape(area_name)} · {html.escape(area_network)}</b></span><span>数据期间<b>{_date(summary["first_match"])} — {_date(summary["last_match"])}</b></span><span>生成时间<b>{generated.astimezone().strftime("%Y-%m-%d %H:%M")}</b></span></div></header>
<nav class="toc"><a href="#overview">01 数据摘要</a><a href="#ranking">02 综合排行</a><a href="#categories">03 专项榜单</a><a href="#insights">04 分布与趋势</a><a href="#players">05 顶尖玩家</a><a href="#method">说明</a></nav>
<div class="content">
<section id="overview"><div class="section-head"><div><h2>01 数据摘要</h2><p>先确认样本范围和可信度，再解读排名。</p></div></div><div class="summary">
<article class="stat"><small>收录对局</small><b>{int(summary["matches"]):,}</b></article><article class="stat"><small>观测玩家</small><b>{all_player_count:,}</b></article><article class="stat"><small>正式入榜</small><b>{len(rows):,}</b></article><article class="stat"><small>参赛记录</small><b>{int(summary["participants"]):,}</b></article><article class="stat"><small>最低场次</small><b>{min_games}</b></article></div>
<div class="scope"><article class="note"><h3>统计范围</h3><p>Queue ID：{html.escape(queue_text)}</p><p>时间：{_date(summary["first_match"], True)} 至 {_date(summary["last_match"], True)}</p><p>主表展示前 {top_n} 名，完整排名见附带 CSV。</p></article><article class="note quality"><h3>数据质量</h3><p>{html.escape(warning_html)}</p><p>{insufficient} 名玩家因不足 {min_games} 场未进入正式榜单。</p><p>重复批次与重复对局在导入时去重。</p></article></div></section>
<section id="ranking"><div class="section-head"><div><h2>02 综合排行</h2><p>主顺序为 TrueSkill 保守分 μ - 3σ；近10场仅作状态解释。</p></div></div><div class="table-wrap"><table><thead><tr><th>#</th><th>玩家</th><th>保守分</th><th>场次</th><th>胜-负</th><th>胜率</th><th>KDA</th><th>参团率</th><th>DPM</th><th>近期胜率</th><th>近10场评分</th></tr></thead><tbody>{''.join(table_rows) if table_rows else '<tr><td colspan="11">暂无达到入榜门槛的玩家</td></tr>'}</tbody></table></div></section>
<section id="categories"><div class="section-head"><div><h2>03 专项榜单</h2><p>先看五维热力图与核心指标条形图，再查看 25 项 TOP 10 明细；所有表现指标均不反向修正综合评分。</p></div></div><article class="specialty-overview"><h3>综合榜前 10 · 五维能力热力图</h3><p>数字是该玩家在全部入榜玩家中的组内平均百分位，颜色越深表示相对表现越突出。</p>{_specialty_heatmap_svg(rows)}</article><div class="specialty-groups">{_category_cards(rows)}</div></section>
<section id="insights"><div class="section-head"><div><h2>04 分布与趋势</h2><p>从分布、相关关系和活跃日期三个角度检查榜单。</p></div></div><div class="charts"><article class="chart-card"><h3>保守分分布</h3><p>看玩家是否形成明显梯队。</p>{_histogram_svg([float(row["skill_score"]) for row in rows])}</article><article class="chart-card"><h3>输出与胜率</h3><p>点位仅表示相关性，不表示因果。</p>{_scatter_svg(rows)}</article><article class="chart-card"><h3>近期对局量</h3><p>最多展示最近14个有数据的日期。</p>{_volume_svg(day_counts)}</article></div></section>
<section id="players"><div class="section-head"><div><h2>05 顶尖玩家速览</h2><p>雷达图表示入榜玩家中的指标百分位，不是原始数值。</p></div></div><div class="profiles">{''.join(profile_cards) if profile_cards else '<p>暂无玩家画像。</p>'}</div></section>
<section id="method"><div class="section-head"><div><h2>方法与解读边界</h2><p>报告的可信度来自可重建、可校验和明确的统计口径。</p></div></div><div class="method"><article><h3>排名规则</h3><ul><li>按对局时间顺序重放 TrueSkill。</li><li>评分只使用队伍组成和胜负。</li><li>主榜展示保守分 μ - 3σ。</li><li>近10场评分变化是短期状态，不是独立评级。</li></ul></article><article><h3>指标边界</h3><ul><li>KDA = (击杀 + 助攻) / max(死亡, 1)。</li><li>DPM、GPM、CSPM、视野和控制均按对局时长归一化。</li><li>稳定指数使用原指标 ÷ (1 + 变异系数)，同时考虑水平和波动。</li><li>团队占比按每场本队总量计算后取平均；并列第一均计入第一场次。</li><li>不同位置存在天然指标差异，专项榜不等于综合实力。</li><li>各大区独立评分，不做严格的跨区比较。</li></ul></article></div></section>
</div><footer><span>LOLRanks · 离线排行榜报告</span><span>完整数据见同目录 CSV；可使用浏览器“打印”导出 PDF。</span></footer></main></body></html>'''


def generate_report(
    db: sqlite3.Connection,
    output_root: str | Path,
    area_id: int,
    min_games: int = 10,
    top_n: int = 20,
    generated_at: datetime | None = None,
) -> ReportBundle:
    """为一个大区生成完整离线报告包。"""
    if area_id not in AREA_BY_ID:
        raise ValueError(f"未知大区: {area_id}")
    if min_games < 1 or top_n < 1:
        raise ValueError("min_games 和 top_n 必须大于 0")
    generated = generated_at or datetime.now(timezone.utc)
    if generated.tzinfo is None:
        generated = generated.replace(tzinfo=timezone.utc)

    raw_rows = db.execute(
        "SELECT * FROM ratings WHERE area_id=? ORDER BY skill_score DESC, games DESC",
        (area_id,),
    ).fetchall()
    if not raw_rows:
        raise ValueError(f"大区 {area_id} 没有可用的排名数据，请先导入并重建排行榜")
    all_rows = [dict(row) for row in raw_rows]
    rows = [row for row in all_rows if int(row["games"]) >= min_games]

    match_summary = db.execute(
        """
        SELECT COUNT(*) AS matches, MIN(started_at) AS first_match,
               MAX(started_at) AS last_match, SUM(early_surrender) AS early_surrenders
        FROM matches WHERE area_id=?
        """,
        (area_id,),
    ).fetchone()
    participants = int(db.execute(
        "SELECT COUNT(*) FROM participants WHERE area_id=?", (area_id,)
    ).fetchone()[0])
    afk_records = int(db.execute(
        "SELECT COUNT(*) FROM participants WHERE area_id=? AND afk=1", (area_id,)
    ).fetchone()[0])
    abnormal_matches = int(db.execute(
        """
        SELECT COUNT(*) FROM (
            SELECT match_id, COUNT(*) AS members, COUNT(DISTINCT team_id) AS teams
            FROM participants WHERE area_id=? GROUP BY match_id
            HAVING members != 10 OR teams != 2
        )
        """,
        (area_id,),
    ).fetchone()[0])
    queue_ids = [
        int(row[0]) for row in db.execute(
            "SELECT DISTINCT queue_id FROM matches WHERE area_id=? ORDER BY queue_id",
            (area_id,),
        )
    ]
    summary: dict[str, object] = {
        "matches": int(match_summary["matches"] or 0),
        "participants": participants,
        "first_match": float(match_summary["first_match"] or 0),
        "last_match": float(match_summary["last_match"] or 0),
        "early_surrenders": int(match_summary["early_surrenders"] or 0),
        "afk_records": afk_records,
        "abnormal_matches": abnormal_matches,
        "queue_ids": queue_ids,
    }

    recent: dict[str, list[int]] = defaultdict(list)
    for row in db.execute(
        """
        SELECT p.player_id, p.win FROM participants p
        JOIN matches m ON m.area_id=p.area_id AND m.match_id=p.match_id
        WHERE p.area_id=? ORDER BY p.player_id, m.started_at DESC, p.match_id DESC
        """,
        (area_id,),
    ):
        recent[str(row["player_id"])].append(int(row["win"]))

    history: dict[str, list[float]] = defaultdict(list)
    for row in db.execute(
        """
        SELECT rh.player_id, rh.skill_score FROM rating_history rh
        JOIN matches m ON m.area_id=rh.area_id AND m.match_id=rh.match_id
        WHERE rh.area_id=? ORDER BY rh.player_id, m.started_at DESC, rh.match_id DESC
        """,
        (area_id,),
    ):
        history[str(row["player_id"])].append(float(row["skill_score"]))
    trends = {
        player_id: scores[0] - scores[min(9, len(scores) - 1)]
        for player_id, scores in history.items() if scores
    }

    for row in rows:
        player_id = str(row["player_id"])
        games = max(int(row["games"]), 1)
        recent_results = recent.get(player_id, [])[:10]
        current_streak = _streak(recent.get(player_id, []))
        row["recent_win_rate"] = (
            sum(recent_results) / len(recent_results) if recent_results else 0.0
        )
        row["current_streak"] = current_streak
        row["current_win_streak"] = max(current_streak, 0)
        row["rating_trend"] = trends.get(player_id, 0.0)
        row["top_damage_rate"] = int(row["top_damage_games"]) / games
        row["top_kp_rate"] = int(row["top_kp_games"]) / games
        row["top_vision_rate"] = int(row["top_vision_games"]) / games
        row["output_stability"] = float(row["dpm"]) / (1 + float(row["dpm_cv"]))
        row["kda_stability"] = float(row["kda"]) / (1 + float(row["kda_cv"]))

    day_counter = Counter(
        _date(row[0])
        for row in db.execute(
            "SELECT started_at FROM matches WHERE area_id=? ORDER BY started_at", (area_id,)
        )
    )
    day_counts = sorted(day_counter.items())

    area = AREA_BY_ID[area_id]
    folder_name = f"{generated.astimezone().strftime('%Y%m%d_%H%M%S')}_{_safe_name(area.name)}"
    directory = Path(output_root) / folder_name
    suffix = 2
    while directory.exists():
        directory = Path(output_root) / f"{folder_name}_{suffix}"
        suffix += 1
    directory.mkdir(parents=True)
    html_path = directory / "未知模式排行榜报告.html"
    leaderboard_path = directory / "排行榜明细.csv"
    matches_path = directory / "玩家逐场战绩.csv"
    manifest_path = directory / "report_manifest.json"

    page = _report_html(
        area_name=area.name,
        area_network=area.network,
        generated=generated,
        rows=rows,
        all_player_count=len(all_rows),
        min_games=min_games,
        top_n=top_n,
        summary=summary,
        recent=recent,
        trends=trends,
        day_counts=day_counts,
    )
    _atomic_text(html_path, page)

    leaderboard_header = [
        "报告名次", "大区ID", "玩家ID", "玩家名", "TrueSkill保守分", "mu", "sigma",
        "场次", "胜场", "负场", "胜率", "击杀", "死亡", "助攻", "KDA", "场均击杀",
        "场均死亡", "场均助攻", "参团率", "DPM", "伤害占比", "分均承伤", "GPM",
        "CSPM", "分均视野", "分均控制", "伤害经济转化", "团队经济占比",
        "团队补刀占比", "团队承伤占比", "团队视野占比", "KDA变异系数",
        "DPM变异系数", "MVP率", "SVP率", "队内输出第一场次", "队内输出第一率",
        "队内参团第一场次", "队内参团第一率", "队内视野第一场次", "队内视野第一率",
        "稳定输出指数", "稳定KDA指数", "英雄池", "MVP", "SVP", "近十场胜率",
        "当前连胜负", "近十场评分变化", "最后对局",
    ]

    def leaderboard_values(index: int, row: dict[str, object]) -> list[object]:
        player_id = str(row["player_id"])
        recent_results = recent.get(player_id, [])[:10]
        return [
            index, area_id, player_id, row["display_name"], row["skill_score"], row["mu"], row["sigma"],
            row["games"], row["wins"], row["losses"], row["win_rate"], row["kills"], row["deaths"],
            row["assists"], row["kda"], row["avg_kills"], row["avg_deaths"], row["avg_assists"],
            row["kill_participation"], row["dpm"], row["damage_share"], row["damage_taken_pm"],
            row["gpm"], row["cspm"], row["vision_pm"], row["cc_pm"],
            row["damage_gold_efficiency"], row["gold_share"], row["cs_share"],
            row["damage_taken_share"], row["vision_share"], row["kda_cv"], row["dpm_cv"],
            row["mvp_rate"], row["svp_rate"], row["top_damage_games"], row["top_damage_rate"],
            row["top_kp_games"], row["top_kp_rate"], row["top_vision_games"], row["top_vision_rate"],
            row["output_stability"], row["kda_stability"], row["champion_pool"], row["mvps"],
            row["svps"], sum(recent_results) / len(recent_results) if recent_results else 0,
            row["current_streak"], trends.get(player_id, 0), _date(float(row["last_match_at"]), True),
        ]

    _atomic_csv(
        leaderboard_path,
        leaderboard_header,
        (leaderboard_values(index, row) for index, row in enumerate(rows, 1)),
    )

    match_rows = db.execute(
        """
        SELECT m.match_id, m.started_at, m.queue_id, m.game_mode, m.patch,
               m.duration_seconds, p.player_id, p.display_name, p.team_id,
               p.champion_id, p.role, p.win, p.kills, p.deaths, p.assists,
               p.damage_to_champions, p.damage_taken, p.gold_earned,
               p.minions_killed, p.vision_score, p.cc_seconds, p.mvp, p.svp,
               p.afk, p.surrendered
        FROM participants p JOIN matches m
          ON m.area_id=p.area_id AND m.match_id=p.match_id
        WHERE p.area_id=? ORDER BY m.started_at DESC, m.match_id, p.team_id, p.player_id
        """,
        (area_id,),
    ).fetchall()
    match_header = [
        "对局ID", "开始时间", "Queue ID", "模式", "版本", "时长秒", "玩家ID", "玩家名",
        "队伍", "英雄ID", "位置", "是否胜利", "击杀", "死亡", "助攻", "英雄伤害", "承受伤害",
        "获得金币", "补刀", "视野", "控制秒", "MVP", "SVP", "挂机", "投降",
    ]
    _atomic_csv(
        matches_path,
        match_header,
        (
            [row["match_id"], _date(row["started_at"], True), row["queue_id"], row["game_mode"],
             row["patch"], row["duration_seconds"], row["player_id"], row["display_name"],
             row["team_id"], row["champion_id"], row["role"], row["win"], row["kills"],
             row["deaths"], row["assists"], row["damage_to_champions"], row["damage_taken"],
             row["gold_earned"], row["minions_killed"], row["vision_score"], row["cc_seconds"],
             row["mvp"], row["svp"], row["afk"], row["surrendered"]]
            for row in match_rows
        ),
    )

    manifest = {
        "report_version": "1.2",
        "generated_at": generated.isoformat(timespec="seconds"),
        "area": {"id": area.id, "name": area.name, "network": area.network, "code": area.code},
        "filters": {"min_games": min_games, "top_n_in_html": top_n, "queue_ids": queue_ids},
        "coverage": summary,
        "players": {"observed": len(all_rows), "qualified": len(rows)},
        "files": {
            html_path.name: {"sha256": _sha256(html_path), "bytes": html_path.stat().st_size},
            leaderboard_path.name: {"sha256": _sha256(leaderboard_path), "bytes": leaderboard_path.stat().st_size},
            matches_path.name: {"sha256": _sha256(matches_path), "bytes": matches_path.stat().st_size},
        },
        "method": {
            "primary_ranking": "TrueSkill conservative score (mu - 3*sigma)",
            "performance_metrics_affect_rating": False,
            "specialty_groups": [
                "combat", "output", "development", "teamwork", "form_and_stability"
            ],
            "cross_area_comparison": False,
        },
    }
    _atomic_text(manifest_path, json.dumps(manifest, ensure_ascii=False, indent=2))
    return ReportBundle(directory, html_path, leaderboard_path, matches_path, manifest_path)


def data_area_ids(db: sqlite3.Connection) -> list[int]:
    return [
        int(row[0])
        for row in db.execute("SELECT DISTINCT area_id FROM matches ORDER BY area_id")
    ]
