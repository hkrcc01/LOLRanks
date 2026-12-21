"""Ubuntu 离线排行榜报告系统命令行。"""

from __future__ import annotations

import argparse
import sys
import webbrowser
from pathlib import Path

from contracts.areas import AREAS, parse_area_selection

from .database import connect, counts
from .importer import import_batches
from .ranking import rebuild_ratings
from .report import ReportBundle, data_area_ids, generate_report

DEFAULT_DB = "data/leaderboard.db"


def _report_options(command: argparse.ArgumentParser) -> None:
    command.add_argument("--reports-dir", default="reports", help="报告包输出根目录")
    command.add_argument("--min-games", type=int, default=10, help="正式入榜最低场次")
    command.add_argument("--top", type=int, default=20, help="HTML 主榜展示人数")
    command.add_argument("--open", action="store_true", help="生成后用默认浏览器打开首份离线报告")


def _generate_reports(db, area_ids: list[int], args) -> list[ReportBundle]:
    bundles = [
        generate_report(
            db, args.reports_dir, area_id,
            min_games=args.min_games, top_n=args.top,
        )
        for area_id in area_ids
    ]
    if args.open and bundles:
        webbrowser.open(bundles[0].html.resolve().as_uri())
    return bundles


def _print_reports(bundles: list[ReportBundle]) -> None:
    for bundle in bundles:
        print(f"报告: {bundle.html.resolve()}")
        print(f"明细: {bundle.leaderboard_csv.resolve()}")


def parser() -> argparse.ArgumentParser:
    root = argparse.ArgumentParser(prog="lolhistory-leaderboard", description="Ubuntu 离线排行榜报告系统")
    sub = root.add_subparsers(dest="command")

    load = sub.add_parser("import", help="导入 Windows 采集器或 Mock 生成的数据包")
    load.add_argument("path", help="包含 manifest 和 jsonl.ready 的目录")
    load.add_argument("--db", default=DEFAULT_DB)
    load.add_argument("--archive-dir", help="成功后移动数据包的目录")
    _report_options(load)

    refresh = sub.add_parser("refresh", help="从已导入数据重建排行榜并生成报告")
    refresh.add_argument("--db", default=DEFAULT_DB)
    refresh.add_argument("--areas", help="大区 ID/名称，默认为数据库中的全部大区")
    _report_options(refresh)

    report = sub.add_parser("report", help="从现有排名数据库生成离线报告")
    report.add_argument("--db", default=DEFAULT_DB)
    report.add_argument("--areas", help="大区 ID/名称，默认为数据库中的全部大区")
    _report_options(report)

    sub.add_parser("areas", help="列出 29 个大区")
    return root


def main(argv: list[str] | None = None) -> int:
    args = parser().parse_args(argv)
    try:
        if args.command == "import":
            db = connect(args.db)
            try:
                result = import_batches(db, args.path, args.archive_dir)
                ratings = rebuild_ratings(db)
                totals = counts(db)
                bundles = _generate_reports(db, data_area_ids(db), args)
            finally:
                db.close()
            print(
                f"导入完成: {result.batches} 个新批次，"
                f"跳过 {result.skipped_batches} 个，新增 {result.new_matches} 场对局"
            )
            print(f"当前: {totals['players']} 名玩家 / {totals['matches']} 场对局 / {ratings} 人入榜")
            print(f"SQLite: {Path(args.db).resolve()}")
            _print_reports(bundles)
            return 0
        if args.command == "refresh":
            if not Path(args.db).is_file():
                raise ValueError(f"数据库不存在: {args.db}")
            db = connect(args.db)
            try:
                total = rebuild_ratings(db)
                area_ids = parse_area_selection(args.areas) if args.areas else data_area_ids(db)
                bundles = _generate_reports(db, area_ids, args)
            finally:
                db.close()
            print(f"已重建排行榜: {total} 名玩家")
            _print_reports(bundles)
            return 0
        if args.command == "report":
            if not Path(args.db).is_file():
                raise ValueError(f"数据库不存在: {args.db}")
            db = connect(args.db)
            try:
                area_ids = parse_area_selection(args.areas) if args.areas else data_area_ids(db)
                bundles = _generate_reports(db, area_ids, args)
            finally:
                db.close()
            _print_reports(bundles)
            return 0
        if args.command == "areas":
            for area in AREAS:
                print(f"{area.id:>2}  {area.name:<6}  {area.network:<8}  {area.code}")
            return 0
        parser().print_help()
        return 0
    except (OSError, ValueError, RuntimeError) as exc:
        print(f"错误: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
