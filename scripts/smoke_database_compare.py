#!/usr/bin/env python3
"""用两份真实 SQLite 文件验证快照比较 CLI、网页接口和 CSV 导出。"""

from __future__ import annotations

import csv
import hashlib
import io
import os
import sqlite3
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))


def create_databases(directory: Path) -> tuple[Path, Path]:
    before = directory / "before.sqlite"
    after = directory / "after.sqlite"
    with sqlite3.connect(before) as connection:
        connection.executescript(
            """
            CREATE TABLE customers (
                id INTEGER PRIMARY KEY,
                name TEXT,
                balance INTEGER,
                legacy_code TEXT
            );
            INSERT INTO customers VALUES (1, '旧姓名', 80, '旧编号');
            INSERT INTO customers VALUES (2, '待删除', 30, '待删除编号');
            CREATE TABLE retired_orders (id INTEGER PRIMARY KEY);
            """
        )
    with sqlite3.connect(after) as connection:
        connection.executescript(
            """
            CREATE TABLE customers (
                id INTEGER PRIMARY KEY,
                name TEXT,
                balance INTEGER,
                email TEXT
            );
            INSERT INTO customers VALUES (1, '新姓名', 100, '客户一');
            INSERT INTO customers VALUES (3, '新增客户', 10, '客户三');
            CREATE TABLE new_orders (id INTEGER PRIMARY KEY);
            """
        )
    return before, after


def digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def require(condition: bool, message: str) -> None:
    if not condition:
        raise AssertionError(message)


def uploaded_pair(before: Path, after: Path) -> dict[str, object]:
    return {
        "before": (io.BytesIO(before.read_bytes()), before.name),
        "after": (io.BytesIO(after.read_bytes()), after.name),
    }


def main() -> int:
    from sqlite_scout.web import create_app

    with tempfile.TemporaryDirectory(prefix="database-compare-smoke-", dir=ROOT) as name:
        scratch = Path(name)
        before, after = create_databases(scratch)
        before_hash, after_hash = digest(before), digest(after)
        environment = os.environ.copy()
        source_path = str(ROOT / "src")
        environment["PYTHONPATH"] = source_path + os.pathsep + environment.get("PYTHONPATH", "")

        csv_path = scratch / "database-diff.csv"
        command = [
            sys.executable,
            "-m",
            "sqlite_scout",
            "database-compare",
            str(before),
            str(after),
            "--csv",
            str(csv_path),
        ]
        cli = subprocess.run(
            command,
            cwd=ROOT,
            env=environment,
            capture_output=True,
            text=True,
            check=True,
        )
        for item in (
            "新增表",
            "删除表",
            "+ 字段 email",
            "- 字段 legacy_code",
            "记录：新增 1，删除 1，修改 1",
        ):
            require(item in cli.stdout, f"CLI 输出缺少差异：{item}")

        with csv_path.open(encoding="utf-8-sig", newline="") as handle:
            rows = list(csv.DictReader(handle))
        statuses = {(row["表"], row["变化类型"]) for row in rows}
        require(("new_orders", "新增字段") in statuses, "CSV 未列出新增表的字段")
        require(("retired_orders", "删除字段") in statuses, "CSV 未列出删除表的字段")
        require(("customers", "新增字段") in statuses, "CSV 未列出新增字段")
        require(("customers", "删除字段") in statuses, "CSV 未列出删除字段")
        row_changes = [row for row in rows if row["表"] == "customers" and row["变化类型"] in {"新增", "删除", "修改"}]
        require(
            {row["变化类型"] for row in row_changes} == {"新增", "删除", "修改"},
            "CSV 未同时导出新增、删除和修改行",
        )
        require(
            any(row["字段"] == "balance" and row["变化前"] == "80" and row["变化后"] == "100" for row in row_changes),
            "CSV 未准确导出字段值变化",
        )
        require(
            any(row["字段"] == "name" and row["变化前"] == "旧姓名" and row["变化后"] == "新姓名" for row in row_changes),
            "CSV 未保留中文字段值",
        )

        app = create_app(before)
        app.testing = True
        client = app.test_client()
        original_cwd = Path.cwd()
        os.chdir(scratch)
        try:
            page = client.get("/database-compare/", follow_redirects=True)
            require(
                page.status_code == 200
                and "逐行查看两份数据库的变化" in page.get_data(as_text=True),
                "网页数据库比较入口无法打开",
            )

            inspected = client.post(
                "/snapshot-diff/api/inspect",
                data=uploaded_pair(before, after),
                content_type="multipart/form-data",
            )
            require(inspected.status_code == 200, "网页无法读取两份 SQLite 文件")
            inspection = inspected.get_json()
            all_tables = {item["name"]: item for item in inspection["all_tables"]}
            require(all_tables["new_orders"]["status"] == "新增表", "网页未显示新增表")
            require(all_tables["retired_orders"]["status"] == "删除表", "网页未显示删除表")
            customer_schema = all_tables["customers"]
            column_changes = {
                (item["name"], item["status"]): item
                for item in customer_schema["column_changes"]
            }
            require(
                ("email", "新增字段") in column_changes
                and column_changes[("email", "新增字段")]["after"]["type"] == "TEXT",
                "网页未展示新增字段定义",
            )
            require(
                ("legacy_code", "删除字段") in column_changes
                and column_changes[("legacy_code", "删除字段")]["before"]["type"] == "TEXT",
                "网页未展示删除字段定义",
            )
            table = next(item for item in inspection["tables"] if item["name"] == "customers")
            require(table["primary_key"] == ["id"], "网页未识别两侧共同主键")

            compared = client.post(
                "/snapshot-diff/api/compare",
                data={**uploaded_pair(before, after), "table": "customers", "mode": "primary"},
                content_type="multipart/form-data",
            )
            require(compared.status_code == 200, "网页行差异比较失败")
            result = compared.get_json()
            require(result["counts"] == {"新增": 1, "删除": 1, "修改": 1}, "网页差异数量不正确")
            require(
                {change["status"] for change in result["column_changes"]} == {"新增字段", "删除字段"},
                "网页未显示字段增删",
            )
            changed_name = next(record for record in result["records"] if record["key"]["id"] == 1)
            require(
                any(change["column"] == "name" and change["before"] == "旧姓名" and change["after"] == "新姓名"
                    for change in changed_name["changes"]),
                "网页未显示记录字段值变化",
            )
            require(
                "download-csv" in page.get_data(as_text=True),
                "网页比较页缺少差异 CSV 下载入口",
            )
        finally:
            os.chdir(original_cwd)

        require(digest(before) == before_hash and digest(after) == after_hash, "比较过程修改了源数据库")

    print("通过：真实 SQLite 文件的 CLI、网页比较、差异 CSV 和只读哈希校验均正常。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
