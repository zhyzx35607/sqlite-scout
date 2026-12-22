#!/usr/bin/env python3
"""用真实 SQLite 文件验证已安装结构比较 CLI 的差异、筛选和报告。"""

from __future__ import annotations

import hashlib
import os
import shutil
import sqlite3
import subprocess
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def create_database(path: Path, schema: str) -> None:
    with sqlite3.connect(path) as connection:
        connection.executescript(schema)


def run_cli(
    executable: str,
    before: Path,
    after: Path,
    environment: dict[str, str],
    *arguments: str,
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [executable, "schema-compare", str(before), str(after), *arguments],
        cwd=ROOT,
        env=environment,
        capture_output=True,
        text=True,
        check=False,
        timeout=30,
    )


def require(condition: bool, message: str) -> None:
    if not condition:
        raise AssertionError(message)


def snapshot_hashes(paths: tuple[Path, ...]) -> dict[Path, bytes]:
    return {path: hashlib.sha256(path.read_bytes()).digest() for path in paths}


def require_unchanged(hashes: dict[Path, bytes], context: str) -> None:
    for path, expected_hash in hashes.items():
        actual_hash = hashlib.sha256(path.read_bytes()).digest()
        require(actual_hash == expected_hash, f"{context}修改了数据库文件：{path.name}")


def main() -> int:
    executable = shutil.which("sqlite-scout")
    require(executable is not None, "找不到 sqlite-scout 控制台命令，请先安装项目：python -m pip install -e .")
    with tempfile.TemporaryDirectory(prefix="sqlite-scout-schema-diff-") as temporary_directory:
        scratch = Path(temporary_directory)
        environment = os.environ.copy()
        environment["TMPDIR"] = str(scratch)

        before = scratch / "升级前 数据库.sqlite"
        after = scratch / "升级后 数据库.sqlite"
        create_database(before, """
            CREATE TABLE "客户 记录" (
                "编号" INTEGER,
                "姓名" TEXT,
                "旧 字段" TEXT,
                "状态" TEXT DEFAULT '旧'
            );
            CREATE INDEX "普通 删除索引" ON "客户 记录" ("姓名");
            CREATE UNIQUE INDEX "唯一 定义索引" ON "客户 记录" ("状态");
            CREATE INDEX "普通 定义索引" ON "客户 记录" ("编号");
            CREATE TABLE "待删除 表" ("编号" INTEGER PRIMARY KEY);
            CREATE TABLE "稳定 表" ("内容" TEXT);
        """)
        create_database(after, """
            CREATE TABLE "客户 记录" (
                "编号" INTEGER PRIMARY KEY,
                "姓名" VARCHAR(40) NOT NULL DEFAULT '匿名',
                "新 字段" TEXT,
                "状态" TEXT DEFAULT '新'
            );
            CREATE UNIQUE INDEX "唯一 新增索引" ON "客户 记录" ("新 字段");
            CREATE INDEX "普通 新增索引" ON "客户 记录" ("状态");
            CREATE INDEX "唯一 定义索引" ON "客户 记录" ("状态");
            CREATE INDEX "普通 定义索引" ON "客户 记录" ("状态");
            CREATE TABLE "新增 表" ("编号" INTEGER PRIMARY KEY);
            CREATE TABLE "稳定 表" ("内容" TEXT);
        """)
        same = scratch / "相同结构.sqlite"
        create_database(same, """
            CREATE TABLE "客户 记录" (
                "编号" INTEGER,
                "姓名" TEXT,
                "旧 字段" TEXT,
                "状态" TEXT DEFAULT '旧'
            );
            CREATE INDEX "普通 删除索引" ON "客户 记录" ("姓名");
            CREATE UNIQUE INDEX "唯一 定义索引" ON "客户 记录" ("状态");
            CREATE INDEX "普通 定义索引" ON "客户 记录" ("编号");
            CREATE TABLE "待删除 表" ("编号" INTEGER PRIMARY KEY);
            CREATE TABLE "稳定 表" ("内容" TEXT);
        """)

        source_paths = (before, after, same)
        source_hashes = snapshot_hashes(source_paths)
        difference = run_cli(executable, before, after, environment)
        require(difference.returncode == 0, f"结构比较 CLI 失败：{difference.stderr}")
        for expected in (
            "【新增表】新增 表",
            "【删除表】待删除 表",
            "新增字段：新 字段：— → 新 字段，TEXT，未声明 NOT NULL",
            "删除字段：旧 字段：旧 字段，TEXT，未声明 NOT NULL → —",
            "字段属性变化：姓名：姓名，TEXT，未声明 NOT NULL → 姓名，VARCHAR(40)，非空，默认 '匿名'",
            "字段属性变化：编号：编号，INTEGER，未声明 NOT NULL → 编号，INTEGER，未声明 NOT NULL，主键(1)",
            "字段属性变化：状态：状态，TEXT，未声明 NOT NULL，默认 '旧' → 状态，TEXT，未声明 NOT NULL，默认 '新'",
            "新增索引：唯一 新增索引：— → 唯一，",
            "新增索引：普通 新增索引：— → 普通，",
            "删除索引：普通 删除索引：普通，",
            "索引定义变化：唯一 定义索引：唯一，状态 COLLATE BINARY → 普通，状态 COLLATE BINARY",
            "索引定义变化：普通 定义索引：普通，编号 COLLATE BINARY → 普通，状态 COLLATE BINARY",
            "新增 1，删除 1，结构变化 1",
        ):
            require(expected in difference.stdout, f"CLI 输出缺少或错误的结构差异：{expected}\n{difference.stdout}")
        require_unchanged(source_hashes, "比较差异时")

        filtered = run_cli(
            executable,
            before,
            after,
            environment,
            "--table",
            "客户 记录",
            "--table",
            "新增 表",
        )
        require(filtered.returncode == 0, f"指定表比较 CLI 失败：{filtered.stderr}")
        require("【字段和索引变化】客户 记录" in filtered.stdout, "指定表筛选未保留目标表")
        require("【新增表】新增 表" in filtered.stdout, "指定表筛选未保留仅在对比后存在的表")
        for excluded in ("待删除 表", "稳定 表"):
            require(excluded not in filtered.stdout, f"指定表筛选意外显示其他表：{excluded}")
        require_unchanged(source_hashes, "筛选表结构时")

        unknown = run_cli(executable, before, after, environment, "--table", "不存在 表")
        require(
            unknown.returncode == 2 and "两份数据库中均不存在指定表：不存在 表" in unknown.stderr,
            f"未知表名未得到清晰的中文错误：{unknown.stdout}{unknown.stderr}",
        )

        report_path = scratch / "结构差异 报告.md"
        reported = run_cli(
            executable,
            before,
            after,
            environment,
            "--markdown",
            str(report_path),
        )
        require(reported.returncode == 0, f"Markdown 报告导出失败：{reported.stderr}")
        report = report_path.read_text(encoding="utf-8")
        for expected in (
            "# SQLite 表结构对比报告",
            "## 字段和索引变化：客户 记录",
            "新 字段",
            "VARCHAR(40)",
            "默认 '旧'",
            "默认 '新'",
            "唯一 新增索引",
            "普通 删除索引",
            "唯一 定义索引",
            "普通 定义索引",
        ):
            require(expected in report, f"Markdown 报告缺少内容：{expected}")
        require("已导出 Markdown 结构对比报告" in reported.stdout, "CLI 未提示 Markdown 报告路径")

        identical = run_cli(executable, before, same, environment)
        require(
            identical.returncode == 0 and "两个数据库的表结构一致" in identical.stdout,
            f"相同结构未得到清晰的中文结果：{identical.stdout}{identical.stderr}",
        )

        unreadable = scratch / "不可读 数据库.sqlite"
        unreadable.write_text("不是 SQLite 数据库", encoding="utf-8")
        invalid = run_cli(executable, before, unreadable, environment)
        require(
            invalid.returncode == 2 and "结构比较失败：无法以只读方式打开数据库" in invalid.stderr,
            f"无法读取的数据库未得到清晰的中文错误：{invalid.stdout}{invalid.stderr}",
        )
        require_unchanged(source_hashes, "所有 CLI 比较完成后")
        require(
            hashlib.sha256(unreadable.read_bytes()).digest()
            == hashlib.sha256("不是 SQLite 数据库".encode("utf-8")).digest(),
            "读取错误数据库时修改了输入文件",
        )

    print("通过：正式 CLI 验证了中文空格名称、表/字段/索引差异、表筛选、无差异、Markdown 和只读保护。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
