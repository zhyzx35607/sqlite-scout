#!/usr/bin/env python3
"""用隔离创建的 SQLite 文件验证表数据差异 CLI 和 CSV 导出。"""

from __future__ import annotations

from collections import Counter
import csv
import hashlib
import json
import os
from pathlib import Path
import shutil
import sqlite3
import subprocess
import sys
import tempfile


ROOT = Path(__file__).resolve().parents[1]
TABLE = "商品"
KEY_COLUMNS = ("地区", "编号")
BEFORE_ROWS = [
    ("华东", 101, "旧商品", None, 0),
    ("华北", 101, "北部商品", "旧备注", 7),
    ("华东", 102, "空备注", "", 0),
    ("华南", 103, "待删除", "记录", 3),
    ("华南", 104, "保持不变", "相同备注", 9),
]
AFTER_ROWS = [
    ("华东", 101, "新商品", "已补录", 1),
    ("华北", 101, "北部商品", "旧备注", 7),
    ("华东", 102, "空备注", None, 0),
    ("华东", 103, "新增商品", "新记录", 0),
    ("华南", 104, "保持不变", "相同备注", 9),
]


def create_database(
    path: Path,
    rows: list[tuple[object, ...]] = (),
    *,
    primary_key: bool = True,
    note_type: str = "TEXT",
) -> None:
    with sqlite3.connect(path) as connection:
        key_constraint = ', PRIMARY KEY ("地区", "编号")' if primary_key else ""
        connection.execute(
            'CREATE TABLE "商品" ('
            '"地区" TEXT NOT NULL, '
            '"编号" INTEGER NOT NULL, '
            '"名称" TEXT, '
            f'"备注" {note_type}, '
            '"库存" INTEGER'
            f'{key_constraint})'
        )
        if rows:
            connection.executemany('INSERT INTO "商品" VALUES (?, ?, ?, ?, ?)', rows)


def digest(path: Path) -> bytes:
    return hashlib.sha256(path.read_bytes()).digest()


def require(condition: bool, message: str) -> None:
    if not condition:
        raise AssertionError(message)


def cli_environment(scratch: Path) -> dict[str, str]:
    environment = os.environ.copy()
    environment["SQLITE_SCOUT_DATA_DIR"] = str(scratch / "app-data")
    environment["TMPDIR"] = str(scratch)
    return environment


def run_cli(
    executable: str,
    before: Path,
    after: Path,
    environment: dict[str, str],
    *options: str,
    include_key: bool = True,
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [
            executable,
            "table-data-diff",
            str(before),
            str(after),
            "--table",
            TABLE,
            *(["--key", ",".join(KEY_COLUMNS)] if include_key else []),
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
    with output.open(encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        require(
            reader.fieldnames == ["差异类型", "比较键", "字段", "变化前", "变化后"],
            f"差异 CSV 表头不正确：{reader.fieldnames!r}",
        )
    changes = []
    for row in rows:
        key = json.loads(row["比较键"])
        changes.append(
            (
                row["差异类型"],
                key["地区"],
                key["编号"],
                row["字段"],
                row["变化前"],
                row["变化后"],
            )
        )
    expected_changes = [
        ("新增", "华东", 103, "名称", "（该行不存在）", "新增商品"),
        ("新增", "华东", 103, "备注", "（该行不存在）", "新记录"),
        ("新增", "华东", 103, "库存", "（该行不存在）", "0"),
        ("删除", "华南", 103, "名称", "待删除", "（该行不存在）"),
        ("删除", "华南", 103, "备注", "记录", "（该行不存在）"),
        ("删除", "华南", 103, "库存", "3", "（该行不存在）"),
        ("修改", "华东", 101, "名称", "旧商品", "新商品"),
        ("修改", "华东", 101, "备注", "（SQL NULL）", "已补录"),
        ("修改", "华东", 101, "库存", "0", "1"),
        ("修改", "华东", 102, "备注", "", "（SQL NULL）"),
    ]
    require(
        Counter(expected_changes) == Counter(changes),
        f"差异 CSV 内容不匹配，预期 {expected_changes!r}，实际 {changes!r}",
    )
    require(
        {row["差异类型"] for row in rows} == {"新增", "删除", "修改"},
        "差异 CSV 未包含新增、删除和修改记录",
    )
    require(
        all(json.loads(row["比较键"])["编号"] != 101 or json.loads(row["比较键"])["地区"] == "华东" for row in rows),
        "复合键比较错误地将华北的编号 101 与华东记录匹配",
    )
    require(
        not any(
            json.loads(row["比较键"])
            in ({"地区": "华北", "编号": 101}, {"地区": "华南", "编号": 104})
            for row in rows
        ),
        "差异 CSV 错误地包含未变化的复合键记录",
    )


def verify_cli_error(
    completed: subprocess.CompletedProcess[str], expected_message: str, label: str
) -> None:
    require(
        completed.returncode == 2,
        f"{label} 应以退出码 2 失败，实际为 {completed.returncode}：\n"
        f"{completed.stdout}{completed.stderr}",
    )
    require(
        expected_message in completed.stderr,
        f"{label} 未报告 {expected_message!r}：\n{completed.stderr}",
    )


def verify_unchanged_inputs(
    input_hashes: dict[Path, bytes],
) -> None:
    for path, expected_hash in input_hashes.items():
        require(digest(path) == expected_hash, f"CLI 修改了输入数据库：{path.name}")


def report_cli_output(label: str, completed: subprocess.CompletedProcess[str]) -> None:
    print(f"\n--- {label}（退出码 {completed.returncode}）---")
    print("命令：" + " ".join(completed.args))
    if completed.stdout:
        print(completed.stdout, end="" if completed.stdout.endswith("\n") else "\n")
    if completed.stderr:
        print("标准错误：")
        print(completed.stderr, end="" if completed.stderr.endswith("\n") else "\n")


def verify_no_changes(
    completed: subprocess.CompletedProcess[str], output: Path
) -> None:
    require(
        completed.returncode == 0,
        f"相同数据比较失败（退出码 {completed.returncode}）：\n"
        f"{completed.stdout}{completed.stderr}",
    )
    require("差异总数：新增 0，删除 0，修改 0" in completed.stdout, "相同数据的差异数量不为零")
    require("数据一致" in completed.stdout, "相同数据没有显示无差异提示")
    require(output.is_file(), "CLI 未创建无差异 CSV")
    with output.open(encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        require(
            reader.fieldnames == ["差异类型", "比较键", "字段", "变化前", "变化后"],
            f"无差异 CSV 表头不正确：{reader.fieldnames!r}",
        )
        require(list(reader) == [], "无差异 CSV 不应包含数据行")


def main() -> int:
    executable = shutil.which("sqlite-scout")
    if executable is None:
        print(
            "未找到已安装的 sqlite-scout 命令；请先运行 python -m pip install .。",
            file=sys.stderr,
        )
        return 2

    help_result = subprocess.run(
        [executable, "table-data-diff", "--help"],
        cwd=ROOT,
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
        timeout=30,
    )
    require(help_result.returncode == 0, f"CLI 帮助失败：\n{help_result.stderr}")
    require(
        "默认比较除比较键外的全部公共字段" in help_result.stdout,
        f"CLI 帮助未说明默认比较字段：\n{help_result.stdout}",
    )

    with tempfile.TemporaryDirectory(prefix="sqlite-scout-table-data-diff-") as temporary:
        scratch = Path(temporary).resolve()
        before = scratch / "变化前.sqlite"
        after = scratch / "变化后.sqlite"
        identical = scratch / "相同数据.sqlite"
        missing_before = scratch / "缺少主键-变化前.sqlite"
        missing_after = scratch / "缺少主键-变化后.sqlite"
        incompatible = scratch / "不兼容结构.sqlite"
        create_database(before, BEFORE_ROWS)
        create_database(after, AFTER_ROWS)
        create_database(identical, list(reversed(BEFORE_ROWS)))
        create_database(missing_before, primary_key=False)
        create_database(missing_after, primary_key=False)
        create_database(incompatible, note_type="INTEGER")

        inputs = (
            before,
            after,
            identical,
            missing_before,
            missing_after,
            incompatible,
        )
        input_hashes = {path: digest(path) for path in inputs}
        environment = cli_environment(scratch)
        completed_commands = []
        completed_commands.append(("正式 CLI 帮助", help_result))

        difference_csv = scratch / "差异.csv"
        difference = run_cli(
            executable, before, after, environment, "--csv", str(difference_csv)
        )
        verify_differences(difference, difference_csv)
        completed_commands.append(("新增、删除、修改与复合键 CSV", difference))
        verify_unchanged_inputs(input_hashes)

        no_change_csv = scratch / "无差异.csv"
        no_change = run_cli(
            executable, identical, before, environment, "--csv", str(no_change_csv)
        )
        verify_no_changes(no_change, no_change_csv)
        completed_commands.append(("无差异 CSV", no_change))
        verify_unchanged_inputs(input_hashes)

        missing_pk = run_cli(
            executable, missing_before, missing_after, environment, include_key=False
        )
        verify_cli_error(missing_pk, "数据库未声明主键", "缺少主键")
        completed_commands.append(("缺少主键", missing_pk))
        verify_unchanged_inputs(input_hashes)

        schema_mismatch = run_cli(
            executable, before, incompatible, environment
        )
        verify_cli_error(schema_mismatch, "类型亲和性不兼容", "不兼容结构")
        completed_commands.append(("不兼容结构", schema_mismatch))
        verify_unchanged_inputs(input_hashes)

        for label, completed in completed_commands:
            report_cli_output(label, completed)

    print(
        "通过：已安装 CLI 的新增、删除、修改、未变化行、复合键、"
        "SQL NULL/空字符串/数值零、无差异、缺少主键和不兼容结构验证；"
        "所有输入数据库 SHA-256 均未改变。"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
