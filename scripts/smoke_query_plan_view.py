#!/usr/bin/env python3
"""用真实 CLI 冒烟检查可读查询计划及其只读性。"""

from __future__ import annotations

import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile


ROOT = Path(__file__).resolve().parents[1]
DEMO = ROOT / "examples/query_plan/create_demo.py"
CREATE_INDEX = ROOT / "examples/query_plan/create_index.py"
SQL = "SELECT order_id, customer_name, total_amount FROM orders WHERE customer_id = :customer_id"
UPDATE_SQL = "UPDATE orders SET total_amount = 0 WHERE customer_id = :customer_id"


def business_data(database: Path) -> tuple[tuple[str, tuple[tuple[object, ...], ...]], ...]:
    uri = f"{database.resolve().as_uri()}?mode=ro"
    with sqlite3.connect(uri, uri=True) as connection:
        tables = connection.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table' ORDER BY name"
        ).fetchall()
        return tuple(
            (
                table,
                tuple(
                    sorted(
                        (tuple(row) for row in connection.execute(f'SELECT * FROM "{table}"')),
                        key=repr,
                    )
                ),
            )
            for (table,) in tables
        )


def view_plan(database: Path, environment: dict[str, str]) -> str:
    before = business_data(database)
    result = subprocess.run(
        [
            sys.executable,
            "-m",
            "sqlite_scout",
            "query",
            str(database),
            SQL,
            "--param",
            "customer_id=37",
            "--explain",
        ],
        cwd=ROOT,
        env=environment,
        capture_output=True,
        text=True,
        check=True,
    )
    assert business_data(database) == before, "查看查询计划前后业务数据发生变化"
    assert "客户037" in result.stdout, result.stdout
    return result.stdout


def view_update_plan(database: Path, environment: dict[str, str]) -> str:
    before = business_data(database)
    history = subprocess.run(
        [sys.executable, "-m", "sqlite_scout", "query", str(database), "--history"],
        cwd=ROOT,
        env=environment,
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    result = subprocess.run(
        [
            sys.executable,
            "-m",
            "sqlite_scout",
            "query",
            str(database),
            UPDATE_SQL,
            "--param",
            "customer_id=37",
            "--explain-only",
        ],
        cwd=ROOT,
        env=environment,
        capture_output=True,
        text=True,
        check=True,
    )
    assert business_data(database) == before, "只查看 UPDATE 查询计划时业务数据发生变化"
    assert "查询计划：" in result.stdout, result.stdout
    assert "第 1 页" not in result.stdout, result.stdout
    assert "客户037" not in result.stdout, result.stdout
    history_after = subprocess.run(
        [sys.executable, "-m", "sqlite_scout", "query", str(database), "--history"],
        cwd=ROOT,
        env=environment,
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    assert history_after == history, "--explain-only 不应记录查询历史"
    return result.stdout


def main() -> int:
    environment = os.environ.copy()
    environment["PYTHONPATH"] = os.pathsep.join(
        part for part in (str(ROOT / "src"), environment.get("PYTHONPATH", "")) if part
    )

    with tempfile.TemporaryDirectory(
        prefix="smoke-query-plan-view-", dir=environment.get("TMPDIR") or None
    ) as scratch_name:
        scratch = Path(scratch_name)
        database = scratch / "orders.sqlite"
        environment["SQLITE_SCOUT_DATA_DIR"] = str(scratch / "app-data")
        subprocess.run(
            [sys.executable, str(DEMO), "--output", str(database)],
            cwd=ROOT,
            env=environment,
            capture_output=True,
            text=True,
            check=True,
        )

        scan_output = view_plan(database, environment)
        assert "全表扫描：orders" in scan_output, scan_output
        assert "全表扫描 orders：SCAN orders" in scan_output, scan_output
        scan_update_output = view_update_plan(database, environment)
        assert "全表扫描 orders：SCAN orders" in scan_update_output, scan_update_output
        data_before_index = business_data(database)

        subprocess.run(
            [sys.executable, str(CREATE_INDEX), "--database", str(database)],
            cwd=ROOT,
            env=environment,
            capture_output=True,
            text=True,
            check=True,
        )
        assert business_data(database) == data_before_index, "创建演示索引时业务数据发生变化"

        index_output = view_plan(database, environment)
        assert "使用索引：idx_orders_customer_id" in index_output, index_output
        assert (
            "通过索引 idx_orders_customer_id 检索 orders："
            "SEARCH orders USING INDEX idx_orders_customer_id"
        ) in index_output, index_output
        indexed_update_output = view_update_plan(database, environment)
        assert (
            "通过索引 idx_orders_customer_id 检索 orders："
            "SEARCH orders USING INDEX idx_orders_customer_id"
        ) in indexed_update_output, indexed_update_output

    print("通过：真实 CLI 显示无索引全表扫描及有索引检索计划（含 SQLite 原始 detail）。")
    print("只读证据：--explain-only 分析 UPDATE 前后业务数据及查询历史均未变化。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
