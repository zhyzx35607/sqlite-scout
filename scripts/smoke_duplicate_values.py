#!/usr/bin/env python3
"""通过真实 duplicate-values CLI 检查重复值、样例记录和 CSV 导出。"""

from __future__ import annotations

import csv
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile


ROOT = Path(__file__).resolve().parents[1]


def create_database(path: Path) -> None:
    with sqlite3.connect(path) as connection:
        connection.execute('CREATE TABLE "duplicate_text" ("value" TEXT, "id" INTEGER)')
        connection.executemany(
            'INSERT INTO "duplicate_text" VALUES (?, ?)',
            [
                ("same", 1),
                ("same", 2),
                ("other", 3),
                ("same", 4),
                ("other", 5),
                ("single", 6),
                (None, 7),
                (None, 8),
            ],
        )
        connection.execute('CREATE TABLE "unique_text" ("value" TEXT)')
        connection.executemany(
            'INSERT INTO "unique_text" VALUES (?)', [("alpha",), ("beta",), ("gamma",)]
        )
        connection.execute('CREATE TABLE "empty_text" ("value" TEXT, "amount" INTEGER)')


def require(condition: bool, message: str) -> None:
    if not condition:
        raise AssertionError(message)


def cli_environment() -> dict[str, str]:
    environment = os.environ.copy()
    source_path = str(ROOT / "src")
    environment["PYTHONPATH"] = os.pathsep.join(
        part for part in (source_path, environment.get("PYTHONPATH", "")) if part
    )
    return environment


def run_cli_duplicate_values(
    database: Path,
    table: str,
    csv_path: Path | None = None,
    sample_limit: int | None = None,
) -> tuple[str, list[dict[str, str]]]:
    command = [
        sys.executable,
        "-m",
        "sqlite_scout",
        "duplicate-values",
        str(database),
        "--table",
        table,
        "--column",
        "value",
    ]
    if sample_limit is not None:
        command.extend(["--sample-limit", str(sample_limit)])
    if csv_path is not None:
        command.extend(["--csv", str(csv_path)])

    completed = subprocess.run(
        command,
        cwd=ROOT,
        env=cli_environment(),
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
    )
    if completed.returncode != 0:
        raise RuntimeError(
            f"duplicate-values CLI 执行失败（退出码 {completed.returncode}）：\n"
            f"{completed.stdout}{completed.stderr}"
        )

    rows: list[dict[str, str]] = []
    if csv_path is not None:
        require(csv_path.is_file(), f"duplicate-values CLI 未生成 CSV：{csv_path}")
        with csv_path.open(encoding="utf-8-sig", newline="") as handle:
            rows = list(csv.DictReader(handle))
    return completed.stdout, rows


def check_duplicate_text(database: Path, scratch: Path) -> None:
    original_database = database.read_bytes()
    stdout, rows = run_cli_duplicate_values(
        database,
        "duplicate_text",
        scratch / "duplicate-text.csv",
        sample_limit=1,
    )
    require(database.read_bytes() == original_database, "重复值 CLI 修改了源数据库")
    require("表：duplicate_text，字段：value" in stdout, f"CLI 未报告表和字段：{stdout}")
    require("same" in stdout and "NULL" in stdout, f"CLI 未显示重复值：{stdout}")

    expected_counts = {"same": "3", "NULL": "2", "other": "2"}
    actual_counts = {row["重复值"]: row["出现次数"] for row in rows}
    require(actual_counts == expected_counts, f"重复值 CSV 计数不正确：{rows!r}")
    require(len(rows) == 3, f"重复值 CSV 行数不正确：{rows!r}")
    for row in rows:
        samples = json.loads(row["记录样例"])
        require(len(samples) == 1, f"样例数量未遵守 --sample-limit：{row!r}")
        require("value" in samples[0] and "id" in samples[0], f"样例字段不完整：{row!r}")
    print("重复值场景通过：same=3、other=2、NULL=2，样例和 CSV 正确。")


def check_unique_text(database: Path) -> None:
    stdout, rows = run_cli_duplicate_values(database, "unique_text")
    require(not rows, f"非重复值命令不应生成 CSV 行：{rows!r}")
    require("没有重复值。" in stdout, f"非重复值场景未给出提示：{stdout}")
    print("非重复值场景通过：CLI 正确报告没有重复值。")


def check_empty_table(database: Path) -> None:
    stdout, rows = run_cli_duplicate_values(database, "empty_text")
    require(not rows, f"空表命令不应生成 CSV 行：{rows!r}")
    require("表为空，没有重复值。" in stdout, f"空表场景未给出提示：{stdout}")
    print("空表场景通过：CLI 正确报告表为空。")


def main() -> int:
    with tempfile.TemporaryDirectory(prefix="sqlite-scout-duplicate-values-") as temporary:
        scratch = Path(temporary)
        database = scratch / "duplicate-values.sqlite"
        create_database(database)
        check_duplicate_text(database, scratch)
        check_unique_text(database)
        check_empty_table(database)

    print("SQLite Scout duplicate-values CLI smoke test 通过。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
