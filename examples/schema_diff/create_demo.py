#!/usr/bin/env python3
"""生成仅含表结构的迁移前后 SQLite 示例数据库。"""

from __future__ import annotations

import argparse
import sqlite3
from pathlib import Path


EXAMPLE_DIR = Path(__file__).resolve().parent


def create_demo(output_dir: Path) -> tuple[Path, Path]:
    output_dir.mkdir(parents=True, exist_ok=True)
    before = output_dir / "before.db"
    after = output_dir / "after.db"
    for path, schema_file in (
        (before, "before.sql"),
        (after, "after.sql"),
    ):
        path.unlink(missing_ok=True)
        with sqlite3.connect(path) as connection:
            connection.executescript((EXAMPLE_DIR / schema_file).read_text(encoding="utf-8"))
    return before, after


def main() -> int:
    parser = argparse.ArgumentParser(description="生成仅含表结构的 SQLite 迁移前后示例文件")
    parser.add_argument(
        "output_dir",
        nargs="?",
        type=Path,
        default=EXAMPLE_DIR,
        help="生成 before.db 和 after.db 的目录（默认 examples/schema_diff）",
    )
    args = parser.parse_args()
    before, after = create_demo(args.output_dir)
    print(f"迁移前：{before}")
    print(f"迁移后：{after}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
