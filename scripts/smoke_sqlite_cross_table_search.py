#!/usr/bin/env python3
"""Verify installed cross-table text search against an isolated demo database."""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import re
import shlex
import shutil
import sqlite3
import subprocess
import sys
import tempfile


ROOT = Path(__file__).resolve().parents[1]
DEMO_SCRIPT = ROOT / "examples" / "cross_table_search" / "create_demo.py"
SPECIAL_CHARACTERS = frozenset("%_\\'\"")


def require(condition: bool, message: str) -> None:
    if not condition:
        raise AssertionError(message)


def quote_identifier(identifier: str) -> str:
    return '"' + identifier.replace('"', '""') + '"'


def database_state(database: Path) -> tuple[tuple[tuple[object, ...], ...], tuple[tuple[str, tuple[tuple[object, ...], ...]], ...]]:
    uri = f"file:{database.as_posix()}?mode=ro"
    with sqlite3.connect(uri, uri=True) as connection:
        schema = tuple(
            connection.execute(
                "SELECT type, name, tbl_name, sql FROM sqlite_schema ORDER BY type, name"
            ).fetchall()
        )
        table_names = [
            row[0]
            for row in connection.execute(
                "SELECT name FROM sqlite_schema WHERE type = 'table' "
                "AND name NOT LIKE 'sqlite_%' ORDER BY name"
            )
        ]
        contents = []
        for table_name in table_names:
            rows = connection.execute(
                f"SELECT * FROM {quote_identifier(table_name)}"
            ).fetchall()
            contents.append((table_name, tuple(sorted(rows, key=repr))))
    return schema, tuple(contents)


def source_digest(database: Path) -> bytes:
    return hashlib.sha256(database.read_bytes()).digest()


def read_demo_rows(database: Path) -> dict[str, list[dict[str, object]]]:
    uri = f"file:{database.as_posix()}?mode=ro"
    result: dict[str, list[dict[str, object]]] = {}
    with sqlite3.connect(uri, uri=True) as connection:
        connection.row_factory = sqlite3.Row
        table_names = [
            row[0]
            for row in connection.execute(
                "SELECT name FROM sqlite_schema WHERE type = 'table' "
                "AND name NOT LIKE 'sqlite_%' ORDER BY name"
            )
        ]
        for table_name in table_names:
            result[table_name] = [
                dict(row)
                for row in connection.execute(
                    f"SELECT * FROM {quote_identifier(table_name)}"
                )
            ]
    return result


def primary_key_columns(database: Path, table_name: str) -> tuple[str, ...]:
    uri = f"file:{database.as_posix()}?mode=ro"
    with sqlite3.connect(uri, uri=True) as connection:
        columns = connection.execute(
            f"PRAGMA table_info({quote_identifier(table_name)})"
        ).fetchall()
    return tuple(row[1] for row in sorted(columns, key=lambda row: row[5]) if row[5])


def chinese_substrings(text: str, maximum_length: int = 8) -> set[str]:
    candidates = set()
    for start in range(len(text)):
        for end in range(start + 1, min(len(text), start + maximum_length) + 1):
            candidate = text[start:end]
            if any("\u3400" <= character <= "\u9fff" for character in candidate):
                candidates.add(candidate)
    return candidates


def find_cross_table_keyword(
    rows_by_table: dict[str, list[dict[str, object]]],
) -> tuple[str, set[str], int]:
    matches: dict[str, set[tuple[str, int]]] = {}
    for table_name, rows in rows_by_table.items():
        for row_index, row in enumerate(rows):
            text_values = [value for value in row.values() if isinstance(value, str)]
            for text in text_values:
                for candidate in chinese_substrings(text):
                    matches.setdefault(candidate, set()).add((table_name, row_index))

    candidates = [
        (keyword, hits)
        for keyword, hits in matches.items()
        if len({table for table, _ in hits}) >= 2 and len(hits) >= 2
    ]
    require(candidates, "演示数据库没有能跨多张表命中的中文关键词。")
    keyword, hits = max(
        candidates,
        key=lambda item: (len({table for table, _ in item[1]}), len(item[1]), len(item[0]), item[0]),
    )
    return keyword, {table for table, _ in hits}, len(hits)


def find_composite_key_search(
    database: Path, rows_by_table: dict[str, list[dict[str, object]]]
) -> tuple[str, str, tuple[str, ...], tuple[object, ...]]:
    all_text = [
        (table_name, row_index, value)
        for table_name, rows in rows_by_table.items()
        for row_index, row in enumerate(rows)
        for value in row.values()
        if isinstance(value, str)
    ]
    composite_tables = [
        table_name
        for table_name in rows_by_table
        if len(primary_key_columns(database, table_name)) > 1
    ]
    require(composite_tables, "演示数据库没有复合主键表，无法验证记录定位信息。")

    options = []
    for table_name in composite_tables:
        key_columns = primary_key_columns(database, table_name)
        for row_index, row in enumerate(rows_by_table[table_name]):
            key_values = tuple(row[column] for column in key_columns)
            for value in row.values():
                if not isinstance(value, str) or not any(
                    "\u3400" <= character <= "\u9fff" for character in value
                ):
                    continue
                occurrences = {
                    (candidate_table, candidate_row)
                    for candidate_table, candidate_row, text in all_text
                    if value in text
                }
                if occurrences == {(table_name, row_index)}:
                    options.append((len(value), value, table_name, key_columns, key_values))
    require(options, "演示数据库没有可唯一定位复合主键记录的中文文本值。")
    _, keyword, table_name, key_columns, key_values = max(options)
    return keyword, table_name, key_columns, key_values


def find_special_search(rows_by_table: dict[str, list[dict[str, object]]]) -> tuple[str, str]:
    options = []
    for table_name, rows in rows_by_table.items():
        for row in rows:
            for value in row.values():
                if (
                    isinstance(value, str)
                    and any(character in SPECIAL_CHARACTERS for character in value)
                ):
                    options.append((len(value), value, table_name))
    require(options, "演示数据库没有包含 %、_、引号或反斜线的文本值。")
    _, keyword, table_name = max(options)
    return keyword, table_name


def print_completed(label: str, command: list[str], completed: subprocess.CompletedProcess[str]) -> None:
    print(f"\n--- {label} (exit code {completed.returncode}) ---", flush=True)
    print("$ " + shlex.join(command), flush=True)
    if completed.stdout:
        print(completed.stdout, end="" if completed.stdout.endswith("\n") else "\n", flush=True)
    if completed.stderr:
        print("stderr:")
        print(completed.stderr, end="" if completed.stderr.endswith("\n") else "\n", flush=True)


def run_search(
    executable: str,
    database: Path,
    scratch: Path,
    environment: dict[str, str],
    baseline_state: tuple[tuple[tuple[object, ...], ...], tuple[tuple[str, tuple[tuple[object, ...], ...]], ...]],
    baseline_digest: bytes,
    label: str,
    keyword: str,
    *options: str,
) -> subprocess.CompletedProcess[str]:
    command = [executable, "search-data", str(database), keyword, *options]
    state_before = database_state(database)
    digest_before = source_digest(database)
    require(state_before == baseline_state, "搜索前源数据库的结构或数据已发生变化。")
    require(digest_before == baseline_digest, "搜索前源数据库文件字节已发生变化。")
    completed = subprocess.run(
        command,
        cwd=scratch,
        env=environment,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
        timeout=30,
    )
    print_completed(label, command, completed)
    require(
        completed.returncode == 0,
        f"{label} 搜索失败（退出码 {completed.returncode}）：\n"
        f"{completed.stdout}{completed.stderr}",
    )
    require(database_state(database) == baseline_state, f"{label} 搜索修改了源数据库结构或数据。")
    require(source_digest(database) == baseline_digest, f"{label} 搜索修改了源数据库文件字节。")
    return completed


def main() -> int:
    executable = shutil.which("sqlite-scout")
    require(executable is not None, "PATH 中找不到已安装的 sqlite-scout 控制台命令。")
    require(DEMO_SCRIPT.is_file(), f"找不到演示数据库生成脚本：{DEMO_SCRIPT}")

    with tempfile.TemporaryDirectory(prefix="sqlite-scout-cross-table-search-") as directory:
        scratch = Path(directory).resolve()
        database = scratch / "跨表搜索 演示.sqlite"
        generator_command = [sys.executable, str(DEMO_SCRIPT), "--output", str(database)]
        generated = subprocess.run(
            generator_command,
            cwd=ROOT,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            check=False,
            timeout=30,
        )
        print_completed("生成临时演示数据库", generator_command, generated)
        require(
            generated.returncode == 0 and database.is_file(),
            f"无法生成演示数据库：\n{generated.stdout}{generated.stderr}",
        )

        environment = os.environ.copy()
        environment.pop("PYTHONPATH", None)
        environment.pop("PYTHONHOME", None)
        environment["PYTHONDONTWRITEBYTECODE"] = "1"
        environment["TMPDIR"] = str(scratch)
        environment["SQLITE_SCOUT_DATA_DIR"] = str(scratch / "app-data")
        environment["HOME"] = str(scratch / "home")

        rows_by_table = read_demo_rows(database)
        cross_keyword, cross_tables, cross_count = find_cross_table_keyword(rows_by_table)
        composite_keyword, composite_table, key_columns, key_values = find_composite_key_search(
            database, rows_by_table
        )
        special_keyword, special_table = find_special_search(rows_by_table)
        baseline_state = database_state(database)
        baseline_digest = source_digest(database)

        cross = run_search(
            executable,
            database,
            scratch,
            environment,
            baseline_state,
            baseline_digest,
            "跨表中文命中",
            cross_keyword,
        )
        for table_name in cross_tables:
            require(table_name in cross.stdout, f"跨表结果缺少预期表名 {table_name!r}。")

        composite = run_search(
            executable,
            database,
            scratch,
            environment,
            baseline_state,
            baseline_digest,
            "复合主键记录定位",
            composite_keyword,
        )
        require(composite_table in composite.stdout, "复合主键搜索结果缺少目标表名。")
        expected_locator = json.dumps(
            dict(zip(key_columns, key_values)), ensure_ascii=False
        )
        require(
            f"唯一定位：{expected_locator}" in composite.stdout,
            f"复合主键定位不正确，预期：{expected_locator}",
        )

        restricted_table = sorted(cross_tables)[0]
        restricted = run_search(
            executable,
            database,
            scratch,
            environment,
            baseline_state,
            baseline_digest,
            "指定表筛选",
            cross_keyword,
            "--table",
            restricted_table,
        )
        require(restricted_table in restricted.stdout, "指定表搜索结果缺少所选表。")
        other_tables = cross_tables - {restricted_table}
        require(
            not any(table_name in restricted.stdout for table_name in other_tables),
            "--table 筛选结果仍包含其他匹配表。",
        )

        limited = run_search(
            executable,
            database,
            scratch,
            environment,
            baseline_state,
            baseline_digest,
            "结果数量限制",
            cross_keyword,
            "--limit",
            "1",
        )
        require(cross_count > 1, "演示数据不足以验证 --limit 的截断警告。")
        require(
            re.search(r"warning|warn|警告|仅显示|上限|限制|截断|前\s*1\s*条", limited.stdout + limited.stderr, re.I)
            is not None,
            "--limit 结果没有报告数量上限或截断警告。",
        )

        no_match_keyword = "绝无匹配_查询%特殊引号'"
        no_match = run_search(
            executable,
            database,
            scratch,
            environment,
            baseline_state,
            baseline_digest,
            "无匹配结果",
            no_match_keyword,
        )
        require(
            re.search(r"未找到|没有找到|未匹配|无匹配|没有匹配|无结果|0\s*条", no_match.stdout + no_match.stderr)
            is not None,
            "无匹配搜索没有明确报告零条结果。",
        )

        special = run_search(
            executable,
            database,
            scratch,
            environment,
            baseline_state,
            baseline_digest,
            "特殊字符按字面搜索",
            special_keyword,
        )
        require(special_table in special.stdout, "特殊字符搜索结果缺少预期表名。")
        require(special_keyword in special.stdout, "特殊字符搜索结果没有回显按字面匹配的文本。")

    print(
        "通过：跨表中文匹配、复合主键定位、表筛选、结果上限警告、无匹配、特殊字符字面搜索；"
        "每次搜索前后数据库结构、数据和文件字节均保持不变。"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
