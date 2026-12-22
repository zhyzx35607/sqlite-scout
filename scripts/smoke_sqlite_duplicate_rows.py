#!/usr/bin/env python3
"""通过已安装的 ``sqlite-scout`` CLI 验证重复记录检查。"""

from __future__ import annotations

import csv
import hashlib
import json
import os
from pathlib import Path
import shlex
import shutil
import sqlite3
import subprocess
import sys
import tempfile
from typing import Any


TABLE = "orders"
ORDER_ID = "订单 编号"
FIELDS = ("客户 姓名", "收货 地址", "商品 名称")
ORDER_COLUMNS = (
    ORDER_ID,
    *FIELDS,
    "订单 金额",
    "下单 日期",
    "核对 状态",
    "核对 说明",
)
EXPECTED_GROUPS = {
    ("林晓", "上海市浦东新区云杉路 8 号", "无线耳机"): (1001, 1002, 1003),
    ("周宁", "杭州市西湖区荷花街 16 号", "家用咖啡机"): (1004, 1005),
}
CSV_COLUMNS = ["表", "重复键", "出现次数", "完整组内原始行"]


def require(condition: bool, message: str) -> None:
    if not condition:
        raise AssertionError(message)


def quote_identifier(value: str) -> str:
    return '"' + value.replace('"', '""') + '"'


def read_demo_rows(path: Path) -> dict[int, dict[str, Any]]:
    """Read complete source rows and verify the six-order example."""

    with sqlite3.connect(f"file:{path.as_posix()}?mode=ro", uri=True) as connection:
        connection.row_factory = sqlite3.Row
        cursor = connection.execute(
            f"SELECT * FROM {quote_identifier(TABLE)} ORDER BY {quote_identifier(ORDER_ID)}"
        )
        columns = tuple(column[0] for column in cursor.description)
        require(columns == ORDER_COLUMNS, f"订单示例字段错误：{columns!r}")
        rows = {row[ORDER_ID]: dict(row) for row in cursor}

    require(tuple(rows) == (1001, 1002, 1003, 1004, 1005, 1006), f"订单示例行错误：{rows!r}")
    for key, row_ids in EXPECTED_GROUPS.items():
        for row_id in row_ids:
            require(
                tuple(rows[row_id][field] for field in FIELDS) == key,
                f"订单示例重复组错误：{rows[row_id]!r}",
            )
    require(
        tuple(rows[1006][field] for field in FIELDS)
        == ("陈默", "成都市武侯区锦江路 2 号", "机械键盘"),
        f"订单示例独立记录错误：{rows[1006]!r}",
    )
    return rows


def source_state(path: Path) -> tuple[Any, ...]:
    """Return schema and user-table rows using a read-only SQLite connection."""

    uri = f"file:{path.as_posix()}?mode=ro"
    with sqlite3.connect(uri, uri=True) as connection:
        schema = tuple(
            connection.execute(
                "SELECT type, name, tbl_name, sql FROM sqlite_schema "
                "ORDER BY type, name"
            ).fetchall()
        )
        table_names = [
            row[0]
            for row in connection.execute(
                "SELECT name FROM sqlite_schema "
                "WHERE type = 'table' AND name NOT LIKE 'sqlite_%' ORDER BY name"
            )
        ]
        contents = []
        for table_name in table_names:
            rows = connection.execute(
                f"SELECT * FROM {quote_identifier(table_name)}"
            ).fetchall()
            contents.append((table_name, tuple(rows)))
    return schema, tuple(contents)


def source_digest(path: Path) -> bytes:
    return hashlib.sha256(path.read_bytes()).digest()


def cli_environment(scratch: Path) -> dict[str, str]:
    environment = os.environ.copy()
    environment.pop("PYTHONPATH", None)
    environment.pop("PYTHONHOME", None)
    environment["PYTHONDONTWRITEBYTECODE"] = "1"
    environment["TMPDIR"] = str(scratch)
    environment["SQLITE_SCOUT_DATA_DIR"] = str(scratch / "app-data")
    return environment


def print_completed(
    label: str, command: list[str], completed: subprocess.CompletedProcess[str]
) -> None:
    print(f"\n--- {label}（退出码 {completed.returncode}）---")
    print("$ " + shlex.join(command))
    if completed.stdout:
        print(completed.stdout, end="" if completed.stdout.endswith("\n") else "\n")
    if completed.stderr:
        print("stderr:")
        print(completed.stderr, end="" if completed.stderr.endswith("\n") else "\n")


def run_cli(
    executable: str,
    database: Path,
    scratch: Path,
    baseline_state: tuple[Any, ...],
    baseline_digest: bytes,
    label: str,
    *arguments: str,
) -> str:
    require(arguments, "CLI 参数不能为空。")
    command = [executable, arguments[0], str(database), *arguments[1:]]
    require(source_state(database) == baseline_state, f"{label} 执行前数据库内容已变化。")
    require(source_digest(database) == baseline_digest, f"{label} 执行前数据库文件已变化。")
    completed = subprocess.run(
        command,
        cwd=scratch,
        env=cli_environment(scratch),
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
        f"{label} 执行失败（退出码 {completed.returncode}）：\n"
        f"{completed.stdout}{completed.stderr}",
    )
    require(source_state(database) == baseline_state, f"{label} 修改了数据库结构或数据。")
    require(source_digest(database) == baseline_digest, f"{label} 修改了数据库文件字节。")
    return completed.stdout


def read_csv(path: Path) -> list[dict[str, str]]:
    require(path.is_file(), f"CLI 未生成重复记录 CSV：{path}")
    with path.open(encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        require(reader.fieldnames == CSV_COLUMNS, f"CSV 表头错误：{reader.fieldnames!r}")
        return list(reader)


def validate_duplicate_csv(path: Path, source_rows: dict[int, dict[str, Any]]) -> None:
    rows = read_csv(path)
    require(len(rows) == 2, f"重复分组数量错误：{len(rows)}")
    actual: dict[tuple[object, ...], tuple[int, list[dict[str, Any]]]] = {}
    for csv_row in rows:
        require(csv_row["表"] == TABLE, f"CSV 表名错误：{csv_row!r}")
        key = json.loads(csv_row["重复键"])
        records = json.loads(csv_row["完整组内原始行"])
        count = int(csv_row["出现次数"])
        require(count == len(records), f"重复次数与完整原始行数量不一致：{csv_row!r}")
        require(tuple(key) == FIELDS, f"CSV 重复键字段错误：{key!r}")
        tuple_key = tuple(key[field] for field in FIELDS)
        require(tuple_key not in actual, f"CSV 重复键重复出现：{tuple_key!r}")
        actual[tuple_key] = (count, records)

    require(set(actual) == set(EXPECTED_GROUPS), f"重复分组键错误：{set(actual)!r}")
    require(sum(count for count, _ in actual.values()) == 5, "CSV 重复原始行总数错误。")
    for key, expected_ids in EXPECTED_GROUPS.items():
        count, records = actual[key]
        require(count == len(expected_ids), f"重复分组 {key!r} 次数错误：{count}")
        actual_ids = []
        for record in records:
            require(
                set(record) == {"原始行", "定位"},
                f"原始行缺少可靠主键定位：{record!r}",
            )
            row = record["原始行"]
            row_id = row[ORDER_ID]
            require(row_id in expected_ids, f"CSV 包含非本组订单：{record!r}")
            require(row == source_rows[row_id], f"CSV 未保留完整订单原始行：{record!r}")
            require(
                record["定位"] == {"kind": "primary_key", "values": {ORDER_ID: row_id}},
                f"原始行主键定位错误：{record!r}",
            )
            actual_ids.append(row_id)
        require(
            tuple(sorted(actual_ids)) == expected_ids,
            f"重复组 {key!r} 原始行缺失或重复：{actual_ids!r}",
        )


def main() -> int:
    executable = shutil.which("sqlite-scout")
    require(
        executable is not None,
        "PATH 中找不到已安装的 sqlite-scout 控制台命令，请先执行 `uv sync`。",
    )

    with tempfile.TemporaryDirectory(prefix="sqlite-scout-duplicate-rows-") as temporary:
        scratch = Path(temporary).resolve()
        database = scratch / "duplicate-rows.sqlite"
        csv_path = scratch / "duplicate-rows.csv"
        generator = Path(__file__).resolve().parents[1] / "examples" / "duplicate_rows" / "create_demo.py"
        command = [sys.executable, str(generator), "--output", str(database)]
        completed = subprocess.run(
            command,
            cwd=scratch,
            env=cli_environment(scratch),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            check=False,
            timeout=30,
        )
        print_completed("生成六条订单示例", command, completed)
        require(
            completed.returncode == 0 and database.is_file(),
            f"生成订单示例失败：{completed.stdout}{completed.stderr}",
        )
        source_rows = read_demo_rows(database)
        baseline_state = source_state(database)
        baseline_digest = source_digest(database)

        duplicate_output = run_cli(
            executable,
            database,
            scratch,
            baseline_state,
            baseline_digest,
            "重复记录检查",
            "duplicates",
            "--table",
            TABLE,
            "--field",
            FIELDS[0],
            "--field",
            FIELDS[1],
            "--field",
            FIELDS[2],
            "--csv",
            str(csv_path),
        )
        require(
            f"表：{TABLE}，分组字段：{'、'.join(FIELDS)}" in duplicate_output,
            f"CLI 未报告分组字段：{duplicate_output}",
        )
        require(
            "共发现 2 个重复组，涉及 5 条原始记录。" in duplicate_output,
            f"CLI 重复分组汇总错误：{duplicate_output}",
        )
        require(duplicate_output.count("重复键：") == 2, "CLI 重复组数量错误。")
        require(duplicate_output.count("；原始行：") == 5, "CLI 完整原始行数量错误。")
        for key, row_ids in EXPECTED_GROUPS.items():
            key_text = json.dumps(dict(zip(FIELDS, key)), ensure_ascii=False)
            require(
                f"重复键：{key_text}；出现次数：{len(row_ids)}" in duplicate_output,
                f"CLI 重复键或组内次数错误：{duplicate_output}",
            )
        for row_id in (1001, 1002, 1003, 1004, 1005):
            locator_text = json.dumps({ORDER_ID: row_id}, ensure_ascii=False)
            row_text = json.dumps(source_rows[row_id], ensure_ascii=False)
            require(
                f"主键：{locator_text}；原始行：{row_text}" in duplicate_output,
                f"CLI 未输出订单 {row_id} 的完整原始行和主键定位：{duplicate_output}",
            )
        require(
            json.dumps({ORDER_ID: 1006}, ensure_ascii=False) not in duplicate_output,
            f"CLI 错误地包含独立订单 1006：{duplicate_output}",
        )
        validate_duplicate_csv(csv_path, source_rows)

        no_duplicate_output = run_cli(
            executable,
            database,
            scratch,
            baseline_state,
            baseline_digest,
            "无重复记录检查",
            "duplicates",
            "--table",
            TABLE,
            "--field",
            ORDER_ID,
        )
        require(
            f"表：{TABLE}，分组字段：{ORDER_ID}" in no_duplicate_output,
            f"CLI 未报告无重复场景的表和字段：{no_duplicate_output}",
        )
        require("没有重复记录。" in no_duplicate_output, f"无重复中文结果错误：{no_duplicate_output}")

    print("SQLite 重复记录 smoke 通过：六条订单示例、3+2 重复分组、完整原始行、主键定位、CSV、无重复中文结果及数据库只读性均正确。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
