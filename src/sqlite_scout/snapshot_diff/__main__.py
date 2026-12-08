"""``python -m sqlite_scout.snapshot_diff`` 命令入口。"""
from __future__ import annotations

import sys
from typing import Sequence

from ..cli import ChineseArgumentParser
from . import SnapshotDiffError, compare_databases, format_summary, write_csv, write_html


def build_parser() -> ChineseArgumentParser:
    parser = ChineseArgumentParser(
        prog="python -m sqlite_scout.snapshot_diff",
        description="只读比较两个 SQLite 文件的表结构与记录变化",
    )
    parser.add_argument("before", metavar="变化前数据库", help="变化前的数据库文件")
    parser.add_argument("after", metavar="变化后数据库", help="变化后的数据库文件")
    parser.add_argument("--csv", metavar="文件", help="导出逐字段前后值 CSV（UTF-8）")
    parser.add_argument("--html", metavar="文件", help="导出可离线查看的 HTML 报告")
    parser.add_argument("--table", metavar="表", action="append", help="只比较指定表；可重复使用")
    parser.add_argument(
        "--key",
        action="append",
        metavar="表=字段[,字段...]",
        help="为表指定唯一关联字段（可为复合键）；可重复使用",
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        result = compare_databases(args.before, args.after, tables=args.table, key_specs=args.key)
        print(format_summary(result))
        if args.csv:
            path = write_csv(result, args.csv)
            print(f"\n已导出差异 CSV：{path}")
        if args.html:
            path = write_html(result, args.html)
            print(f"\n已导出离线 HTML 报告：{path}")
        return 0
    except (SnapshotDiffError, OSError) as exc:
        print(f"错误：{exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
