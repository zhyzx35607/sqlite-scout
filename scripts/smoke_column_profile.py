#!/usr/bin/env python3
"""通过真实 CLI 验证 SQLite 字段分析及只读行为。"""

from __future__ import annotations

import hashlib
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile


ROOT = Path(__file__).resolve().parents[1]


def require(condition: bool, message: str) -> None:
    if not condition:
        raise AssertionError(message)


def create_database(path: Path) -> None:
    with sqlite3.connect(path) as connection:
        connection.execute('CREATE TABLE "profile_values" ("value", "category")')
        connection.executemany(
            'INSERT INTO "profile_values" VALUES (?, ?)',
            [
                (None, "north"),
                ("", "north"),
                (0, "north"),
                ("beta", "south"),
                ("alpha", "south"),
                ("beta", "south"),
                ("alpha", "south"),
                ("alpha", "south"),
            ],
        )
        connection.execute('CREATE TABLE "empty_profile" ("value")')


def database_digest(path: Path) -> bytes:
    return hashlib.sha256(path.read_bytes()).digest()


def database_snapshot(path: Path) -> tuple[list[tuple[object, ...]], dict[str, list[tuple[object, ...]]]]:
    with sqlite3.connect(path) as connection:
        schema = connection.execute(
            "SELECT type, name, tbl_name, sql FROM sqlite_master "
            "WHERE type IN ('table', 'index', 'view', 'trigger') ORDER BY type, name"
        ).fetchall()
        contents = {}
        for table in ("profile_values", "empty_profile"):
            columns = [
                str(column[1])
                for column in connection.execute(f'PRAGMA table_info("{table}")').fetchall()
            ]
            expressions = ["rowid"]
            for column in columns:
                quoted_column = '"' + column.replace('"', '""') + '"'
                expressions.extend((f"typeof({quoted_column})", quoted_column))
            contents[table] = connection.execute(
                f'SELECT {", ".join(expressions)} FROM "{table}" ORDER BY rowid'
            ).fetchall()
    return schema, contents


def cli_environment() -> dict[str, str]:
    environment = os.environ.copy()
    source_path = str(ROOT / "src")
    environment["PYTHONPATH"] = os.pathsep.join(
        part for part in (source_path, environment.get("PYTHONPATH", "")) if part
    )
    environment["PYTHONDONTWRITEBYTECODE"] = "1"
    return environment


def run_cli_result(*arguments: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-m", "sqlite_scout", *arguments],
        cwd=ROOT,
        env=cli_environment(),
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
        timeout=20,
    )


def run_cli(*arguments: str) -> str:
    completed = run_cli_result(*arguments)
    if completed.returncode != 0:
        raise RuntimeError(
            f"column-profile CLI 执行失败（退出码 {completed.returncode}）：\n"
            f"{completed.stdout}{completed.stderr}"
        )
    return completed.stdout


def profile_rows(stdout: str) -> list[list[str]]:
    return [
        [cell.strip() for cell in line.split("|")]
        for line in stdout.splitlines()
        if "|" in line and line.split("|", 1)[0].strip() != "字段"
    ]


def require_database_unchanged(
    database: Path,
    original_digest: bytes,
    original_snapshot: tuple[list[tuple[object, ...]], dict[str, list[tuple[object, ...]]]],
) -> None:
    require(database_snapshot(database) == original_snapshot, "字段分析 CLI 修改了源数据库结构或内容")
    require(database_digest(database) == original_digest, "字段分析 CLI 修改了源数据库结构或内容")


def check_profile(
    database: Path,
    original_digest: bytes,
    original_snapshot: tuple[list[tuple[object, ...]], dict[str, list[tuple[object, ...]]]],
) -> None:
    stdout = run_cli("column-profile", str(database), "--table", "profile_values")
    require_database_unchanged(database, original_digest, original_snapshot)
    require("表：profile_values，总行数：8" in stdout, f"行数不正确：{stdout}")
    require("全表精确统计（共 8 行）" in stdout, f"统计范围说明不正确：{stdout}")
    require("空值数（NULL）" in stdout, f"空值统计未明确标注 SQL NULL：{stdout}")
    rows = profile_rows(stdout)
    require([row[0] for row in rows] == ["value", "category"], f"默认未分析全部字段：{stdout}")
    cells = rows[0]
    require(len(cells) == 5, f"字段统计列数不正确：{cells!r}")
    require(cells[1] == "7", f"非空数不正确：{cells!r}")
    require(cells[2] == "1", f"空值数不正确：{cells!r}")
    require(cells[3] == "12.50%", f"空值比例不正确：{cells!r}")
    require(
        cells[4].split("、") == [
            '文本 "alpha"（3 次）',
            '文本 "beta"（2 次）',
            "整数 0（1 次）",
            "''（空字符串，1 次）",
        ],
        f"常见值计数、类型区分或排序不正确：{cells[4]!r}",
    )
    require("0.00%" not in cells[4], f"常见值中错误显示了空值：{cells[4]!r}")
    selected = run_cli(
        "column-profile", str(database), "--table", "profile_values",
        "--column", "value", "--top", "1",
    )
    require_database_unchanged(database, original_digest, original_snapshot)
    selected_rows = profile_rows(selected)
    require(len(selected_rows) == 1, f"--column 未限制输出字段：{selected}")
    selected_cells = selected_rows[0]
    require(selected_cells[0] == "value", f"指定字段不正确：{selected_cells!r}")
    require(selected_cells[1:4] == cells[1:4], f"--top 改变了全表统计：{selected_cells!r}")
    require(
        selected_cells[4] == '文本 "alpha"（3 次）',
        f"--top 未限制常见值展示：{selected_cells!r}",
    )
    repeated = run_cli(
        "column-profile", str(database), "--table", "profile_values",
        "--column", "category", "--column", "value", "--top", "2",
    )
    require_database_unchanged(database, original_digest, original_snapshot)
    require(
        profile_rows(repeated) == [
            ["category", "8", "0", "0.00%", '文本 "south"（5 次）、文本 "north"（3 次）'],
            ["value", "7", "1", "12.50%", '文本 "alpha"（3 次）、文本 "beta"（2 次）'],
        ],
        f"重复 --column 的字段顺序或 --top 截断排序不正确：{repeated}",
    )
    require("全表精确统计（共 8 行）" in repeated, f"--top 改变了统计范围：{repeated}")
    print("字段分析通过：8 行、7 个非空值、1 个空值，常见值按频次排序。")


def check_empty_table(
    database: Path,
    original_digest: bytes,
    original_snapshot: tuple[list[tuple[object, ...]], dict[str, list[tuple[object, ...]]]],
) -> None:
    stdout = run_cli("column-profile", str(database), "--table", "empty_profile")
    require_database_unchanged(database, original_digest, original_snapshot)
    require("表：empty_profile，总行数：0" in stdout, f"空表中文提示不正确：{stdout}")
    require("空值比例" in stdout and "0.00%" in stdout, f"空表缺少中文统计信息：{stdout}")
    rows = profile_rows(stdout)
    require(len(rows) == 1 and rows[0][0] == "value", f"空表字段统计行不完整：{stdout}")
    cells = rows[0]
    require(cells[1:4] == ["0", "0", "0.00%"], f"空表统计不正确：{cells!r}")
    print("空表场景通过：CLI 以中文报告 0 行及零空值比例。")


def check_help(
    database: Path,
    original_digest: bytes,
    original_snapshot: tuple[list[tuple[object, ...]], dict[str, list[tuple[object, ...]]]],
) -> None:
    stdout = run_cli("column-profile", "--help")
    require_database_unchanged(database, original_digest, original_snapshot)
    require("用法：" in stdout and "column-profile" in stdout, f"命令帮助不完整：{stdout}")
    require(
        all(argument in stdout for argument in ("--table", "--column", "--top", "数据库")),
        f"命令帮助缺少参数说明：{stdout}",
    )
    print("帮助场景通过：column-profile --help 展示命令参数。")


def check_missing_table(
    database: Path,
    original_digest: bytes,
    original_snapshot: tuple[list[tuple[object, ...]], dict[str, list[tuple[object, ...]]]],
) -> None:
    completed = run_cli_result("column-profile", str(database), "--table", "missing_profile")
    require(completed.returncode != 0, "不存在的数据表未返回错误退出码")
    output = completed.stdout + completed.stderr
    require(
        "错误：找不到数据表：missing_profile" in output,
        f"缺失数据表错误信息不正确：{output}",
    )
    require_database_unchanged(database, original_digest, original_snapshot)
    print("缺失表场景通过：CLI 返回中文错误且不修改源数据库。")


def check_invalid_arguments(
    database: Path,
    original_digest: bytes,
    original_snapshot: tuple[list[tuple[object, ...]], dict[str, list[tuple[object, ...]]]],
) -> None:
    cases = [
        (("--column", "missing_value"), "找不到字段：missing_value（数据表：profile_values）"),
        (("--top", "0"), "top 必须是正整数"),
        (("--top", "-1"), "top 必须是正整数"),
        (("--top", "invalid"), "argument --top: invalid int value: 'invalid'"),
    ]
    for arguments, expected_error in cases:
        completed = run_cli_result("column-profile", str(database), "--table", "profile_values", *arguments)
        require_database_unchanged(database, original_digest, original_snapshot)
        require(completed.returncode != 0, f"非法参数未返回错误退出码：{arguments!r}")
        output = completed.stdout + completed.stderr
        require("错误：" in output and expected_error in output, f"非法参数错误信息不正确：{output}")
    print("非法参数场景通过：不存在字段及非正整数、非整数 --top 均返回错误。")


def main() -> int:
    with tempfile.TemporaryDirectory(prefix="sqlite-scout-column-profile-") as temporary:
        database = Path(temporary) / "column-profile.sqlite"
        create_database(database)
        original_digest = database_digest(database)
        original_snapshot = database_snapshot(database)
        check_profile(database, original_digest, original_snapshot)
        check_empty_table(database, original_digest, original_snapshot)
        check_help(database, original_digest, original_snapshot)
        check_missing_table(database, original_digest, original_snapshot)
        check_invalid_arguments(database, original_digest, original_snapshot)

    print("SQLite Scout 字段分析命令冒烟测试通过。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
