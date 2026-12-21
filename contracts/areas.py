"""两个系统共用的 29 个国服大区标识。"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class Area:
    id: int
    name: str
    network: str
    code: str


AREAS: tuple[Area, ...] = (
    Area(1, "艾欧尼亚", "电信一", "HN1"), Area(2, "比尔吉沃特", "网通一", "WT1"),
    Area(3, "祖安", "电信二", "HN2"), Area(4, "诺克萨斯", "电信三", "HN3"),
    Area(5, "班德尔城", "电信四", "HN4"), Area(6, "德玛西亚", "网通二", "WT2"),
    Area(7, "皮尔特沃夫", "电信五", "HN5"), Area(8, "战争学院", "电信六", "HN6"),
    Area(9, "弗雷尔卓德", "网通三", "WT3"), Area(10, "巨神峰", "电信七", "HN7"),
    Area(11, "雷瑟守备", "电信八", "HN8"), Area(12, "无畏先锋", "网通四", "WT4"),
    Area(13, "裁决之地", "电信九", "HN9"), Area(14, "黑色玫瑰", "电信十", "HN10"),
    Area(15, "暗影岛", "电信十一", "HN11"), Area(16, "恕瑞玛", "网通五", "WT5"),
    Area(17, "钢铁烈阳", "电信十二", "HN12"), Area(18, "水晶之痕", "电信十三", "HN13"),
    Area(19, "均衡教派", "电信十四", "HN14"), Area(20, "扭曲丛林", "网通六", "WT6"),
    Area(21, "教育网专区", "教育网", "EDU1"), Area(22, "影流", "电信十五", "HN15"),
    Area(23, "守望之海", "电信十六", "HN16"), Area(24, "征服之海", "电信十七", "HN17"),
    Area(25, "卡拉曼达", "电信十八", "HN18"), Area(26, "巨龙之巢", "网通七", "WT7"),
    Area(27, "皮城警备", "电信十九", "HN19"), Area(30, "男爵领域", "全网络大区一", "BGP1"),
    Area(31, "峡谷之巅", "全网络大区二", "BGP2"),
)

AREA_BY_ID = {area.id: area for area in AREAS}
AREA_ID_BY_NAME = {area.name: area.id for area in AREAS}


def parse_area_selection(value: str | None) -> list[int]:
    text = (value or "1").strip()
    if text.lower() in {"all", "全部"}:
        return [area.id for area in AREAS]
    result: list[int] = []
    for raw in text.replace("，", ",").split(","):
        token = raw.strip()
        if not token:
            continue
        try:
            area_id = int(token)
        except ValueError:
            area_id = AREA_ID_BY_NAME.get(token, -1)
        if area_id not in AREA_BY_ID:
            raise ValueError(f"未知大区: {token}")
        if area_id not in result:
            result.append(area_id)
    if not result:
        raise ValueError("至少需要一个大区")
    return result


def area_label(area_id: int) -> str:
    area = AREA_BY_ID.get(area_id)
    return f"{area.name}（{area.network}）" if area else f"大区 {area_id}"
