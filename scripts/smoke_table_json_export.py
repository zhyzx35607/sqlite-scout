#!/usr/bin/env python3
"""通过真实 CLI 验证 SQLite 表的 JSON 文件导出。"""

from __future__ import annotations

import base64
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile


ROOT = Path(__file__).resolve().parents[1]
TABLE = "联系人"
COLUMNS = ["编号", "姓名", "评分", "备注", "附件"]
BLOB_VALUES = [b"\x00\xff\x80", b"", b"\xff\x00\xfe"]
ROWS = [
    {
        "编号": 1,
        "姓名": "林小雨",
        "评分": 4.5,
        "备注": None,
        "附件": {"$type": "blob", "base64": "AP+A"},
    },
    {
        "编号": 2,
        "姓名": "周宁",
        "评分": -2.25,
        "备注": "已核实",
        "附件": {"$type": "blob", "base64": ""},
    },
    {
        "编号": 3,
        "姓名": "张青",
        "评分": None,
        "备注": "暂无评分",
        "附件": {"$type": "blob", "base64": "/wD+"},
    },
]


def create_database(path: Path) -> None:
    with sqlite3.connect(path) as connection:
        connection.execute(
            'CREATE TABLE "联系人" ('
            '"编号" INTEGER NOT NULL, '
            '"姓名" TEXT NOT NULL, '
            '"评分" REAL, '
            '"备注" TEXT, '
            '"附件" BLOB)'
        )
        connection.executemany(
            'INSERT INTO "联系人" VALUES (?, ?, ?, ?, ?)',
            [
                tuple(row[column] for column in COLUMNS[:-1]) + (blob_value,)
                for row, blob_value in zip(ROWS, BLOB_VALUES)
            ],
        )
        connection.execute('CREATE TABLE "空表" ("名称" TEXT, "数量" INTEGER)')


def run_export(database: Path, table: str, output: Path, scratch: Path) -> subprocess.CompletedProcess[str]:
    environment = os.environ.copy()
    source_path = str(ROOT / "src")
    if environment.get("PYTHONPATH"):
        source_path = os.pathsep.join((source_path, environment["PYTHONPATH"]))
    environment["PYTHONPATH"] = source_path
    environment["SQLITE_SCOUT_DATA_DIR"] = str(scratch / "app-data")
    environment["TMPDIR"] = str(scratch)
    return subprocess.run(
        [
            sys.executable,
            "-m",
            "sqlite_scout",
            "export-table-json",
            str(database),
            table,
            str(output),
        ],
        cwd=ROOT,
        env=environment,
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
    )


def require_success(
    completed: subprocess.CompletedProcess[str], label: str, output: Path
) -> None:
    if completed.returncode != 0:
        raise RuntimeError(
            f"{label}导出失败（退出码 {completed.returncode}）：\n"
            f"{completed.stdout}{completed.stderr}"
        )
    if not output.is_file():
        raise RuntimeError(f"{label}导出未创建 JSON 文件：{output}")
    if str(output.resolve()) not in completed.stdout:
        raise RuntimeError(f"{label}成功提示未包含导出路径：{completed.stdout!r}")


def check_rows(path: Path, expected: list[dict[str, object]], label: str) -> None:
    actual = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(actual, list):
        raise AssertionError(f"{label} JSON 顶层应为数组，实际为 {type(actual).__name__}")
    if actual != expected:
        raise AssertionError(f"{label} JSON 字段或值不匹配：\n预期：{expected!r}\n实际：{actual!r}")
    for row_number, row in enumerate(actual, start=1):
        if not isinstance(row, dict) or list(row) != COLUMNS:
            raise AssertionError(f"{label}第 {row_number} 行字段名或顺序不匹配：{row!r}")

    if label == "联系人表":
        for row_number, row in enumerate(actual, start=1):
            if type(row["编号"]) is not int:
                raise AssertionError(f"第 {row_number} 行的编号应为整数：{row!r}")
            blob_value = base64.b64decode(row["附件"]["base64"], validate=True)
            if blob_value != BLOB_VALUES[row_number - 1]:
                raise AssertionError(f"第 {row_number} 行的 BLOB 字节不匹配：{row!r}")
        if type(actual[0]["评分"]) is not float or type(actual[1]["评分"]) is not float:
            raise AssertionError("评分中的浮点值类型不匹配")
        if actual[0]["备注"] is not None or actual[2]["评分"] is not None:
            raise AssertionError("SQL NULL 应导出为 JSON null")


def main() -> int:
    with tempfile.TemporaryDirectory(
        prefix="sqlite-scout-table-json-", dir=os.environ.get("TMPDIR")
    ) as temporary:
        scratch = Path(temporary).resolve()
        database = scratch / "测试数据库.sqlite"
        create_database(database)

        table_output = scratch / "联系人.json"
        table_export = run_export(database, TABLE, table_output, scratch)
        require_success(table_export, "联系人表", table_output)
        check_rows(table_output, ROWS, "联系人表")

        empty_output = scratch / "空表.json"
        empty_export = run_export(database, "空表", empty_output, scratch)
        require_success(empty_export, "空表", empty_output)
        check_rows(empty_output, [], "空表")
        if not all(phrase in empty_export.stdout for phrase in ("空表", "为空", "空数组")):
            raise RuntimeError(f"空表成功提示没有说明表为空且已导出空数组：\n{empty_export.stdout}")

        missing_output = scratch / "不存在的表.json"
        missing_export = run_export(database, "不存在的表", missing_output, scratch)
        missing_message = missing_export.stdout + missing_export.stderr
        if missing_export.returncode == 0:
            raise RuntimeError("不存在的表意外导出成功。")
        if (
            "不存在的表" not in missing_message
            or not any(phrase in missing_message for phrase in ("不存在", "未找到", "找不到"))
        ):
            raise RuntimeError(
                "不存在的表错误没有清楚的中文提示：\n"
                f"{missing_export.stdout}{missing_export.stderr}"
            )
        if missing_output.exists():
            raise RuntimeError("不存在的表意外创建了 JSON 文件。")

        blocker = scratch / "普通文件"
        blocker.write_text("此路径不是目录", encoding="utf-8")
        invalid_output = blocker / "无法写入.json"
        invalid_export = run_export(database, TABLE, invalid_output, scratch)
        if invalid_export.returncode == 0:
            raise RuntimeError("非法输出路径意外导出成功。")
        if invalid_output.exists():
            raise RuntimeError("非法输出路径意外创建了 JSON 文件。")

    print(
        f"表 JSON 导出 smoke test 通过：{len(ROWS)} 行（含 BLOB）、空表 0 行；"
        "不存在的表中文错误及非法输出路径失败校验通过。"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
