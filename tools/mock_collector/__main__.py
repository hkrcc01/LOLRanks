"""Mock 采集器命令行。"""

from __future__ import annotations

import argparse
import sys

from contracts.areas import parse_area_selection
from contracts.batch import write_batch

from .generator import generate_matches


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="lolhistory-mock", description="生成排行榜测试数据包")
    sub = parser.add_subparsers(dest="command")
    generate = sub.add_parser("generate")
    generate.add_argument("output", help="数据包输出目录")
    generate.add_argument("--areas", default="1,14,30")
    generate.add_argument("--matches", type=int, default=18, help="每区对局数")
    generate.add_argument("--queue-id", type=int, default=9999)
    generate.add_argument("--batch-id")
    args = parser.parse_args(argv)
    try:
        if args.command != "generate":
            parser.print_help()
            return 0
        matches = generate_matches(
            parse_area_selection(args.areas), args.matches, args.queue_id
        )
        ready, manifest, meta = write_batch(
            matches, args.output, source="mock", batch_id=args.batch_id
        )
        print(f"已生成 {meta.records} 场对局")
        print(f"数据: {ready.resolve()}")
        print(f"清单: {manifest.resolve()}")
        return 0
    except (OSError, ValueError) as exc:
        print(f"错误: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
