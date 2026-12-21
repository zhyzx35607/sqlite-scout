#!/usr/bin/env python3
"""用真实 CLI 验证字段值计数、占比、展示截断和数据库只读性。"""

from __future__ import annotations

import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile


ROOT = Path(__file__).resolve().parents[1]
TABLE = "客户 状态"
COLUMN = "状态 值"
EMPTY_TABLE = "空 数据表"
EXPECTED_ALL = [
    ('"正常"', "文本", "8", "40.00%"),
    ('"待复核"', "文本", "4", "20.00%"),
    ('"正产"', "文本", "3", "15.00%"),
    ("SQL NULL", "SQL NULL", "2", "10.00%"),
    ("''", "文本", "2", "10.00%"),
    ('"停用"', "文本", "1", "5.00%"),
]


def require(condition: bool, message: str) -> None:
    if not condition:
        raise AssertionError(message)


def create_database(path: Path) -> None:
    with sqlite3.connect(path) as connection:
        connection.execute(f'CREATE TABLE "{TABLE}" ("{COLUMN}" TEXT)')
        values = (
            ["正常"] * 8
            + ["待复核"] * 4
            + ["正产"] * 3
            + [None] * 2
            + [""] * 2
            + ["停用"]
        )
        connection.executemany(
            f'INSERT INTO "{TABLE}" ("{COLUMN}") VALUES (?)',
            [(value,) for value in values],
        )
        connection.execute(f'CREATE TABLE "{EMPTY_TABLE}" ("{COLUMN}" TEXT)')


def cli_environment() -> dict[str, str]:
    environment = os.environ.copy()
    source_path = str(ROOT / "src")
    environment["PYTHONPATH"] = os.pathsep.join(
        part for part in (source_path, environment.get("PYTHONPATH", "")) if part
    )
    return environment


def run_cli(database: Path, table: str, top: int) -> str:
    command = [
        sys.executable,
        "-m",
        "sqlite_scout",
        "value-counts",
        str(database),
        "--table",
        table,
        "--column",
        COLUMN,
        "--top",
        str(top),
    ]
    completed = subprocess.run(
        command,
        cwd=ROOT,
        env=cli_environment(),
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
        timeout=20,
    )
    if completed.returncode != 0:
        raise RuntimeError(
            f"value-counts CLI 执行失败（退出码 {completed.returncode}）：\n"
            f"{completed.stdout}{completed.stderr}"
        )
    return completed.stdout


def output_rows(stdout: str) -> list[tuple[str, str, str, str]]:
    rows = []
    for line in stdout.splitlines():
        cells = tuple(cell.strip() for cell in line.split("|"))
        if len(cells) == 4 and cells[2].isdigit() and cells[3].endswith("%"):
            rows.append(cells)
    return rows


def check_summary(stdout: str, total: int, shown: int, remaining: int) -> None:
    expected = f"总行数：{total}；已展示行数：{shown}；剩余未展示行数：{remaining}"
    require(expected in stdout, f"CLI 汇总行数不正确：缺少 {expected!r}\n{stdout}")
    require(shown + remaining == total, "脚本期望数据中的已展示行数与剩余行数不相加等于总行数")


def main() -> int:
    with tempfile.TemporaryDirectory(prefix="sqlite-scout-value-counts-") as temporary:
        database = Path(temporary) / "value-counts.sqlite"
        create_database(database)
        original_bytes = database.read_bytes()

        complete_output = run_cli(database, TABLE, top=10)
        require(f"表：{TABLE}，字段：{COLUMN}" in complete_output, "CLI 未正确显示含中文和空格的表名、字段名")
        require(output_rows(complete_output) == EXPECTED_ALL, f"完整值计数或占比不正确：{output_rows(complete_output)!r}")
        check_summary(complete_output, total=20, shown=20, remaining=0)

        limited_output = run_cli(database, TABLE, top=3)
        expected_limited = EXPECTED_ALL[:3]
        require(output_rows(limited_output) == expected_limited, f"--top 3 的输出不正确：{output_rows(limited_output)!r}")
        check_summary(limited_output, total=20, shown=15, remaining=5)

        empty_output = run_cli(database, EMPTY_TABLE, top=10)
        require(f"表：{EMPTY_TABLE}，字段：{COLUMN}" in empty_output, "CLI 未正确显示空表名和字段名")
        require("数据表为空" in empty_output and "（无数据）" in empty_output, "CLI 未清楚报告空表")
        require(output_rows(empty_output) == [], f"空表不应产生值计数行：{output_rows(empty_output)!r}")
        check_summary(empty_output, total=0, shown=0, remaining=0)

        require(database.read_bytes() == original_bytes, "value-counts CLI 修改了源数据库文件")

    print("SQLite 字段值计数 smoke 通过：正常/错别字、NULL/空字符串、精确占比、top 截断及空表均正确，源数据库未修改。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
