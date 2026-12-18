#!/usr/bin/env python3
"""通过真实 SQLite 和正式 CLI 冒烟检查索引导航诊断。"""

from __future__ import annotations

import argparse
import os
import sqlite3
import subprocess
import sys
import tempfile
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
INDEX_NAME = "idx_plan_items_a_b"
SECOND_INDEX_NAME = "idx_plan_items_a_c"
TABLE_NAME = "plan_items"
INDEX_FREE_TABLE = "index_free_items"
INDEX_COLUMNS = {
    INDEX_NAME: ("a", "b"),
    SECOND_INDEX_NAME: ("a", "c"),
}


def create_database(database: Path) -> None:
    with sqlite3.connect(database) as connection:
        connection.executescript(
            "CREATE TABLE plan_items ("
            "id INTEGER PRIMARY KEY, "
            "a TEXT NOT NULL, "
            "b INTEGER NOT NULL, "
            "c INTEGER NOT NULL, "
            "unindexed_value TEXT NOT NULL, "
            "payload TEXT NOT NULL"
            ");"
            f"CREATE INDEX {INDEX_NAME} ON {TABLE_NAME}(a, b);"
            f"CREATE INDEX {SECOND_INDEX_NAME} ON {TABLE_NAME}(a, c);"
            f"CREATE TABLE {INDEX_FREE_TABLE} ("
            "id INTEGER NOT NULL, "
            "unindexed_value TEXT NOT NULL, "
            "payload TEXT NOT NULL"
            ");"
        )
        connection.executemany(
            "INSERT INTO plan_items (id, a, b, c, unindexed_value, payload) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (
                (
                    row_id,
                    f"group-{row_id % 8}",
                    row_id % 32,
                    row_id % 17,
                    f"unindexed-{row_id % 13}",
                    f"payload-{(row_id * 17) % 101:03d}",
                )
                for row_id in range(1, 513)
            ),
        )
        connection.execute(
            f"INSERT INTO {INDEX_FREE_TABLE} (id, unindexed_value, payload) "
            f"SELECT id, unindexed_value, payload FROM {TABLE_NAME}"
        )


def read_index_columns(database: Path) -> dict[str, tuple[str, ...]]:
    database_uri = f"{database.resolve().as_uri()}?mode=ro"
    with sqlite3.connect(database_uri, uri=True) as connection:
        if connection.execute(f"PRAGMA index_list('{INDEX_FREE_TABLE}')").fetchall():
            raise RuntimeError(f"无索引测试表 {INDEX_FREE_TABLE} 意外存在索引")
        index_columns = {}
        for index_name, expected_columns in INDEX_COLUMNS.items():
            rows = connection.execute(f"PRAGMA index_xinfo('{index_name}')").fetchall()
            columns = tuple(
                row[2]
                for row in sorted(rows, key=lambda row: row[0])
                if row[5] and row[1] >= 0
            )
            if columns != expected_columns:
                raise RuntimeError(
                    f"{index_name} 的 PRAGMA index_xinfo 字段顺序为 {columns!r}，"
                    f"预期 {expected_columns!r}"
                )
            index_columns[index_name] = columns
    return index_columns


def database_snapshot(database: Path) -> tuple[object, ...]:
    database_uri = f"{database.resolve().as_uri()}?mode=ro"
    with sqlite3.connect(database_uri, uri=True) as connection:
        schema = tuple(
            tuple(row)
            for row in connection.execute(
                "SELECT type, name, tbl_name, sql "
                "FROM sqlite_master ORDER BY type, name"
            )
        )
        table_names = tuple(
            row[0]
            for row in connection.execute(
                "SELECT name FROM sqlite_master "
                "WHERE type = 'table' ORDER BY name"
            )
        )
        tables = []
        for table_name in table_names:
            quoted_name = table_name.replace('"', '""')
            rows = connection.execute(f'SELECT * FROM "{quoted_name}"').fetchall()
            tables.append((table_name, tuple(sorted(rows, key=repr))))
    return schema, tuple(tables)


def write_sql_file(path: Path, statement: str) -> None:
    path.write_text(statement.rstrip() + "\n", encoding="utf-8")


def run_case(
    *,
    environment: dict[str, str],
    database: Path,
    scratch: Path,
    name: str,
    sql: str,
    parameters: tuple[str, ...] = (),
    expected: tuple[str, ...],
    unexpected: tuple[str, ...] = (),
    related_indexes: dict[str, tuple[str, ...]] | None = None,
    verbose: bool,
) -> None:
    sql_file = scratch / f"{name}.sql"
    markdown_file = scratch / f"{name}.md"
    write_sql_file(sql_file, sql)
    command = [
        sys.executable,
        "-m",
        "sqlite_scout",
        "query-plan",
        str(database),
        str(sql_file),
        "--markdown",
        str(markdown_file),
    ]
    for parameter in parameters:
        command.extend(("--param", parameter))

    before = database_snapshot(database)
    completed = subprocess.run(
        command,
        cwd=ROOT,
        env=environment,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=30,
        check=False,
    )
    after = database_snapshot(database)
    if after != before:
        raise RuntimeError(f"{name} 分析前后数据库表结构或数据发生变化")
    if completed.returncode != 0:
        raise RuntimeError(
            f"{name} 的 query-plan CLI 失败（退出码 {completed.returncode}）\n"
            f"stdout：\n{completed.stdout}\nstderr：\n{completed.stderr}"
        )

    if not markdown_file.is_file():
        raise RuntimeError(
            f"{name} 没有生成 Markdown 报告：{markdown_file}\n"
            f"stdout：\n{completed.stdout}\nstderr：\n{completed.stderr}"
        )
    markdown = markdown_file.read_text(encoding="utf-8")
    for output_name, output in (("CLI", completed.stdout), ("Markdown", markdown)):
        missing = tuple(fragment for fragment in expected if fragment not in output)
        forbidden = tuple(fragment for fragment in unexpected if fragment in output)
        if missing or forbidden:
            raise RuntimeError(
                f"{name} 的 {output_name} 输出缺少 {missing!r}，"
                f"或出现不应包含的内容 {forbidden!r}\n{output}"
            )
        if related_indexes:
            if "相关索引" not in output:
                raise RuntimeError(f"{name} 的 {output_name} 输出缺少相关索引\n{output}")
            related_section = output.split("相关索引", 1)[1]
            for index_name, columns in related_indexes.items():
                displayed_columns = ", ".join(columns)
                if not any(
                    index_name in line and displayed_columns in line
                    for line in related_section.splitlines()
                ):
                    raise RuntimeError(
                        f"{name} 的 {output_name} 相关索引中未按 index_xinfo 顺序"
                        f"展示 {index_name} 的字段 {displayed_columns!r}\n{output}"
                    )
    if verbose:
        print(f"\n--- {name} ---")
        print(completed.stdout.rstrip())
        print(f"\n--- {name} Markdown ---")
        print(markdown.rstrip())
    else:
        print(f"通过：{name}")


def run_smoke(scratch: Path, *, verbose: bool) -> None:
    database = scratch / "plan-index-navigation.sqlite"
    create_database(database)
    index_columns = read_index_columns(database)

    environment = os.environ.copy()
    source_path = str(ROOT / "src")
    environment["PYTHONPATH"] = os.pathsep.join(
        part for part in (source_path, environment.get("PYTHONPATH", "")) if part
    )
    environment["SQLITE_SCOUT_DATA_DIR"] = str(scratch / "app-data")

    common_index_fragments = (
        "相关索引",
        INDEX_NAME,
        SECOND_INDEX_NAME,
        "a, b",
        "a, c",
    )
    run_case(
        environment=environment,
        database=database,
        scratch=scratch,
        name="index-free-table-scan",
        sql=(
            f"SELECT id FROM {INDEX_FREE_TABLE} "
            "WHERE unindexed_value = :unindexed_value"
        ),
        parameters=("unindexed_value=unindexed-3",),
        expected=(f"SCAN {INDEX_FREE_TABLE}", "表扫描", INDEX_FREE_TABLE),
        unexpected=(
            *index_columns,
            "INTEGER PRIMARY KEY 可直接通过 rowid 定位",
        ),
        verbose=verbose,
    )
    run_case(
        environment=environment,
        database=database,
        scratch=scratch,
        name="full-table-scan",
        sql=(
            "SELECT id FROM plan_items "
            "WHERE unindexed_value = :unindexed_value"
        ),
        parameters=("unindexed_value=unindexed-3",),
        expected=(
            "SCAN plan_items", "表扫描", TABLE_NAME, *common_index_fragments
        ),
        related_indexes=index_columns,
        verbose=verbose,
    )
    run_case(
        environment=environment,
        database=database,
        scratch=scratch,
        name="composite-index-lookup",
        sql="SELECT payload FROM plan_items WHERE a = :a AND b = :b",
        parameters=("a=group-3", "b=11"),
        expected=(
            "SEARCH plan_items USING INDEX idx_plan_items_a_b (a=? AND b=?)",
            "索引查找",
            TABLE_NAME,
            *common_index_fragments,
        ),
        related_indexes=index_columns,
        verbose=verbose,
    )
    run_case(
        environment=environment,
        database=database,
        scratch=scratch,
        name="second-composite-index-lookup",
        sql="SELECT payload FROM plan_items WHERE a = :a AND c = :c",
        parameters=("a=group-3", "c=11"),
        expected=(
            f"SEARCH plan_items USING INDEX {SECOND_INDEX_NAME} (a=? AND c=?)",
            "索引查找",
            TABLE_NAME,
            *common_index_fragments,
        ),
        related_indexes=index_columns,
        verbose=verbose,
    )
    run_case(
        environment=environment,
        database=database,
        scratch=scratch,
        name="forced-index-scan",
        sql=f"SELECT payload FROM plan_items INDEXED BY {INDEX_NAME}",
        expected=(
            f"SCAN plan_items USING INDEX {INDEX_NAME}",
            "索引扫描",
            TABLE_NAME,
            *common_index_fragments,
        ),
        unexpected=("全表扫描",),
        related_indexes=index_columns,
        verbose=verbose,
    )
    run_case(
        environment=environment,
        database=database,
        scratch=scratch,
        name="covering-index-lookup",
        sql=(
            "SELECT a, b FROM plan_items "
            "WHERE a = :a AND b >= :minimum_b ORDER BY a, b"
        ),
        parameters=("a=group-3", "minimum_b=8"),
        expected=(
            "SEARCH plan_items USING COVERING INDEX idx_plan_items_a_b "
            "(a=? AND b>?)",
            "覆盖索引",
            "索引查找",
            TABLE_NAME,
            *common_index_fragments,
        ),
        related_indexes=index_columns,
        verbose=verbose,
    )
    run_case(
        environment=environment,
        database=database,
        scratch=scratch,
        name="temporary-sort",
        sql="SELECT id, payload FROM plan_items ORDER BY payload DESC, a ASC",
        expected=(
            "SCAN plan_items",
            "USE TEMP B-TREE FOR ORDER BY",
            "排序",
        ),
        related_indexes=index_columns,
        verbose=verbose,
    )


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="用真实 SQLite 临时数据库验证 query-plan 的索引导航诊断。"
    )
    parser.add_argument(
        "--temp-dir",
        type=Path,
        help="将临时文件放在指定的现有目录下",
    )
    parser.add_argument(
        "--keep-temp",
        action="store_true",
        help="检查结束后保留数据库、SQL 文件和 Markdown 报告",
    )
    parser.add_argument(
        "--verbose",
        action="store_true",
        help="打印每个 CLI 场景的完整输出",
    )
    arguments = parser.parse_args(argv)
    if arguments.temp_dir is not None:
        arguments.temp_dir = arguments.temp_dir.expanduser().resolve()
        if not arguments.temp_dir.is_dir():
            parser.error(f"临时目录不存在或不是目录：{arguments.temp_dir}")
    return arguments


def main(argv: list[str] | None = None) -> int:
    arguments = parse_args(argv)
    if arguments.keep_temp:
        scratch = Path(
            tempfile.mkdtemp(
                prefix="sqlite-scout-plan-index-navigation-",
                dir=arguments.temp_dir,
            )
        )
        try:
            run_smoke(scratch, verbose=arguments.verbose)
        finally:
            print(f"保留临时文件：{scratch}")
    else:
        with tempfile.TemporaryDirectory(
            prefix="sqlite-scout-plan-index-navigation-",
            dir=arguments.temp_dir,
        ) as scratch_name:
            run_smoke(Path(scratch_name), verbose=arguments.verbose)
    print("查询计划索引导航冒烟检查通过；所有 CLI 分析均未修改数据库。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
