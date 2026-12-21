"""Windows WeGame 采集系统命令行。"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from contracts.areas import area_label, parse_area_selection

from .crawler import crawl_and_export
from .source import WeGameSource
from .state import connect
from .wegame import WegameApiClient, load_cookies, validate_cookies


def _queue_ids(value: str) -> set[int]:
    try:
        result = {int(token.strip()) for token in value.replace("，", ",").split(",") if token.strip()}
    except ValueError as exc:
        raise argparse.ArgumentTypeError("queue-id 必须是数字") from exc
    if not result:
        raise argparse.ArgumentTypeError("至少需要一个 queue-id")
    return result


def parser() -> argparse.ArgumentParser:
    root = argparse.ArgumentParser(prog="lolhistory-collector", description="Windows WeGame 数据采集器")
    sub = root.add_subparsers(dest="command")
    crawl = sub.add_parser("crawl", help="采集并向共享目录导出数据包")
    crawl.add_argument("--cookies", required=True)
    crawl.add_argument("--areas", default="1")
    crawl.add_argument("--queue-id", required=True, type=_queue_ids)
    crawl.add_argument("--state", default="data/collector_state.db")
    crawl.add_argument("--output", required=True, help="共享目录的 inbox")
    crawl.add_argument("--max-players", type=int, default=100)
    crawl.add_argument("--max-games", type=int, default=500)
    crawl.add_argument("--recrawl-hours", type=float, default=24)

    capture = sub.add_parser("capture-cookies")
    capture.add_argument("--output", "-o", default="cookies.json")
    capture.add_argument("--timeout", type=int, default=180)
    capture.add_argument("--port", type=int, default=8080)
    sub.add_parser("install-cert")
    extract = sub.add_parser("extract-cookies")
    extract.add_argument("directory", nargs="?", default="wegame-api-export")
    extract.add_argument("--output", "-o", default="cookies.json")
    return root


def main(argv: list[str] | None = None) -> int:
    args = parser().parse_args(argv)
    try:
        if args.command == "crawl":
            cookies = load_cookies(args.cookies)
            missing = validate_cookies(cookies)
            if missing:
                raise ValueError(f"Cookie 缺少: {', '.join(missing)}")
            areas = parse_area_selection(args.areas)
            print("大区: " + "、".join(area_label(area_id) for area_id in areas))
            client = WegameApiClient(cookies)
            source = WeGameSource(client)
            db = connect(args.state)
            try:
                result = crawl_and_export(
                    source, db, areas, args.queue_id, args.output,
                    args.max_players, args.max_games, args.recrawl_hours,
                )
            finally:
                source.close()
                db.close()
            print(
                f"采集完成: {result.players} 名玩家 / "
                f"{result.new_matches} 场新对局 / {result.exported_matches} 场待导入"
            )
            if result.batch_path:
                print(f"数据包: {result.batch_path.resolve()}")
            else:
                print("没有需要导出的新对局")
            return 0
        if args.command == "capture-cookies":
            from .capture_cookies import run_capture
            run_capture(args.output, args.timeout, args.port)
            return 0
        if args.command == "install-cert":
            from .capture_cookies import install_cert
            return 0 if install_cert() else 1
        if args.command == "extract-cookies":
            from .cookie_extract import auto_extract_and_save
            auto_extract_and_save(args.directory, args.output)
            return 0
        parser().print_help()
        return 0
    except (OSError, ValueError, RuntimeError) as exc:
        print(f"错误: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
