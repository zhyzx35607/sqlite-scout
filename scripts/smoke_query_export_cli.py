#!/usr/bin/env python3
"""用真实 SQLite 文件验证 CLI 导出和大结果集的流式写入。"""

from __future__ import annotations

import csv
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tracemalloc
from datetime import datetime, timezone

from sqlite_scout.db import SQLiteReader
from sqlite_scout.query_runner import QueryRunner


ROOT = Path(__file__).resolve().parents[1]
ARTIFACTS = ROOT / ".tmp" / "query-export-cli-round2"
SMALL_SQL = (
    'SELECT "备注", "姓名", "编号", "空值" FROM "同事" '
    'WHERE "编号" <= :上限 ORDER BY "编号"'
)
SMALL_COLUMNS = ["备注", "姓名", "编号", "空值"]
SMALL_ROWS = [
    ["上海\n第二行 | <同事>", "林小雨", 1, None],
    [None, "周宁", 2, ""],
    [r"pipe | *[x]_` back\path", "张青", 3, "普通"],
]
LARGE_ROW_COUNT = 100_000
LARGE_MARKER = "STREAMROWMARKER"
LARGE_PAYLOAD = LARGE_MARKER + "流" * 340
LARGE_SQL = 'SELECT "内容", "编号" FROM "大结果" ORDER BY "编号"'


def make_small_database(path: Path) -> None:
    path.unlink(missing_ok=True)
    with sqlite3.connect(path) as connection:
        connection.execute('CREATE TABLE "同事" ("编号" INTEGER, "姓名" TEXT, "备注" TEXT, "空值" TEXT)')
        connection.executemany(
            'INSERT INTO "同事" VALUES (?, ?, ?, ?)',
            [
                (row[2], row[1], row[0], row[3])
                for row in SMALL_ROWS
            ],
        )


def check_small_export(path: Path, output_format: str) -> None:
    if output_format == "csv":
        with path.open(encoding="utf-8-sig", newline="") as handle:
            actual = list(csv.reader(handle))
        expected_rows = [
            ["" if value is None else str(value) for value in row]
            for row in SMALL_ROWS
        ]
        assert actual == [SMALL_COLUMNS, *expected_rows], "CSV 内容、中文、换行或列顺序不匹配"
        assert actual[1][3] == actual[2][3] == "", "CSV 的 NULL 和空字符串单元格应为空字段"
    elif output_format == "json":
        actual = json.loads(path.read_text(encoding="utf-8"))
        assert actual.get("columns") == SMALL_COLUMNS and actual.get("rows") == SMALL_ROWS, (
            "JSON 内容或列顺序不匹配"
        )
        metadata = actual.get("metadata", {})
        assert metadata.get("row_count") == len(SMALL_ROWS), "JSON 元信息行数不匹配"
        generated_at = datetime.fromisoformat(metadata["generated_at"])
        assert generated_at.tzinfo is not None and generated_at.utcoffset() == timezone.utc.utcoffset(generated_at), (
            "JSON 生成时间不是 UTC"
        )
        assert actual["rows"][0][3] is None and actual["rows"][1][3] == ""
    else:
        expected = [
            "| 备注 | 姓名 | 编号 | 空值 |",
            "| --- | --- | --- | --- |",
            "| 上海<br>第二行 \\| &lt;同事&gt; | 林小雨 | 1 | NULL |",
            "| NULL | 周宁 | 2 |  |",
            r"| pipe \| \*\[x\]\_\` back\\path | 张青 | 3 | 普通 |",
        ]
        assert path.read_text(encoding="utf-8").splitlines() == expected, "Markdown 内容或转义不匹配"


def run_cli_exports(database: Path, output_dir: Path, app_data: Path) -> None:
    environment = {**os.environ, "SQLITE_SCOUT_DATA_DIR": str(app_data)}
    extension_by_format = {"csv": "csv", "json": "json", "markdown": "md"}
    for output_format, extension in extension_by_format.items():
        destination = output_dir / f"结果 文件.{extension}"
        completed = subprocess.run(
            [
                sys.executable,
                "-m",
                "sqlite_scout",
                "query",
                str(database),
                SMALL_SQL,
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
        stdout_path = ARTIFACTS / f"small-{output_format}-stdout.txt"
        stdout_path.write_text(completed.stdout, encoding="utf-8")
        assert completed.returncode == 0, (
            f"{output_format} CLI 导出失败，详见 {stdout_path}\n{completed.stderr}"
        )

        resolved = destination.resolve()
        required_output = (
            f"当前查询：\n{SMALL_SQL}",
            '查询参数：{"上限": 3}',
            f"导出预览：共 3 行；格式：{output_format.upper()}；文件名：{destination.name}；保存位置：{resolved}",
            f"已导出完整结果 3 行到：{resolved}",
        )
        for expected_text in required_output:
            assert expected_text in completed.stdout, (
                f"{output_format} CLI 未展示预期信息：{expected_text!r}\n{completed.stdout}"
            )
        assert destination.is_file(), f"未创建导出文件：{destination}"
        check_small_export(destination, output_format)
        print(f"CLI {output_format.upper()} 已回读：{destination}")
        print(f"CLI stdout：{stdout_path}")


def make_large_database(path: Path) -> None:
    path.unlink(missing_ok=True)
    with sqlite3.connect(path) as connection:
        connection.execute('CREATE TABLE "大结果" ("编号" INTEGER PRIMARY KEY, "内容" TEXT NOT NULL)')
        connection.executemany(
            'INSERT INTO "大结果" VALUES (?, ?)',
            ((row_number, LARGE_PAYLOAD) for row_number in range(1, LARGE_ROW_COUNT + 1)),
        )


def measure_peak_bytes(operation) -> tuple[object, int]:
    tracemalloc.start()
    try:
        result = operation()
        _, peak_bytes = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()
    return result, peak_bytes


def check_large_file(
    path: Path,
    output_format: str,
    expected_first: bytes,
    expected_last: bytes,
) -> int:
    assert path.stat().st_size > 90 * 1024 * 1024, f"大结果导出文件小于 90 MiB：{path}"

    marker = LARGE_MARKER.encode("utf-8")
    marker_count = 0
    overlap = b""
    with path.open("rb") as handle:
        while chunk := handle.read(1024 * 1024):
            data = overlap + chunk
            marker_count += data.count(marker)
            overlap = data[-(len(marker) - 1):]
        file_size = handle.tell()
        tail_size = max(len(expected_last), len(expected_first))
        handle.seek(0)
        head = handle.read(len(expected_first))
        handle.seek(max(0, file_size - tail_size))
        tail = handle.read()

    assert marker_count == LARGE_ROW_COUNT, (
        f"{output_format} 中标记数为 {marker_count}，预期 {LARGE_ROW_COUNT}"
    )
    assert head == expected_first, f"{output_format} 文件头或首行不匹配"
    assert tail.endswith(expected_last), f"{output_format} 文件尾或末行不匹配"
    if output_format == "json":
        metadata_marker = b']],"metadata":{"row_count": 100000, "generated_at": "'
        assert metadata_marker in tail, "JSON 末尾缺少导出行数或生成时间元信息"
        generated_at_text = tail.rsplit(metadata_marker, 1)[1].split(b'"', 1)[0].decode("ascii")
        generated_at = datetime.fromisoformat(generated_at_text)
        assert generated_at.tzinfo is not None and generated_at.utcoffset() == timezone.utc.utcoffset(generated_at), (
            "JSON 生成时间不是 UTC"
        )
    return file_size


def run_large_exports(database: Path) -> None:
    payload = LARGE_PAYLOAD.encode("utf-8")
    with SQLiteReader(database) as reader:
        runner = QueryRunner(reader)
        preview, preview_peak = measure_peak_bytes(lambda: runner.export_preview(LARGE_SQL))
        assert preview == {"columns": ["内容", "编号"], "row_count": LARGE_ROW_COUNT}
        assert preview_peak < 16 * 1024 * 1024, f"预览峰值内存超出 16 MiB：{preview_peak}"
        print(f"大结果预览：{preview['row_count']} 行，Python 内存峰值 {preview_peak / 1024 / 1024:.2f} MiB")

        for output_format, extension in (("csv", "csv"), ("json", "json"), ("markdown", "md")):
            destination = ARTIFACTS / f"large-100000.{extension}"
            row_count, peak_bytes = measure_peak_bytes(
                lambda: runner.export(LARGE_SQL, destination, format=output_format)
            )
            assert row_count == LARGE_ROW_COUNT, f"{output_format} 导出行数为 {row_count}"
            assert peak_bytes < 16 * 1024 * 1024, (
                f"{output_format} 写入峰值内存超出 16 MiB：{peak_bytes}"
            )

            if output_format == "csv":
                first = "\ufeff内容,编号\r\n".encode("utf-8") + payload + b",1\r\n"
                last = payload + b",100000\r\n"
            elif output_format == "json":
                first = '{"columns":["内容", "编号"],"rows":[["'.encode("utf-8") + payload + b'", 1]'
                last = b'}}\n'
            else:
                first = "| 内容 | 编号 |\n| --- | --- |\n| ".encode("utf-8") + payload + b" | 1 |\n"
                last = b"| " + payload + b" | 100000 |\n"

            file_size = check_large_file(destination, output_format, first, last)
            print(
                f"大结果 {output_format.upper()}：{row_count} 行，{file_size} 字节，"
                f"Python 内存峰值 {peak_bytes / 1024 / 1024:.2f} MiB，文件 {destination}"
            )


def main() -> int:
    ARTIFACTS.mkdir(parents=True, exist_ok=True)
    small_database = ARTIFACTS / "小型查询.sqlite"
    large_database = ARTIFACTS / "大型查询.sqlite"
    output_dir = ARTIFACTS / "查询导出 files"
    app_data = ARTIFACTS / "app-data"
    output_dir.mkdir(parents=True, exist_ok=True)
    app_data.mkdir(parents=True, exist_ok=True)

    make_small_database(small_database)
    run_cli_exports(small_database, output_dir, app_data)
    make_large_database(large_database)
    run_large_exports(large_database)
    print(f"验收产物保留在：{ARTIFACTS}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
