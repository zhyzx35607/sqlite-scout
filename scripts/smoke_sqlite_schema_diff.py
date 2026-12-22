#!/usr/bin/env python3
"""通过已安装的正式 CLI 验证单表 SQLite 结构差异和只读行为。"""

from __future__ import annotations

import hashlib
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile


ROOT = Path(__file__).resolve().parents[1]


def is_within(path: Path, directory: Path) -> bool:
    try:
        path.resolve().relative_to(directory.resolve())
    except ValueError:
        return False
    return True


def require(condition: bool, message: str) -> None:
    if not condition:
        raise AssertionError(message)


def run(command: list[str], *, cwd: Path, environment: dict[str, str], label: str) -> str:
    completed = subprocess.run(
        command,
        cwd=cwd,
        env=environment,
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
        timeout=30,
    )
    if completed.returncode != 0:
        raise RuntimeError(
            f"{label}失败（退出码 {completed.returncode}）：\n"
            f"{completed.stdout}{completed.stderr}"
        )
    return completed.stdout


def main() -> int:
    executable = shutil.which("sqlite-scout")
    require(executable is not None, "找不到已安装的 sqlite-scout，请先按 README.md 安装项目。")
    executable_path = Path(executable).resolve()
    require(not is_within(executable_path, ROOT), "sqlite-scout 指向源码目录，未使用安装后的正式命令。")

    temporary_parent = Path(tempfile.gettempdir()).resolve()
    require(not is_within(temporary_parent, ROOT), "TMPDIR 必须位于源码目录之外。")
    with tempfile.TemporaryDirectory(
        prefix="sqlite-scout-schema-diff-", dir=temporary_parent
    ) as temporary:
        scratch = Path(temporary).resolve()
        caller = scratch / "仓库外命令目录"
        fixture_dir = caller / "examples" / "schema_diff"
        caller.mkdir(parents=True)

        environment = os.environ.copy()
        environment.pop("PYTHONPATH", None)
        environment.pop("PYTHONHOME", None)
        environment["TMPDIR"] = str(scratch)
        environment["HOME"] = str(scratch / "home")
        environment["XDG_CONFIG_HOME"] = str(scratch / "config")
        environment["XDG_DATA_HOME"] = str(scratch / "data")
        environment["SQLITE_SCOUT_DATA_DIR"] = str(scratch / "app-data")
        for variable in ("HOME", "XDG_CONFIG_HOME", "XDG_DATA_HOME", "SQLITE_SCOUT_DATA_DIR"):
            Path(environment[variable]).mkdir(parents=True, exist_ok=True)

        installed_module = run(
            [sys.executable, "-c", "import sqlite_scout; print(sqlite_scout.__file__)"],
            cwd=caller,
            environment=environment,
            label="检查已安装模块",
        ).strip()
        require(
            not is_within(Path(installed_module), ROOT),
            f"导入模块来自源码目录而非安装环境：{installed_module}",
        )

        run(
            [
                sys.executable,
                str(ROOT / "examples" / "schema_diff" / "create_demo.py"),
                str(fixture_dir),
            ],
            cwd=caller,
            environment=environment,
            label="生成合成 SQLite 样例",
        )
        before = fixture_dir / "before.db"
        after = fixture_dir / "after.db"
        original_hashes = {
            path: hashlib.sha256(path.read_bytes()).digest() for path in (before, after)
        }

        help_output = run(
            [executable, "schema-diff", "--help"],
            cwd=caller,
            environment=environment,
            label="检查正式 CLI 帮助",
        )
        require("变化前数据库" in help_output, "CLI 帮助未说明变化前数据库参数。")
        require("变化后数据库" in help_output, "CLI 帮助未说明变化后数据库参数。")

        command = [
            executable,
            "schema-diff",
            "examples/schema_diff/before.db",
            "examples/schema_diff/after.db",
            "--table",
            "orders",
        ]
        report = run(command, cwd=caller, environment=environment, label="比较 orders 表结构")
        expected = (
            "对比前：",
            "对比后：",
            "【字段和索引变化】orders",
            "新增字段：created_at：— → created_at，TEXT，非空，默认 CURRENT_TIMESTAMP",
            "删除字段：legacy_note：legacy_note，TEXT，未声明 NOT NULL → —",
            "字段属性变化：customer_id：customer_id，INTEGER，非空 → customer_id，INTEGER，未声明 NOT NULL",
            "字段属性变化：amount：amount，INTEGER，非空，默认 0 → amount，DECIMAL(10, 2)，未声明 NOT NULL，默认 0.00",
            "字段属性变化：tenant_id：tenant_id，INTEGER，非空，主键(1) → tenant_id，INTEGER，非空，主键(2)",
            "字段属性变化：order_id：order_id，INTEGER，非空，主键(2) → order_id，INTEGER，非空，主键(1)",
            "索引定义变化：idx_orders_lookup：普通，customer_id COLLATE BINARY, amount COLLATE BINARY 降序 → 唯一，amount COLLATE BINARY, customer_id COLLATE BINARY 降序",
            "删除索引：idx_orders_legacy：普通，legacy_note COLLATE BINARY → —",
            "新增索引：idx_orders_amount_expression：— → 非唯一，表达式索引，表达式 COLLATE BINARY，定义 SQL：CREATE INDEX idx_orders_amount_expression ON orders(abs(amount))",
            "新增索引：idx_orders_created_partial：— → 非唯一，created_at COLLATE BINARY，部分索引，定义 SQL：CREATE INDEX idx_orders_created_partial",
        )
        for text in expected:
            require(text in report, f"正式 CLI 输出缺少预期变化“{text}”：\n{report}")

        index_lines = [
            line for line in report.splitlines()
            if "idx_orders_amount_expression" in line or "idx_orders_created_partial" in line
        ]
        require(len(index_lines) == 2, "表达式索引或部分索引未分别显示。")
        require(
            all("普通" not in line and "非唯一" in line for line in index_lines),
            "表达式索引或部分索引被误报为普通索引。",
        )
        require("普通，customer_id" in report and "唯一，amount" in report,
                "索引唯一性或索引列顺序变化未显示。")

        identical = run(
            [executable, "schema-diff", str(before), str(after), "--table", "stable_records"],
            cwd=caller,
            environment=environment,
            label="比较结构相同的表",
        )
        require("两个数据库的表结构一致" in identical, "结构相同时未显示明确结果。")

        for table, expected_status in (("old_archive", "【删除表】old_archive"),
                                       ("new_archive", "【新增表】new_archive")):
            output = run(
                [executable, "schema-diff", str(before), str(after), "--table", table],
                cwd=caller,
                environment=environment,
                label=f"检查单侧表 {table}",
            )
            require(expected_status in output, f"单侧表未显示明确结果：\n{output}")

        for path, expected_hash in original_hashes.items():
            require(
                hashlib.sha256(path.read_bytes()).digest() == expected_hash,
                f"正式 CLI 修改了输入数据库：{path.name}",
            )

        print("通过：已安装 CLI 从源码目录外核对字段、复合主键、索引和单侧表；输入文件未改变。")
        print("实际命令：sqlite-scout schema-diff examples/schema_diff/before.db "
              "examples/schema_diff/after.db --table orders")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
