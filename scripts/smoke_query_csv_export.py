#!/usr/bin/env python3
"""通过真实 CLI 查询 SQLite，并回读校验完整 CSV 导出。"""

from __future__ import annotations

import csv
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile


ROOT = Path(__file__).resolve().parents[1]
SQL = 'SELECT "编号", "姓名", "备注" FROM "记录" WHERE "编号" <= :上限 ORDER BY "编号"'
COLUMNS = ["编号", "姓名", "备注"]
ROWS = [
    [1, '林, "小雨"', "第一行\n第二行"],
    [2, "周宁", None],
    [3, "张青", ""],
]


def create_database(path: Path) -> None:
    with sqlite3.connect(path) as connection:
        connection.execute('CREATE TABLE "记录" ("编号" INTEGER, "姓名" TEXT, "备注" TEXT)')
        connection.executemany('INSERT INTO "记录" VALUES (?, ?, ?)', ROWS)


def main() -> int:
    with tempfile.TemporaryDirectory(prefix="sqlite-scout-csv-smoke-") as temporary:
        scratch = Path(temporary)
        database = scratch / "测试数据库.sqlite"
        create_database(database)

        environment = os.environ.copy()
        source_path = str(ROOT / "src")
        if environment.get("PYTHONPATH"):
            source_path = os.pathsep.join((source_path, environment["PYTHONPATH"]))
        environment["PYTHONPATH"] = source_path
        environment["SQLITE_SCOUT_DATA_DIR"] = str(scratch / "app-data")
        environment["TMPDIR"] = str(scratch)

        for label, upper_bound, expected_rows in (
            ("完整结果", len(ROWS), ROWS),
            ("空结果", 0, []),
        ):
            destination = scratch / f"{label}.csv"
            completed = subprocess.run(
                [
                    sys.executable,
                    "-m",
                    "sqlite_scout",
                    "query",
                    str(database),
                    SQL,
                    "--param",
                    f"上限={upper_bound}",
                    "--page-size",
                    "1",
                    "--csv",
                    str(destination),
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
                    f"{label} CSV 导出失败（退出码 {completed.returncode}）：\n"
                    f"{completed.stdout}{completed.stderr}"
                )
            with destination.open(encoding="utf-8-sig", newline="") as handle:
                exported_rows = list(csv.reader(handle))
            expected_csv = [COLUMNS, *[
                ["" if value is None else str(value) for value in row]
                for row in expected_rows
            ]]
            assert exported_rows == expected_csv, (
                f"{label} CSV 回读结果不匹配：\n预期：{expected_csv!r}\n实际：{exported_rows!r}"
            )
            print(f"CLI CSV {label}回读校验通过：{len(expected_rows)} 行。")

        invalid_destination = scratch / "无效查询.csv"
        invalid_result = subprocess.run(
            [
                sys.executable,
                "-m",
                "sqlite_scout",
                "query",
                str(database),
                'SELECT * FROM "不存在的表"',
                "--csv",
                str(invalid_destination),
            ],
            cwd=ROOT,
            env=environment,
            capture_output=True,
            text=True,
            encoding="utf-8",
            check=False,
        )
        if invalid_result.returncode == 0:
            raise RuntimeError("无效查询意外成功。")
        if "错误：" not in invalid_result.stderr:
            raise RuntimeError(
                f"无效查询没有给出中文错误提示：\n{invalid_result.stdout}{invalid_result.stderr}"
            )
        if invalid_destination.exists():
            raise RuntimeError("无效查询意外创建了 CSV 文件。")
        print("CLI CSV 无效查询中文错误提示校验通过。")

    print("SQLite 查询 CSV 导出 smoke test 通过。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
