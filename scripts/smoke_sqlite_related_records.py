#!/usr/bin/env python3
"""Exercise the installed related-record CLI against an isolated SQLite fixture."""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import shlex
import shutil
import sqlite3
import subprocess
import sys
import tempfile
from typing import Any


ROOT = Path(__file__).resolve().parents[1]


def require(condition: bool, message: str) -> None:
    if not condition:
        raise AssertionError(message)


def run(
    command: list[str], *, cwd: Path, env: dict[str, str], label: str, timeout: int = 120
) -> subprocess.CompletedProcess[str]:
    print(f"{label}……", flush=True)
    completed = subprocess.run(
        command,
        cwd=cwd,
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
        timeout=timeout,
    )
    if completed.returncode != 0:
        raise RuntimeError(
            f"{label} 失败（退出码 {completed.returncode}）：\n"
            f"{completed.stdout}{completed.stderr}"
        )
    return completed


def create_database(path: Path) -> None:
    with sqlite3.connect(path) as connection:
        connection.executescript(
            """
            PRAGMA foreign_keys = OFF;
            CREATE TABLE customers (
                region TEXT NOT NULL,
                customer_no INTEGER NOT NULL,
                name TEXT NOT NULL,
                PRIMARY KEY (region, customer_no)
            );
            CREATE TABLE products (
                id INTEGER PRIMARY KEY,
                name TEXT NOT NULL
            );
            CREATE TABLE orders (
                id INTEGER PRIMARY KEY,
                customer_region TEXT,
                customer_no INTEGER,
                product_id INTEGER,
                note TEXT NOT NULL,
                FOREIGN KEY (customer_region, customer_no)
                    REFERENCES customers(region, customer_no),
                FOREIGN KEY (product_id) REFERENCES products(id)
            );
            CREATE TABLE order_lines (
                id INTEGER PRIMARY KEY,
                order_id INTEGER NOT NULL REFERENCES orders(id),
                marker TEXT NOT NULL
            );
            INSERT INTO customers VALUES
                ('north', 10, 'target-customer'),
                ('south', 20, 'other-customer'),
                ('west', 99, 'unreferenced-customer');
            INSERT INTO products VALUES
                (30, 'target-product'),
                (31, 'other-product');
            INSERT INTO orders VALUES
                (100, 'north', 10, 30, 'target-order'),
                (101, 'south', 20, 31, 'other-order'),
                (102, NULL, NULL, NULL, 'null-foreign-keys'),
                (103, 'missing', 999, 999, 'dangling-foreign-keys');
            """
        )
        connection.executemany(
            "INSERT INTO order_lines VALUES (?, 100, ?)",
            [(index, f"target-line-{index:02d}") for index in range(1, 24)],
        )
        connection.execute(
            "INSERT INTO order_lines VALUES (?, 101, ?)",
            (24, "other-line"),
        )


def quote_identifier(value: str) -> str:
    return '"' + value.replace('"', '""') + '"'


def logical_state(path: Path) -> tuple[Any, ...]:
    uri = f"file:{path.as_posix()}?mode=ro"
    with sqlite3.connect(uri, uri=True) as connection:
        schema = tuple(
            connection.execute(
                "SELECT type, name, tbl_name, sql FROM sqlite_schema "
                "WHERE name NOT LIKE 'sqlite_%' ORDER BY type, name"
            ).fetchall()
        )
        table_names = [
            row[0]
            for row in connection.execute(
                "SELECT name FROM sqlite_schema WHERE type = 'table' "
                "AND name NOT LIKE 'sqlite_%' ORDER BY name"
            )
        ]
        contents = tuple(
            (
                table,
                tuple(
                    connection.execute(f"SELECT * FROM {quote_identifier(table)}").fetchall()
                ),
            )
            for table in table_names
        )
    return schema, contents


def source_digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def foreign_key_id(path: Path, table: str, referenced_table: str) -> int:
    uri = f"file:{path.as_posix()}?mode=ro"
    with sqlite3.connect(uri, uri=True) as connection:
        matches = {
            int(row[0])
            for row in connection.execute(
                f"PRAGMA foreign_key_list({quote_identifier(table)})"
            )
            if str(row[2]) == referenced_table
        }
    require(
        len(matches) == 1,
        f"期望 {table} 到 {referenced_table} 恰好一条外键，实际为：{sorted(matches)}",
    )
    return next(iter(matches))


def run_related(
    executable: Path,
    database: Path,
    table: str,
    key: dict[str, Any],
    *,
    cwd: Path,
    env: dict[str, str],
    baseline_state: tuple[Any, ...],
    baseline_digest: str,
    label: str,
    relation: str | None = None,
    page: int | None = None,
    page_size: int | None = None,
) -> str:
    command = [
        str(executable),
        "related",
        str(database),
        table,
        "--key",
        json.dumps(key, ensure_ascii=False),
    ]
    if relation is not None:
        command.extend(("--relation", relation))
    if page is not None:
        command.extend(("--page", str(page)))
    if page_size is not None:
        command.extend(("--page-size", str(page_size)))

    require(logical_state(database) == baseline_state, f"{label} 前源数据库逻辑状态已变化。")
    require(source_digest(database) == baseline_digest, f"{label} 前源数据库 SHA-256 已变化。")
    print("$ " + shlex.join(command), flush=True)
    completed = subprocess.run(
        command,
        cwd=cwd,
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
        timeout=30,
    )
    output = completed.stdout + completed.stderr
    print(output, end="" if not output or output.endswith("\n") else "\n", flush=True)
    require(completed.returncode == 0, f"{label} 失败（退出码 {completed.returncode}）：\n{output}")
    require(logical_state(database) == baseline_state, f"{label} 修改了源数据库逻辑状态。")
    require(source_digest(database) == baseline_digest, f"{label} 修改了源数据库 SHA-256。")
    return completed.stdout


def main() -> int:
    temporary_parent = Path(os.environ.get("TMPDIR") or tempfile.gettempdir()).expanduser().resolve()
    require(temporary_parent.is_dir(), f"临时目录不存在：{temporary_parent}")
    require(not temporary_parent.is_relative_to(ROOT), "临时目录必须位于仓库目录之外。")

    with tempfile.TemporaryDirectory(
        prefix="sqlite-scout-related-records-", dir=temporary_parent
    ) as temporary:
        scratch = Path(temporary).resolve()
        caller = scratch / "caller"
        source = scratch / "source"
        venv = scratch / "venv"
        database = caller / "related.sqlite"
        caller.mkdir()
        source.mkdir()
        for filename in ("pyproject.toml", "README.md", "LICENSE"):
            shutil.copy2(ROOT / filename, source / filename)
        shutil.copytree(
            ROOT / "src",
            source / "src",
            ignore=shutil.ignore_patterns("__pycache__", "*.py[cod]", "*.egg-info"),
        )
        create_database(database)
        baseline_state = logical_state(database)
        baseline_digest = source_digest(database)

        install_env = os.environ.copy()
        for variable in ("PYTHONPATH", "PYTHONHOME"):
            install_env.pop(variable, None)
        install_env.update(
            {
                "PYTHONNOUSERSITE": "1",
                "PYTHONDONTWRITEBYTECODE": "1",
                "TMPDIR": str(scratch),
                "PIP_CACHE_DIR": str(scratch / "pip-cache"),
            }
        )
        run(
            [sys.executable, "-m", "venv", str(venv)],
            cwd=caller,
            env=install_env,
            label="创建临时虚拟环境",
        )
        venv_python = venv / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
        run(
            [str(venv_python), "-m", "pip", "install", "."],
            cwd=source,
            env=install_env,
            label="按 CI 安装方式在临时虚拟环境中安装项目",
        )
        executable = venv / (
            "Scripts/sqlite-scout.exe" if os.name == "nt" else "bin/sqlite-scout"
        )
        require(executable.is_file(), f"安装后未找到正式 CLI：{executable}")
        env = install_env.copy()
        env.update(
            {
                "SQLITE_SCOUT_DATA_DIR": str(scratch / "app-data"),
                "HOME": str(scratch / "home"),
                "XDG_DATA_HOME": str(scratch / "xdg-data"),
                "XDG_CONFIG_HOME": str(scratch / "xdg-config"),
            }
        )

        customer_fk = foreign_key_id(database, "orders", "customers")
        product_fk = foreign_key_id(database, "orders", "products")
        lines_fk = foreign_key_id(database, "order_lines", "orders")
        customer_relation = f"out:{customer_fk}"
        product_relation = f"out:{product_fk}"
        lines_relation = f"in:order_lines:{lines_fk}"

        common = {
            "cwd": caller,
            "env": env,
            "baseline_state": baseline_state,
            "baseline_digest": baseline_digest,
        }
        customer_output = run_related(
            executable,
            database,
            "orders",
            {"id": 100},
            **common,
            label="选择订单的复合客户外键",
            relation=customer_relation,
        )
        require("当前记录引用：customers（1 条记录；关系ID：" in customer_output, "客户外键摘要不正确。")
        require(
            "字段映射：customer_region → region；customer_no → customer_no" in customer_output,
            "复合客户外键字段映射不正确。",
        )
        require("target-customer" in customer_output, "客户结果缺少目标客户。")
        require("target-product" not in customer_output and "target-line-" not in customer_output, "只选客户关系时混入其他关系。")

        product_output = run_related(
            executable,
            database,
            "orders",
            {"id": 100},
            **common,
            label="选择订单的第二条正向外键",
            relation=product_relation,
        )
        require("当前记录引用：products（1 条记录；关系ID：" in product_output, "产品外键摘要不正确。")
        require("target-product" in product_output, "产品结果缺少目标产品。")
        require("target-customer" not in product_output, "只选产品关系时混入客户记录。")

        expected_pages = {
            1: [f"target-line-{index:02d}" for index in range(1, 11)],
            2: [f"target-line-{index:02d}" for index in range(11, 21)],
            3: [f"target-line-{index:02d}" for index in range(21, 24)],
        }
        for page, markers in expected_pages.items():
            output = run_related(
                executable,
                database,
                "orders",
                {"id": 100},
                **common,
                label=f"选择订单的反向明细第 {page} 页",
                relation=lines_relation,
                page=page,
                page_size=10,
            )
            require(
                f"引用当前记录：order_lines（23 条记录；关系ID：{lines_relation}）" in output,
                "订单明细反向关联摘要不正确。",
            )
            require(
                f"关联记录：共 23 条记录；第 {page} 页 / 共 3 页，每页 10 条" in output,
                f"第 {page} 页分页摘要不正确。",
            )
            for marker in markers:
                require(marker in output, f"第 {page} 页缺少明细 {marker}。")
            for other_page, other_markers in expected_pages.items():
                if other_page != page:
                    for marker in other_markers:
                        require(marker not in output, f"第 {page} 页越界显示了 {marker}。")
            require("other-line" not in output, f"第 {page} 页混入其他订单明细。")

        for order_id, label in ((102, "空值外键"), (103, "悬空外键")):
            output = run_related(
                executable,
                database,
                "orders",
                {"id": order_id},
                **common,
                label=f"验证{label}不会生成客户关联",
                relation=customer_relation,
            )
            require("关联记录：没有匹配的关联记录" in output, f"{label}未报告零客户关联。")
            require("target-customer" not in output and "other-customer" not in output, f"{label}错误匹配了客户。")

        require(logical_state(database) == baseline_state, "全部 CLI 调用后 SQLite 逻辑内容发生变化。")
        require(source_digest(database) == baseline_digest, "全部 CLI 调用后 SQLite 文件 SHA-256 发生变化。")
        print("通过：安装的 CLI 覆盖复合/多外键、三页反向明细、空值与悬空引用；数据库内容及 SHA-256 均未变化。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
