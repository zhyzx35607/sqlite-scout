#!/usr/bin/env python3
"""用隔离创建的 SQLite 文件验证表数据差异 CLI 和 CSV 导出。"""

from __future__ import annotations

import csv
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile


ROOT = Path(__file__).resolve().parents[1]
TABLE = "商品"
KEY_COLUMNS = ("地区", "编号")
BEFORE_ROWS = [
    ("华东", 101, "旧商品", None),
    ("华北", 101, "北部商品", "旧备注"),
    ("华东", 102, "空备注", ""),
    ("华南", 103, "待删除", "记录"),
    ("华南", 104, "保持不变", "相同备注"),
]
AFTER_ROWS = [
    ("华东", 101, "新商品", "已补录"),
    ("华北", 101, "北部商品", "旧备注"),
    ("华东", 102, "空备注", None),
    ("华东", 103, "新增商品", "新记录"),
    ("华南", 104, "保持不变", "相同备注"),
]


def create_database(path: Path, rows: list[tuple[object, ...]]) -> None:
    with sqlite3.connect(path) as connection:
        connection.execute(
            'CREATE TABLE "商品" ('
            '"地区" TEXT NOT NULL, '
            '"编号" INTEGER NOT NULL, '
            '"名称" TEXT, '
            '"备注" TEXT, '
            'PRIMARY KEY ("地区", "编号"))'
        )
        connection.executemany('INSERT INTO "商品" VALUES (?, ?, ?, ?)', rows)


def digest(path: Path) -> bytes:
    return hashlib.sha256(path.read_bytes()).digest()


def require(condition: bool, message: str) -> None:
    if not condition:
        raise AssertionError(message)


def cli_environment(scratch: Path) -> dict[str, str]:
    environment = os.environ.copy()
    source_path = str(ROOT / "src")
    if environment.get("PYTHONPATH"):
        source_path = os.pathsep.join((source_path, environment["PYTHONPATH"]))
    environment["PYTHONPATH"] = source_path
    environment["SQLITE_SCOUT_DATA_DIR"] = str(scratch / "app-data")
    environment["TMPDIR"] = str(scratch)
    return environment


def run_cli(
    before: Path,
    after: Path,
    environment: dict[str, str],
    *options: str,
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [
            sys.executable,
            "-m",
            "sqlite_scout",
            "table-data-diff",
            str(before),
            str(after),
            "--before-table",
            TABLE,
            "--after-table",
            TABLE,
            "--key",
            ",".join(KEY_COLUMNS),
            *options,
        ],
        cwd=ROOT,
        env=environment,
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
        timeout=30,
    )


def read_csv(path: Path) -> list[dict[str, str]]:
    with path.open(encoding="utf-8-sig", newline="") as handle:
        return list(csv.DictReader(handle))


def verify_differences(completed: subprocess.CompletedProcess[str], output: Path) -> None:
    require(
        completed.returncode == 0,
        f"表数据差异 CLI 失败（退出码 {completed.returncode}）：\n"
        f"{completed.stdout}{completed.stderr}",
    )
    for expected in (
        "比较键：地区, 编号",
        "参与比较的公共字段：名称, 备注",
        "差异总数：新增 1，删除 1，修改 2",
        "【新增】",
        "【删除】",
        "【修改】",
        "（SQL NULL）",
        f"已导出差异 CSV：{output.resolve()}",
    ):
        require(expected in completed.stdout, f"CLI 输出缺少预期内容 {expected!r}：\n{completed.stdout}")
    require(output.is_file(), "CLI 未创建差异 CSV")

    rows = read_csv(output)
    require(rows, "差异 CSV 只有表头")
    changes = set()
    for row in rows:
        key = json.loads(row["比较键"])
        changes.add(
            (
                row["差异类型"],
                key["地区"],
                key["编号"],
                row["字段"],
                row["变化前"],
                row["变化后"],
            )
        )
    expected_changes = {
        ("新增", "华东", 103, "名称", "（该行不存在）", "新增商品"),
        ("新增", "华东", 103, "备注", "（该行不存在）", "新记录"),
        ("删除", "华南", 103, "名称", "待删除", "（该行不存在）"),
        ("删除", "华南", 103, "备注", "记录", "（该行不存在）"),
        ("修改", "华东", 101, "名称", "旧商品", "新商品"),
        ("修改", "华东", 101, "备注", "（SQL NULL）", "已补录"),
        ("修改", "华东", 102, "备注", "", "（SQL NULL）"),
    }
    require(
        expected_changes == changes,
        f"差异 CSV 内容不匹配，预期 {expected_changes!r}，实际 {changes!r}",
    )
    require(
        {row["差异类型"] for row in rows} == {"新增", "删除", "修改"},
        "差异 CSV 未包含新增、删除和修改记录",
    )


def verify_no_changes(
    completed: subprocess.CompletedProcess[str], output: Path
) -> None:
    require(
        completed.returncode == 0,
        f"相同数据比较失败（退出码 {completed.returncode}）：\n"
        f"{completed.stdout}{completed.stderr}",
    )
    require("差异总数：新增 0，删除 0，修改 0" in completed.stdout, "相同数据的差异数量不为零")
    require("（没有符合条件的差异）" in completed.stdout, "相同数据没有显示无差异提示")
    require(output.is_file() and read_csv(output) == [], "无差异 CSV 应只包含表头")


def main() -> int:
    with tempfile.TemporaryDirectory(prefix="sqlite-scout-table-data-diff-") as temporary:
        scratch = Path(temporary).resolve()
        before = scratch / "变化前.sqlite"
        after = scratch / "变化后.sqlite"
        identical = scratch / "相同数据.sqlite"
        create_database(before, BEFORE_ROWS)
        create_database(after, AFTER_ROWS)
        identical.write_bytes(before.read_bytes())

        input_hashes = {path: digest(path) for path in (before, after, identical)}
        environment = cli_environment(scratch)

        difference_csv = scratch / "差异.csv"
        difference = run_cli(before, after, environment, "--csv", str(difference_csv))
        verify_differences(difference, difference_csv)

        no_change_csv = scratch / "无差异.csv"
        no_change = run_cli(identical, before, environment, "--csv", str(no_change_csv))
        verify_no_changes(no_change, no_change_csv)

        for path, expected_hash in input_hashes.items():
            require(digest(path) == expected_hash, f"CLI 修改了输入数据库：{path.name}")

    print("通过：真实 CLI 正确比较复合键下的新增、删除、修改及 NULL/空字符串，导出 CSV；无变化结果正确且输入数据库未改变。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
