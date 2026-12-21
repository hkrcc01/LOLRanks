"""
WeGame 低层接口。

这是从原项目保留的边界：Cookie 认证、玩家对局列表、对局详情和
种子角色资料。数据库、爬虫、统计和页面均不依赖本文件的原始字段。
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import requests
import urllib3

urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)

WEGAME_API_BASE = "https://www.wegame.com.cn"
BATTLE_LIST_PATH = "/api/v1/wegame.pallas.game.LolBattle/GetBattleList"
BATTLE_DETAIL_PATH = "/api/v1/wegame.pallas.game.LolBattle/GetBattleDetail"
SUMMONER_INFO_PATH = "/api/v1/wegame.pallas.game.LolBattle/GetSummonerInfo"

WEGAME_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "Chrome/109.0.0.0 Safari/537.36 qblink wegame.exe WeGame/6.5.2.5120"
)
REQUIRED_COOKIE_KEYS = ("puin", "pkey", "tgp_biz_ticket", "tgp_id")


class WegameApiError(RuntimeError):
    def __init__(self, status_code: int, message: str, url: str = ""):
        self.status_code = status_code
        self.message = message
        self.url = url
        super().__init__(f"[{status_code}] {message}" + (f" ({url})" if url else ""))


class WegameApiClient:
    def __init__(self, cookies: dict[str, str], timeout: int = 15):
        self.cookies = cookies
        self.timeout = timeout
        self.puin = cookies.get("puin", "")
        self.session = requests.Session()
        self.session.verify = False
        self.session.headers.update(
            {
                "User-Agent": WEGAME_UA,
                "Accept": "*/*",
                "Accept-Language": "zh-CN,zh;q=0.9",
                "Content-Type": "application/json",
                "Referer": "https://www.wegame.com.cn/helper/lol/index.html",
                "trpc-caller": "wegame.pallas.web.LolBattle",
            }
        )
        for key, value in cookies.items():
            self.session.cookies.set(key, value)

    def _post(
        self,
        path: str,
        body: dict[str, Any],
        extra_headers: dict[str, str] | None = None,
    ) -> dict[str, Any]:
        url = f"{WEGAME_API_BASE}{path}"
        try:
            response = self.session.post(
                url, json=body, headers=extra_headers, timeout=self.timeout
            )
            response.raise_for_status()
            payload = response.json()
        except requests.HTTPError as exc:
            code = exc.response.status_code if exc.response is not None else 0
            raise WegameApiError(code, str(exc), url) from exc
        except requests.RequestException as exc:
            raise WegameApiError(0, str(exc), url) from exc
        except ValueError as exc:
            raise WegameApiError(0, "WeGame 返回了非 JSON 内容", url) from exc

        result = payload.get("result", {})
        error_code = int(result.get("error_code", 0) or 0)
        if error_code:
            raise WegameApiError(
                error_code,
                str(result.get("error_message") or "WeGame 业务错误"),
                url,
            )
        return payload

    def get_summoner_info(self, area: int = 1) -> dict[str, Any]:
        if not self.puin:
            raise WegameApiError(0, "GetSummonerInfo 缺少 puin")
        return self._post(
            SUMMONER_INFO_PATH,
            {"account_type": 1, "area": area, "id": self.puin, "from_src": "lol_helper"},
            extra_headers={"trpc-caller": "wegame.pallas.web.TftBattle"},
        )

    def get_battle_list(
        self,
        area: int = 1,
        offset: int = 0,
        count: int = 10,
        filter_str: str = "",
        player_id: str | None = None,
        account_type: int = 1,
    ) -> dict[str, Any]:
        identity = player_id or (self.puin if account_type == 1 else "")
        if not identity:
            raise WegameApiError(0, "GetBattleList 缺少玩家 ID")
        return self._post(
            BATTLE_LIST_PATH,
            {
                "account_type": account_type,
                "area": area,
                "id": identity,
                "count": min(max(count, 1), 10),
                "filter": filter_str,
                "offset": offset,
                "from_src": "lol_helper",
            },
        )

    def get_battle_detail(
        self, game_id: str, area: int = 1, openid: str | None = None
    ) -> dict[str, Any]:
        if not openid:
            raise WegameApiError(0, "GetBattleDetail 缺少 openid")
        return self._post(
            BATTLE_DETAIL_PATH,
            {
                "account_type": 2,
                "area": area,
                "id": openid,
                "game_id": str(game_id),
                "from_src": "lol_helper",
            },
        )

    def close(self) -> None:
        self.session.close()

    def __enter__(self) -> "WegameApiClient":
        return self

    def __exit__(self, *_args: object) -> None:
        self.close()


def load_cookies(path: str | Path) -> dict[str, str]:
    payload = json.loads(Path(path).read_text(encoding="utf-8"))
    if isinstance(payload, dict):
        return {str(key): str(value) for key, value in payload.items()}
    if isinstance(payload, list):
        return {
            str(item["name"]): str(item["value"])
            for item in payload
            if isinstance(item, dict) and item.get("name") and item.get("value")
        }
    raise ValueError("Cookie 文件必须是 JSON 对象或 Cookie 列表")


def validate_cookies(cookies: dict[str, str]) -> list[str]:
    return [key for key in REQUIRED_COOKIE_KEYS if not cookies.get(key)]
