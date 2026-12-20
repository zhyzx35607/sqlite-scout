#!/usr/bin/env python3
"""通过正式 CLI 检查重复记录分组、完整原始行和源数据库只读性。"""

from __future__ import annotations

import csv
import json
from pathlib import Path
import shutil
import sqlite3
import subprocess
import tempfile


ROOT = Path(__file__).resolve().parents[1]
TABLE = "客户 资料"
EMAIL = "电子 邮件"
REGION = "所在 区域"
CSV_COLUMNS = ["表", "重复键", "出现次数", "完整组内原始行"]


def require(condition: bool, message: str) -> None:
    if not condition:
        raise AssertionError(message)


def create_database(path: Path) -> None:
    with sqlite3.connect(path) as connection:
        connection.execute(
            f'CREATE TABLE "{TABLE}" '
            f'("id" INTEGER PRIMARY KEY, "姓名" TEXT, "{EMAIL}" TEXT COLLATE NOCASE, "{REGION}" TEXT)'
        )
        connection.executemany(
            f'INSERT INTO "{TABLE}" VALUES (?, ?, ?, ?)',
            [
                (1, "林晓", "lin@example.test", "上海"),
                (2, "林明", "lin@example.test", "上海"),
                (3, "林华", "lin@example.test", "北京"),
                (4, "周宁", None, "杭州"),
                (5, "周平", None, "杭州"),
                (6, "吴敏", "case@example.test", "广州"),
                (7, "陈洁", "case@example.test", "广州"),
                (8, "郑雨", "CASE@example.test", "广州"),
                (9, "孙悦", "CASE@example.test", "广州"),
                (10, "赵平", "unique@example.test", "南京"),
            ],
        )


def run_cli(
    executable: str,
    database: Path,
    fields: tuple[str, ...],
    csv_path: Path | None = None,
) -> str:
    command = [executable, "duplicate-records", str(database), "--table", TABLE]
    for field in fields:
        command.extend(["--column", field])
    if csv_path is not None:
        command.extend(["--csv", str(csv_path)])

    completed = subprocess.run(
        command,
        cwd=ROOT,
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
    )
    if completed.returncode != 0:
        raise RuntimeError(
            f"duplicate-records CLI 执行失败（退出码 {completed.returncode}）：\n"
            f"{completed.stdout}{completed.stderr}"
        )
    return completed.stdout


def read_csv(path: Path) -> list[dict[str, str]]:
    require(path.is_file(), f"duplicate-records CLI 未生成 CSV：{path}")
    with path.open(encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        require(reader.fieldnames == CSV_COLUMNS, f"CSV 表头不正确：{reader.fieldnames!r}")
        return list(reader)


def records_for(*rows: tuple[int, str, str | None, str]) -> list[dict[str, object]]:
    return [
        {
            "原始行": {"id": row_id, "姓名": name, EMAIL: email, REGION: region},
            "主键": {"id": row_id},
        }
        for row_id, name, email, region in rows
    ]


def validate_csv(
    path: Path,
    expected: dict[tuple[object, ...], tuple[int, list[dict[str, object]]]],
) -> None:
    actual: dict[tuple[object, ...], tuple[int, list[dict[str, object]]]] = {}
    for row in read_csv(path):
        require(row["表"] == TABLE, f"CSV 表名错误：{row!r}")
        key = json.loads(row["重复键"])
        records = json.loads(row["完整组内原始行"])
        count = int(row["出现次数"])
        require(count == len(records), f"CSV 次数与完整原始行数量不一致：{row!r}")
        tuple_key = tuple(key.values())
        require(tuple_key not in actual, f"CSV 包含重复键：{key!r}")
        actual[tuple_key] = (count, records)
    require(actual == expected, f"CSV 分组、计数或完整原始行不正确：{actual!r} != {expected!r}")


def check_single_field(database: Path, scratch: Path, executable: str) -> None:
    original_database = database.read_bytes()
    csv_path = scratch / "single-field.csv"
    stdout = run_cli(executable, database, (EMAIL,), csv_path)
    require(database.read_bytes() == original_database, "单字段重复记录 CLI 修改了源数据库")
    require(f"表：{TABLE}，分组字段：{EMAIL}" in stdout, f"CLI 未报告表和字段：{stdout}")
    require("共发现 4 个重复组，涉及 9 条原始记录。" in stdout, f"CLI 重复组总数不正确：{stdout}")
    validate_csv(
        csv_path,
        {
            ("lin@example.test",): (
                3,
                records_for(
                    (1, "林晓", "lin@example.test", "上海"),
                    (2, "林明", "lin@example.test", "上海"),
                    (3, "林华", "lin@example.test", "北京"),
                ),
            ),
            (None,): (
                2,
                records_for(
                    (4, "周宁", None, "杭州"),
                    (5, "周平", None, "杭州"),
                ),
            ),
            ("case@example.test",): (
                2,
                records_for(
                    (6, "吴敏", "case@example.test", "广州"),
                    (7, "陈洁", "case@example.test", "广州"),
                ),
            ),
            ("CASE@example.test",): (
                2,
                records_for(
                    (8, "郑雨", "CASE@example.test", "广州"),
                    (9, "孙悦", "CASE@example.test", "广州"),
                ),
            ),
        },
    )
    print("单字段场景通过：BINARY 大小写区分、NULL 分组及完整原始行正确。")


def check_multiple_fields(database: Path, scratch: Path, executable: str) -> None:
    original_database = database.read_bytes()
    csv_path = scratch / "multiple-fields.csv"
    stdout = run_cli(executable, database, (EMAIL, REGION), csv_path)
    require(database.read_bytes() == original_database, "多字段重复记录 CLI 修改了源数据库")
    require(
        f"表：{TABLE}，分组字段：{EMAIL}、{REGION}" in stdout,
        f"CLI 未报告复合分组字段：{stdout}",
    )
    require("共发现 4 个重复组，涉及 8 条原始记录。" in stdout, f"CLI 复合重复组总数不正确：{stdout}")
    validate_csv(
        csv_path,
        {
            ("lin@example.test", "上海"): (
                2,
                records_for(
                    (1, "林晓", "lin@example.test", "上海"),
                    (2, "林明", "lin@example.test", "上海"),
                ),
            ),
            (None, "杭州"): (
                2,
                records_for(
                    (4, "周宁", None, "杭州"),
                    (5, "周平", None, "杭州"),
                ),
            ),
            ("case@example.test", "广州"): (
                2,
                records_for(
                    (6, "吴敏", "case@example.test", "广州"),
                    (7, "陈洁", "case@example.test", "广州"),
                ),
            ),
            ("CASE@example.test", "广州"): (
                2,
                records_for(
                    (8, "郑雨", "CASE@example.test", "广州"),
                    (9, "孙悦", "CASE@example.test", "广州"),
                ),
            ),
        },
    )
    print("多字段场景通过：复合键、NULL 分组及完整原始行正确。")


def check_no_duplicates(database: Path, executable: str) -> None:
    original_database = database.read_bytes()
    stdout = run_cli(executable, database, ("id",))
    require(database.read_bytes() == original_database, "无重复记录 CLI 修改了源数据库")
    require("没有重复记录。" in stdout, f"无重复记录场景提示不正确：{stdout}")
    print("无重复场景通过：CLI 正确报告没有重复记录。")


def main() -> int:
    executable = shutil.which("sqlite-scout")
    if executable is None:
        raise RuntimeError(
            "找不到 sqlite-scout console entry point；请先运行 `python -m pip install .`，"
            "再执行此 smoke 脚本。"
        )

    help_result = subprocess.run(
        [executable, "duplicate-records", "--help"],
        cwd=ROOT,
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
    )
    require(help_result.returncode == 0, f"duplicate-records 帮助调用失败：{help_result.stderr}")
    help_text = " ".join(help_result.stdout.split())
    require("多个 NULL 值会归为同一组" in help_text, "CLI 帮助未说明 NULL 分组语义")
    require("A 与 a 分属不同组" in help_text, "CLI 帮助未说明大小写分组语义")

    with tempfile.TemporaryDirectory(prefix="sqlite-scout-duplicate-records-") as temporary:
        scratch = Path(temporary)
        database = scratch / "duplicate-records.sqlite"
        create_database(database)
        check_single_field(database, scratch, executable)
        check_multiple_fields(database, scratch, executable)
        check_no_duplicates(database, executable)

    print("重复记录 CLI 冒烟测试全部通过。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
