#!/usr/bin/env python3
"""在仓库外通过已安装的 ``sqlite-scout`` 验证键控表数据差异。"""

from __future__ import annotations

import hashlib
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
TABLE = "订单"
KEY = "门店,单号"

BEFORE_ROWS = (
    ("华东", 101, "旧商品", None, 0),
    ("华北", 101, "北部商品", "旧备注", 7),
    ("华东", 102, "空备注", "", 0),
    ("华南", 103, "待删除", "记录", 3),
    ("华南", 104, "保持不变", "相同备注", 9),
)
AFTER_ROWS = (
    ("华南", 104, "保持不变", "相同备注", 9),
    ("华东", 105, "新增商品", "新记录", 0),
    ("华北", 101, "北部商品", "旧备注", 7),
    ("华东", 102, "空备注", None, 0),
    ("华东", 101, "新商品", "", 1),
)


def require(condition: bool, message: str) -> None:
    if not condition:
        raise AssertionError(message)


def create_database(
    path: Path,
    rows: tuple[tuple[object, ...], ...],
    *,
    primary_key: bool = True,
) -> None:
    """创建本次冒烟使用的输入数据库。"""

    with sqlite3.connect(path) as connection:
        constraint = ', PRIMARY KEY ("门店", "单号")' if primary_key else ""
        connection.execute(
            'CREATE TABLE "订单" ('
            '"门店" TEXT, "单号" INTEGER, "商品" TEXT, '
            '"备注" TEXT, "库存" INTEGER'
            f"{constraint})"
        )
        connection.executemany('INSERT INTO "订单" VALUES (?, ?, ?, ?, ?)', rows)


def digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def run_cli(
    executable: str,
    before: Path,
    after: Path,
    environment: dict[str, str],
    *options: str,
    cwd: Path,
    include_key: bool = True,
) -> subprocess.CompletedProcess[str]:
    key_options = ["--key", KEY] if include_key else []
    command = [
        executable,
        "diff-data",
        str(before),
        str(after),
        "--table",
        TABLE,
        *key_options,
        *options,
    ]
    print("命令：" + shlex.join(command), flush=True)
    return subprocess.run(
        command,
        cwd=cwd,
        env=environment,
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
        timeout=30,
    )


def show_result(label: str, result: subprocess.CompletedProcess[str]) -> None:
    print(f"\n--- {label}（退出码 {result.returncode}）---", flush=True)
    if result.stdout:
        print(result.stdout, end="" if result.stdout.endswith("\n") else "\n")
    if result.stderr:
        print("标准错误：")
        print(result.stderr, end="" if result.stderr.endswith("\n") else "\n")


def verify_unchanged(original: dict[Path, str]) -> None:
    for path, expected in original.items():
        require(digest(path) == expected, f"CLI 修改了输入数据库：{path}")


def verify_full_report(result: subprocess.CompletedProcess[str]) -> None:
    details = result.stdout + result.stderr
    require(result.returncode == 0, f"完整差异比较失败：\n{details}")
    for expected in (
        "比较键：门店, 单号",
        "记录总数：变化前 5，变化后 5",
        "差异总数：新增 1，删除 1，修改 2",
        "【新增】",
        "【删除】",
        "【修改】",
        "备注：（SQL NULL） → （空字符串）",
        "备注：（空字符串） → （SQL NULL）",
        "库存：0 → 1",
    ):
        require(expected in result.stdout, f"完整报告缺少 {expected!r}：\n{details}")


def verify_reordered_report(result: subprocess.CompletedProcess[str]) -> None:
    details = result.stdout + result.stderr
    require(result.returncode == 0, f"顺序变化比较失败：\n{details}")
    require("记录总数：变化前 5，变化后 5" in result.stdout, "顺序变化的行数摘要不正确")
    require("差异总数：新增 0，删除 0，修改 0" in result.stdout, "重新排序被误报为差异")
    require("数据一致" in result.stdout, "重新排序比较没有显示数据一致")
    require("【新增】" not in result.stdout and "【删除】" not in result.stdout, "顺序变化产生增删明细")


def verify_limited_report(result: subprocess.CompletedProcess[str], limit: int) -> None:
    details = result.stdout + result.stderr
    require(result.returncode == 0, f"--limit 比较失败：\n{details}")
    require("记录总数：变化前 5，变化后 5" in result.stdout, "--limit 改变了完整记录数量")
    require("差异总数：新增 1，删除 1，修改 2" in result.stdout, "--limit 改变了完整差异数量")
    shown_records = re.findall(r"^【(?:新增|删除|修改)】", result.stdout, re.MULTILINE)
    require(len(shown_records) == limit, f"--limit {limit} 显示了 {len(shown_records)} 条明细")
    require(
        "明细已截断" in result.stdout or f"仅显示前 {limit} 条" in result.stdout,
        f"--limit 未明确提示明细已截断：\n{details}",
    )


def verify_invalid_key(result: subprocess.CompletedProcess[str], label: str, *terms: str) -> None:
    details = result.stdout + result.stderr
    require(result.returncode == 2, f"{label} 应返回退出码 2：\n{details}")
    require(all(term in details for term in terms), f"{label} 缺少明确错误信息：\n{details}")


def main() -> int:
    executable = shutil.which("sqlite-scout")
    require(
        executable is not None,
        "未找到已安装的 sqlite-scout 命令，请先安装项目并将入口加入 PATH。",
    )

    temporary_parent = Path(tempfile.gettempdir()).resolve()
    require(not temporary_parent.is_relative_to(ROOT), "临时目录必须位于仓库外。")
    with tempfile.TemporaryDirectory(
        prefix="sqlite-scout-diff-data-", dir=temporary_parent
    ) as temporary:
        scratch = Path(temporary).resolve()
        workdir = scratch / "workdir"
        workdir.mkdir()
        before = scratch / "变化前.sqlite"
        after = scratch / "变化后.sqlite"
        reordered = scratch / "仅顺序变化.sqlite"
        duplicate_before = scratch / "重复键-变化前.sqlite"
        duplicate_after = scratch / "重复键-变化后.sqlite"
        null_before = scratch / "NULL键-变化前.sqlite"
        null_after = scratch / "NULL键-变化后.sqlite"

        create_database(before, BEFORE_ROWS)
        create_database(after, AFTER_ROWS)
        create_database(reordered, tuple(reversed(BEFORE_ROWS)))
        create_database(
            duplicate_before,
            (("华东", 1, "第一行", None, 0), ("华东", 1, "重复行", None, 0)),
            primary_key=False,
        )
        create_database(
            duplicate_after,
            (("华东", 1, "第一行", None, 0),),
            primary_key=False,
        )
        create_database(
            null_before,
            ((None, 1, "空键", None, 0),),
            primary_key=False,
        )
        create_database(
            null_after,
            (("华东", 1, "正常键", None, 0),),
            primary_key=False,
        )

        inputs = (
            before,
            after,
            reordered,
            duplicate_before,
            duplicate_after,
            null_before,
            null_after,
        )
        original_hashes = {path: digest(path) for path in inputs}
        environment = os.environ.copy()
        environment.pop("PYTHONPATH", None)
        environment.pop("PYTHONHOME", None)
        environment["TMPDIR"] = str(scratch)
        environment["SQLITE_SCOUT_DATA_DIR"] = str(scratch / "app-data")
        print(f"已安装入口：{executable}\n仓库外工作目录：{workdir}", flush=True)

        help_result = subprocess.run(
            [executable, "diff-data", "--help"],
            cwd=workdir,
            env=environment,
            capture_output=True,
            text=True,
            encoding="utf-8",
            check=False,
            timeout=30,
        )
        show_result("diff-data 帮助", help_result)
        require(help_result.returncode == 0, f"diff-data 帮助失败：\n{help_result.stderr}")
        require("--limit" in help_result.stdout, f"diff-data 帮助缺少 --limit：\n{help_result.stdout}")

        default = run_cli(executable, before, after, environment, cwd=workdir, include_key=False)
        show_result("默认复合主键及新增、删除、修改", default)
        verify_full_report(default)
        verify_unchanged(original_hashes)

        full = run_cli(executable, before, after, environment, cwd=workdir)
        show_result("显式复合键、NULL/空字符串及新增、删除、修改", full)
        verify_full_report(full)
        verify_unchanged(original_hashes)

        limited = run_cli(executable, before, after, environment, "--limit", "2", cwd=workdir)
        show_result("--limit 2 明细截断", limited)
        verify_limited_report(limited, 2)
        verify_unchanged(original_hashes)

        same = run_cli(executable, before, reordered, environment, cwd=workdir)
        show_result("仅改变插入顺序", same)
        verify_reordered_report(same)
        verify_unchanged(original_hashes)

        duplicate = run_cli(executable, duplicate_before, duplicate_after, environment, cwd=workdir)
        show_result("显式复合键重复", duplicate)
        verify_invalid_key(duplicate, "重复键", "重复", "门店", "单号")
        verify_unchanged(original_hashes)

        null_key = run_cli(executable, null_before, null_after, environment, cwd=workdir)
        show_result("显式复合键包含 NULL", null_key)
        verify_invalid_key(null_key, "NULL 键", "NULL", "门店")
        verify_unchanged(original_hashes)

    print(
        "通过：已安装 sqlite-scout 的 diff-data 真实子进程验证了复合键、增删改、"
        "行顺序、NULL/空字符串、--limit、重复键、NULL 键和输入数据库 SHA-256 不变。"
    )
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except AssertionError as error:
        print(f"失败：{error}", file=sys.stderr)
        raise SystemExit(1)
