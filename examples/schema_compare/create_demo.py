#!/usr/bin/env python3
"""创建迁移前后两个真实 SQLite 文件，供结构比较和网页冒烟使用。"""

from __future__ import annotations

import argparse
import shutil
import sqlite3
from pathlib import Path


EXAMPLE_DIR = Path(__file__).resolve().parent


def create_demo(output_dir: Path) -> tuple[Path, Path]:
    output_dir.mkdir(parents=True, exist_ok=True)
    before = output_dir / "before.sqlite"
    after = output_dir / "after.sqlite"
    for path in (before, after):
        path.unlink(missing_ok=True)

    with sqlite3.connect(before) as connection:
        connection.executescript((EXAMPLE_DIR / "schema_before.sql").read_text(encoding="utf-8"))
    shutil.copy2(before, after)
    with sqlite3.connect(after) as connection:
        connection.executescript((EXAMPLE_DIR / "migration.sql").read_text(encoding="utf-8"))
    return before, after


def main() -> int:
    parser = argparse.ArgumentParser(description="生成结构迁移前后 SQLite 示例文件")
    parser.add_argument("output_dir", type=Path, help="生成 before.sqlite 和 after.sqlite 的目录")
    args = parser.parse_args()
    before, after = create_demo(args.output_dir)
    print(f"迁移前：{before}")
    print(f"迁移后：{after}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
