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
EMPTY_ROWS: list[list[object]] = []


def create_database(path: Path) -> None:
    with sqlite3.connect(path) as connection:
        connection.execute('CREATE TABLE "同事" ("编号" INTEGER, "姓名" TEXT, "备注" TEXT)')
        connection.executemany(
            'INSERT INTO "同事" VALUES (?, ?, ?)',
            EXPECTED_ROWS,
        )


def export(
    database: Path,
    destination: Path,
    output_format: str,
    data_dir: Path,
    upper_bound: int,
    expected_rows: list[list[object]],
    include_header: bool | None = None,
) -> str:
    environment = os.environ.copy()
    source_path = str(ROOT / "src")
    if environment.get("PYTHONPATH"):
        source_path = os.pathsep.join((source_path, environment["PYTHONPATH"]))
    environment["PYTHONPATH"] = source_path
    environment["SQLITE_SCOUT_DATA_DIR"] = str(data_dir)
    command = [
        sys.executable,
        "-m",
        "sqlite_scout",
        "query",
        str(database),
        SQL,
        "--param",
        f"上限={upper_bound}",
        "--export",
        str(destination),
        "--format",
        output_format,
    ]
    if include_header is not None:
        command.append("--header" if include_header else "--no-header")
    completed = subprocess.run(
        command,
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
    expected_status = f"已导出完整结果 {len(expected_rows)} 行到：{destination.resolve()}"
    if expected_status not in completed.stdout:
        raise AssertionError(f"CLI 未报告预期记录数：{expected_status!r}\n{completed.stdout}")
    if not destination.is_file():
        raise AssertionError(f"CLI 未生成导出文件：{destination}")
    return completed.stdout


def check_csv(
    path: Path, expected_rows: list[list[object]], include_header: bool = True
) -> None:
    with path.open(encoding="utf-8-sig", newline="") as handle:
        actual = list(csv.reader(handle))
    expected_records = [
        ["" if value is None else str(value) for value in row]
        for row in expected_rows
    ]
    expected = [COLUMNS, *expected_records] if include_header else expected_records
    if actual != expected:
        raise AssertionError(f"CSV 列名或记录值不匹配：\n预期：{expected!r}\n实际：{actual!r}")


def check_json(path: Path, expected_rows: list[list[object]]) -> None:
    actual = json.loads(path.read_text(encoding="utf-8"))
    if actual.get("columns") != COLUMNS or actual.get("rows") != expected_rows:
        expected = {"columns": COLUMNS, "rows": expected_rows}
        raise AssertionError(f"JSON 列名或记录值不匹配：\n预期：{expected!r}\n实际：{actual!r}")
    if len(actual["rows"]) != len(expected_rows):
        raise AssertionError(
            f"JSON 记录数不匹配：预期 {len(expected_rows)}，实际 {len(actual['rows'])}"
        )
    metadata = actual.get("metadata", {})
    if metadata.get("row_count") != len(expected_rows):
        raise AssertionError(f"JSON 元信息行数不匹配：{metadata!r}")
    generated_at = datetime.fromisoformat(metadata["generated_at"])
    if generated_at.tzinfo is None or generated_at.utcoffset() != timezone.utc.utcoffset(generated_at):
        raise AssertionError(f"JSON 生成时间不是 UTC：{metadata['generated_at']!r}")


def main() -> int:
    with tempfile.TemporaryDirectory(prefix="sqlite-scout-query-export-") as temporary:
        scratch = Path(temporary)
        database = scratch / "测试数据库.sqlite"
        create_database(database)

        for label, upper_bound, expected_rows in (
            ("查询结果", 3, EXPECTED_ROWS),
            ("空查询结果", 0, EMPTY_ROWS),
        ):
            for output_format, suffix, include_header in (
                ("csv", ".csv", None),
                ("json", ".json", None),
                ("csv", "-带表头.csv", True),
                ("csv", "-无表头.csv", False),
            ):
                destination = scratch / f"{label}{suffix}"
                export(
                    database,
                    destination,
                    output_format,
                    scratch / "app-data",
                    upper_bound,
                    expected_rows,
                    include_header,
                )
                if output_format == "csv":
                    check_csv(destination, expected_rows, include_header is not False)
                else:
                    check_json(destination, expected_rows)
                print(
                    f"CLI {output_format.upper()} 导出通过：{len(expected_rows)} 条记录，"
                    f"文件：{destination.name}"
                )

    print("SQLite 查询 CSV/JSON smoke test 通过。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
