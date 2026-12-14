#!/usr/bin/env python3
"""通过真实 CLI 验证临时 SQLite 查询的 CSV 和 JSON 导出。"""

from __future__ import annotations

import csv
import json
import os
from datetime import datetime, timezone
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile


ROOT = Path(__file__).resolve().parents[1]
SQL = 'SELECT "编号", "姓名", "备注" FROM "同事" WHERE "编号" <= :上限 ORDER BY "编号"'
COLUMNS = ["编号", "姓名", "备注"]
EXPECTED_ROWS = [
    [1, "林小雨", None],
    [2, "周宁", ""],
    [3, "张青", "带逗号, 换行\n继续"],
]


def create_database(path: Path) -> None:
    with sqlite3.connect(path) as connection:
        connection.execute('CREATE TABLE "同事" ("编号" INTEGER, "姓名" TEXT, "备注" TEXT)')
        connection.executemany(
            'INSERT INTO "同事" VALUES (?, ?, ?)',
            EXPECTED_ROWS,
        )


def export(database: Path, destination: Path, output_format: str, data_dir: Path) -> str:
    environment = os.environ.copy()
    source_path = str(ROOT / "src")
    if environment.get("PYTHONPATH"):
        source_path = os.pathsep.join((source_path, environment["PYTHONPATH"]))
    environment["PYTHONPATH"] = source_path
    environment["SQLITE_SCOUT_DATA_DIR"] = str(data_dir)
    completed = subprocess.run(
        [
            sys.executable,
            "-m",
            "sqlite_scout",
            "query",
            str(database),
            SQL,
            "--param",
            "上限=3",
            "--export",
            str(destination),
            "--format",
            output_format,
        ],
        cwd=ROOT,
        env=environment,
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
    )
    if completed.returncode != 0:
        raise RuntimeError(
            f"CLI {output_format.upper()} 导出失败（退出码 {completed.returncode}）:\n"
            f"{completed.stdout}{completed.stderr}"
        )
    expected_status = f"已导出完整结果 {len(EXPECTED_ROWS)} 行到：{destination.resolve()}"
    if expected_status not in completed.stdout:
        raise AssertionError(f"CLI 未报告预期记录数：{expected_status!r}\n{completed.stdout}")
    if not destination.is_file():
        raise AssertionError(f"CLI 未生成导出文件：{destination}")
    return completed.stdout


def check_csv(path: Path) -> None:
    with path.open(encoding="utf-8-sig", newline="") as handle:
        actual = list(csv.reader(handle))
    expected_records = [
        ["" if value is None else str(value) for value in row]
        for row in EXPECTED_ROWS
    ]
    expected = [COLUMNS, *expected_records]
    if actual != expected:
        raise AssertionError(f"CSV 列名或记录值不匹配：\n预期：{expected!r}\n实际：{actual!r}")
    if len(actual) - 1 != len(EXPECTED_ROWS):
        raise AssertionError(f"CSV 记录数不匹配：预期 {len(EXPECTED_ROWS)}，实际 {len(actual) - 1}")


def check_json(path: Path) -> None:
    actual = json.loads(path.read_text(encoding="utf-8"))
    if actual.get("columns") != COLUMNS or actual.get("rows") != EXPECTED_ROWS:
        expected = {"columns": COLUMNS, "rows": EXPECTED_ROWS}
        raise AssertionError(f"JSON 列名或记录值不匹配：\n预期：{expected!r}\n实际：{actual!r}")
    if len(actual["rows"]) != len(EXPECTED_ROWS):
        raise AssertionError(
            f"JSON 记录数不匹配：预期 {len(EXPECTED_ROWS)}，实际 {len(actual['rows'])}"
        )
    metadata = actual.get("metadata", {})
    if metadata.get("row_count") != len(EXPECTED_ROWS):
        raise AssertionError(f"JSON 元信息行数不匹配：{metadata!r}")
    generated_at = datetime.fromisoformat(metadata["generated_at"])
    if generated_at.tzinfo is None or generated_at.utcoffset() != timezone.utc.utcoffset(generated_at):
        raise AssertionError(f"JSON 生成时间不是 UTC：{metadata['generated_at']!r}")


def main() -> int:
    with tempfile.TemporaryDirectory(prefix="sqlite-scout-query-export-") as temporary:
        scratch = Path(temporary)
        database = scratch / "测试数据库.sqlite"
        create_database(database)

        for output_format, suffix, checker in (
            ("csv", ".csv", check_csv),
            ("json", ".json", check_json),
        ):
            destination = scratch / f"查询结果{suffix}"
            export(database, destination, output_format, scratch / "app-data")
            checker(destination)
            print(f"CLI {output_format.upper()} 导出通过：{len(EXPECTED_ROWS)} 条记录，列：{', '.join(COLUMNS)}")

    print("SQLite 查询 CSV/JSON smoke test 通过。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
