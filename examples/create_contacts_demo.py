#!/usr/bin/env python3
"""生成联系人行数据比较示例所用的两份 SQLite 快照。"""

from __future__ import annotations

import argparse
import sqlite3
from pathlib import Path


BEFORE_ROWS = [
    (1, "联系对象甲", "正常", "来自旧通讯录"),
    (2, "联系对象乙", "待确认", "该记录会被删除"),
    (3, "联系对象丙", "正常", "保持不变"),
]

AFTER_ROWS = [
    (1, "联系对象甲", "已核验", "补充了核验状态"),
    (3, "联系对象丙", "正常", "保持不变"),
    (4, "联系对象丁", "待审核", "升级后新增"),
]


def create_database(path: Path, rows: list[tuple[object, ...]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.unlink(missing_ok=True)
    with sqlite3.connect(path) as connection:
        connection.execute(
            """CREATE TABLE contacts (
                id INTEGER PRIMARY KEY,
                display_name TEXT NOT NULL,
                status TEXT,
                note TEXT
            )"""
        )
        connection.executemany("INSERT INTO contacts VALUES (?, ?, ?, ?)", rows)


def main() -> int:
    parser = argparse.ArgumentParser(description="生成联系人行数据比较用的两份 SQLite 示例快照")
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=Path(__file__).resolve().parent,
        help="快照输出目录（默认：examples 目录）",
    )
    output_dir = parser.parse_args().output_dir.expanduser().resolve()
    before = output_dir / "before.db"
    after = output_dir / "after.db"
    create_database(before, BEFORE_ROWS)
    create_database(after, AFTER_ROWS)
    print(f"已生成联系人快照：\n  对比前：{before}\n  对比后：{after}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
