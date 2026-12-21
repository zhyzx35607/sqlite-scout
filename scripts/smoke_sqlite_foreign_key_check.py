#!/usr/bin/env python3
"""Verify foreign-key inspection through the installed sqlite-scout CLI."""

from __future__ import annotations

import os
from pathlib import Path
import re
import shlex
import shutil
import sqlite3
import subprocess
import tempfile


def require(condition: bool, message: str) -> None:
    if not condition:
        raise AssertionError(message)


def create_database(path: Path, setup: str) -> None:
    connection = sqlite3.connect(path)
    try:
        connection.executescript(setup)
        connection.commit()
    finally:
        connection.close()


def create_fixtures(directory: Path) -> dict[str, Path]:
    databases = {
        name: directory / f"{name}.sqlite"
        for name in ("violations", "clean", "without-rowid", "no-fk", "empty")
    }

    create_database(
        databases["violations"],
        """
        PRAGMA foreign_keys = OFF;
        """
        + """
        CREATE TABLE customers (
            customer_id INTEGER PRIMARY KEY,
            customer_name TEXT NOT NULL
        );
        CREATE TABLE orders (
            order_id INTEGER PRIMARY KEY,
            customer_id INTEGER NOT NULL REFERENCES customers(customer_id),
            order_note TEXT NOT NULL
        );
        CREATE TABLE departments (
            region_code TEXT NOT NULL,
            department_id INTEGER NOT NULL,
            department_name TEXT NOT NULL,
            PRIMARY KEY (region_code, department_id)
        );
        CREATE TABLE "人员分配" (
            assignment_id INTEGER PRIMARY KEY,
            employee_name TEXT NOT NULL,
            region_code TEXT,
            department_id INTEGER,
            FOREIGN KEY (region_code, department_id)
                REFERENCES departments(region_code, department_id)
        );
        INSERT INTO customers VALUES (1, '林晓');
        INSERT INTO orders VALUES (5001, 1, 'valid'), (5002, 999, 'missing customer');
        INSERT INTO departments VALUES ('east', 10, 'Product');
        INSERT INTO "人员分配" VALUES
            (9001, '陈默', 'east', 10),
            (9002, '李宁', 'east', 99),
            (9003, '王敏', 'east', NULL);
        """,
    )

    create_database(
        databases["clean"],
        "PRAGMA foreign_keys = ON;\n"
        + """
        CREATE TABLE customers (
            customer_id INTEGER PRIMARY KEY,
            customer_name TEXT NOT NULL
        );
        CREATE TABLE orders (
            order_id INTEGER PRIMARY KEY,
            customer_id INTEGER NOT NULL REFERENCES customers(customer_id),
            order_note TEXT NOT NULL
        );
        CREATE TABLE departments (
            region_code TEXT NOT NULL,
            department_id INTEGER NOT NULL,
            department_name TEXT NOT NULL,
            PRIMARY KEY (region_code, department_id)
        );
        CREATE TABLE assignments (
            assignment_id INTEGER PRIMARY KEY,
            employee_name TEXT NOT NULL,
            region_code TEXT,
            department_id INTEGER,
            FOREIGN KEY (region_code, department_id)
                REFERENCES departments(region_code, department_id)
        );
        INSERT INTO customers VALUES (1, '林晓');
        INSERT INTO orders VALUES (5001, 1, 'valid');
        INSERT INTO departments VALUES ('east', 10, 'Product');
        INSERT INTO assignments VALUES
            (9001, '陈默', 'east', 10),
            (9003, '王敏', 'east', NULL);
        """,
    )

    create_database(
        databases["without-rowid"],
        "PRAGMA foreign_keys = OFF;\n"
        "CREATE TABLE customers (customer_id INTEGER PRIMARY KEY);\n"
        "CREATE TABLE warehouse_items ("
        "warehouse_code TEXT NOT NULL, item_no INTEGER NOT NULL, "
        "customer_id INTEGER NOT NULL REFERENCES customers(customer_id), "
        "PRIMARY KEY (warehouse_code, item_no)) WITHOUT ROWID;\n"
        "INSERT INTO warehouse_items VALUES ('west', 71, 404);\n",
    )

    create_database(
        databases["no-fk"],
        "CREATE TABLE notes (note_id INTEGER PRIMARY KEY, body TEXT);\n"
        "INSERT INTO notes VALUES (1, 'no declared relationship');\n",
    )
    create_database(databases["empty"], "")
    return databases


def run_inspection(
    executable: Path,
    database: Path,
    environment: dict[str, str],
) -> subprocess.CompletedProcess[str]:
    original = database.read_bytes()
    command = [str(executable), "foreign-key-check", str(database)]
    print(f"$ {shlex.join(command)}")
    try:
        completed = subprocess.run(
            command,
            cwd=database.parent,
            env=environment,
            capture_output=True,
            text=True,
            encoding="utf-8",
            check=False,
            timeout=20,
        )
    finally:
        require(database.read_bytes() == original, f"检查修改了源数据库：{database.name}")
    print(f"exit code: {completed.returncode}")
    print("--- stdout ---")
    print(completed.stdout, end="" if completed.stdout.endswith("\n") else "\n")
    print("--- stderr ---")
    print(completed.stderr, end="" if completed.stderr.endswith("\n") else "\n")
    require(completed.returncode == 0, f"检查 {database.name} 失败，退出码 {completed.returncode}。")
    return completed


def require_count(output: str, count: int, label: str) -> None:
    if count == 0:
        require(
            "未发现外键引用错误。" in output
            and re.search(r"发现\s*\d+\s*条外键引用错误", output) is None,
            f"{label} 的外键引用错误计数不是 0。",
        )
        return
    require(
        re.search(rf"发现\s*{count}\s*条外键引用错误", output) is not None,
        f"{label} 的外键引用错误计数不是 {count}。",
    )


def main() -> int:
    executable_name = shutil.which("sqlite-scout")
    require(
        executable_name is not None,
        "找不到已安装的 sqlite-scout 控制台命令；请先安装项目并将入口加入 PATH。",
    )
    executable = Path(executable_name).resolve()
    temporary_parent = Path(os.environ.get("TMPDIR") or tempfile.gettempdir()).expanduser().resolve()
    require(temporary_parent.is_dir(), f"临时目录不存在：{temporary_parent}")

    with tempfile.TemporaryDirectory(
        prefix="sqlite-scout-foreign-key-check-", dir=temporary_parent
    ) as temporary:
        scratch = Path(temporary).resolve()
        databases = create_fixtures(scratch)
        environment = os.environ.copy()
        environment.pop("PYTHONPATH", None)
        environment.pop("PYTHONHOME", None)
        environment["PYTHONDONTWRITEBYTECODE"] = "1"
        environment["TMPDIR"] = str(scratch)
        environment["SQLITE_SCOUT_DATA_DIR"] = str(scratch / "app-data")
        environment["HOME"] = str(scratch / "home")

        results = {
            name: run_inspection(executable, database, environment)
            for name, database in databases.items()
        }
        violation_output = results["violations"].stdout
        require_count(violation_output, 2, "有悬空引用的数据库")
        for label in ("子表", "子字段", "外键编号", "目标表", "父字段"):
            require(f"{label}：" in violation_output, f"违规结果缺少字段标签：{label}")
        for value in (
            "orders",
            "customer_id",
            "customers",
            "子行 rowid：5002",
            "人员分配",
            "departments",
            "子行 rowid：9002",
        ):
            require(value in violation_output, f"违规结果未定位到原始记录或关系字段：{value}")
        require("region_code" in violation_output and "department_id" in violation_output, "复合外键字段未完整显示。")

        clean_output = results["clean"].stdout
        require_count(clean_output, 0, "有效引用及部分 NULL 复合外键数据库")
        require("9003" not in clean_output, "部分 NULL 复合外键不应被报告为悬空引用。")

        without_rowid_output = results["without-rowid"].stdout
        require_count(without_rowid_output, 1, "WITHOUT ROWID 数据库")
        for value in ("warehouse_items", "customer_id", "customers", "warehouse_code", "west", "item_no", "71"):
            require(value in without_rowid_output, f"WITHOUT ROWID 结果缺少主键定位信息：{value}")

        for name in ("no-fk", "empty"):
            require("外键" in results[name].stdout, f"{name} 数据库结果没有说明外键检查状态。")

    print("通过：正式 CLI 检查悬空引用、部分 NULL 复合外键、WITHOUT ROWID 主键、无外键和空数据库；每次检查前后源文件字节一致。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
