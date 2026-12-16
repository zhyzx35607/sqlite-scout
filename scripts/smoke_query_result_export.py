#!/usr/bin/env python3
"""用真实 CLI 和临时 SQLite 验证当前查询结果导出。"""

from __future__ import annotations

import csv
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile


ROOT = Path(__file__).resolve().parents[1]
SQL = 'SELECT "编号", "类别", "姓名", "备注" FROM "记录" WHERE "启用" = :启用 ORDER BY "编号"'
COLUMNS = ["编号", "类别", "姓名", "备注"]
INITIAL_ROWS = [
    [1, "重复", "林小雨", None],
    [2, "重复", "周宁", ""],
    [3, "独特", "陈青", "旧值"],
]
EMPTY_SQL = (
    'SELECT "姓名" AS "中文列名", "备注" FROM "记录" '
    'WHERE "启用" = :启用 AND 0'
)


def create_database(path: Path) -> None:
    with sqlite3.connect(path) as connection:
        connection.execute(
            'CREATE TABLE "记录" '
            '("编号" INTEGER, "类别" TEXT, "姓名" TEXT, "备注" TEXT, "启用" INTEGER)'
        )
        connection.executemany(
            'INSERT INTO "记录" VALUES (?, ?, ?, ?, 1)',
            [(row[0], row[1], row[2], row[3]) for row in INITIAL_ROWS],
        )
        connection.execute(
            'INSERT INTO "记录" VALUES (99, "停用", "不可见", "排除", 0)'
        )


def database_snapshot(path: Path) -> tuple[list[tuple], dict[str, list[tuple]], str]:
    with sqlite3.connect(path) as connection:
        schema = connection.execute(
            "SELECT type, name, tbl_name, sql FROM sqlite_master "
            "WHERE name NOT LIKE 'sqlite_%' ORDER BY type, name"
        ).fetchall()
        table_names = [
            row[0]
            for row in connection.execute(
                "SELECT name FROM sqlite_master "
                "WHERE type = 'table' AND name NOT LIKE 'sqlite_%' ORDER BY name"
            )
        ]
        data = {
            table_name: connection.execute(
                f'SELECT * FROM "{table_name.replace(chr(34), chr(34) * 2)}" ORDER BY rowid'
            ).fetchall()
            for table_name in table_names
        }
        integrity = connection.execute("PRAGMA integrity_check").fetchone()[0]
    return schema, data, integrity


def run_cli_export(
    database: Path,
    destination: Path,
    app_data: Path,
    output_format: str,
    sql: str,
    expected_row_count: int,
) -> None:
    environment = os.environ.copy()
    environment["SQLITE_SCOUT_DATA_DIR"] = str(app_data)
    source_path = str(ROOT / "src")
    existing_pythonpath = environment.get("PYTHONPATH")
    environment["PYTHONPATH"] = os.pathsep.join(
        part for part in (source_path, existing_pythonpath) if part
    )
    completed = subprocess.run(
        [
            sys.executable,
            "-m",
            "sqlite_scout",
            "query",
            str(database),
            sql,
            "--param",
            "启用=1",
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
    assert completed.returncode == 0, (
        f"{output_format.upper()} CLI 导出失败（退出码 {completed.returncode}）\n"
        f"stdout:\n{completed.stdout}\nstderr:\n{completed.stderr}"
    )
    expected_message = (
        f"已导出完整结果 {expected_row_count} 行到：{destination.resolve()}"
    )
    assert expected_message in completed.stdout, completed.stdout
    assert '查询参数：{"启用": 1}' in completed.stdout, completed.stdout
    assert destination.is_file(), f"未创建导出文件：{destination}"


def parse_csv(path: Path) -> list[list[str]]:
    with path.open(encoding="utf-8-sig", newline="") as handle:
        return list(csv.reader(handle))


def parse_json(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def expected_csv_rows(expected_rows: list[list[object]]) -> list[list[str]]:
    return [["" if value is None else str(value) for value in row] for row in expected_rows]


def validate_json(path: Path, expected_rows: list[list[object]]) -> dict:
    document = parse_json(path)
    assert document["columns"] == COLUMNS
    assert document["rows"] == expected_rows
    assert document["metadata"]["row_count"] == len(expected_rows)
    generated_at = datetime.fromisoformat(document["metadata"]["generated_at"])
    assert generated_at.tzinfo is not None and generated_at.utcoffset() is not None
    assert abs((datetime.now(timezone.utc) - generated_at).total_seconds()) < 5
    if len(expected_rows) >= 2:
        assert document["rows"][0][3] is None
        assert document["rows"][1][3] == ""
    return document


def check_exports(
    database: Path,
    root: Path,
    app_data: Path,
    expected_rows: list[list[object]],
    label: str,
) -> tuple[list[list[str]], dict]:
    csv_path = root / f"{label}.csv"
    json_path = root / f"{label}.json"
    run_cli_export(database, csv_path, app_data, "csv", SQL, len(expected_rows))
    run_cli_export(database, json_path, app_data, "json", SQL, len(expected_rows))

    csv_rows = parse_csv(csv_path)
    assert csv_rows == [COLUMNS, *expected_csv_rows(expected_rows)]
    assert len(csv_rows) - 1 == len(expected_rows)
    document = validate_json(json_path, expected_rows)
    return csv_rows, document


def check_empty_exports(database: Path, root: Path, app_data: Path, label: str) -> None:
    csv_path = root / f"{label}-empty.csv"
    json_path = root / f"{label}-empty.json"
    run_cli_export(database, csv_path, app_data, "csv", EMPTY_SQL, 0)
    run_cli_export(database, json_path, app_data, "json", EMPTY_SQL, 0)

    assert parse_csv(csv_path) == [["中文列名", "备注"]]
    document = parse_json(json_path)
    assert document["columns"] == ["中文列名", "备注"]
    assert document["rows"] == []
    assert document["metadata"]["row_count"] == 0
    generated_at = datetime.fromisoformat(document["metadata"]["generated_at"])
    assert generated_at.tzinfo is not None and generated_at.utcoffset() is not None


def check_web_downloads() -> None:
    environment = os.environ.copy()
    source_path = str(ROOT / "src")
    existing_pythonpath = environment.get("PYTHONPATH")
    environment["PYTHONPATH"] = os.pathsep.join(
        part for part in (source_path, existing_pythonpath) if part
    )
    environment.setdefault("PLAYWRIGHT_BROWSERS_PATH", "/root/.cache/ms-playwright")
    completed = subprocess.run(
        [sys.executable, str(ROOT / "scripts" / "smoke_query_export_browser.py")],
        cwd=ROOT,
        env=environment,
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
    )
    assert completed.returncode == 0, (
        "网页 CSV/JSON 导出失败\n"
        f"stdout:\n{completed.stdout}\nstderr:\n{completed.stderr}"
    )
    print(completed.stdout.strip())


def main() -> int:
    with tempfile.TemporaryDirectory(prefix="sqlite-scout-query-result-export-") as temporary:
        root = Path(temporary)
        database = root / "测试数据库.sqlite"
        app_data = root / "app-data"
        app_data.mkdir()
        create_database(database)
        original_snapshot = database_snapshot(database)

        check_exports(database, root, app_data, INITIAL_ROWS, "query-result")
        check_empty_exports(database, root, app_data, "query-result")

        assert database_snapshot(database) == original_snapshot, "CLI 导出改变了数据库结构或业务数据"

        check_web_downloads()

    print("通过：CLI 与网页真实入口均导出并回读 CSV/JSON，空结果正确，源数据库结构和业务数据未变。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
