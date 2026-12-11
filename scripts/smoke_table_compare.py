#!/usr/bin/env python3
"""用真实 SQLite 快照验证表数据比较的 CLI 与网页接口。"""

from __future__ import annotations

import csv
import hashlib
import io
import json
import os
import sqlite3
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

TABLE_BEFORE = '订单"旧表'
TABLE_AFTER = '订单"新表'
KEY = '编号"键'
BIG_KEY = 9223372036854775807


def identifier(value: str) -> str:
    return '"' + value.replace('"', '""') + '"'


def make_snapshots(directory: Path) -> tuple[Path, Path]:
    before, after = directory / "before.sqlite", directory / "after.sqlite"
    with sqlite3.connect(before) as db:
        db.execute(
            f"CREATE TABLE {identifier(TABLE_BEFORE)} "
            f"({identifier(KEY)} INTEGER, 状态 TEXT, 备注 TEXT, 旧字段 TEXT)"
        )
        db.executemany(
            f"INSERT INTO {identifier(TABLE_BEFORE)} VALUES (?, ?, ?, ?)",
            [
                (1, "待处理", None, "旧列值"),
                (2, "将删除", "删除记录", "旧列值"),
                (3, "待核对", "", "旧列值"),
                (BIG_KEY, "大整数旧值", None, "旧列值"),
            ],
        )
    with sqlite3.connect(after) as db:
        db.execute(
            f"CREATE TABLE {identifier(TABLE_AFTER)} "
            f"({identifier(KEY)} INTEGER, 状态 TEXT, 备注 TEXT, 新字段 TEXT)"
        )
        db.executemany(
            f"INSERT INTO {identifier(TABLE_AFTER)} VALUES (?, ?, ?, ?)",
            [
                (1, "已处理", "新增中文", "新列值"),
                (3, "待核对", None, "新列值"),
                (4, "新增记录", "中文", "新列值"),
                (BIG_KEY, "大整数新值", None, "新列值"),
            ],
        )
    return before, after


def make_duplicate_snapshot(path: Path) -> None:
    with sqlite3.connect(path) as db:
        db.execute(
            f"CREATE TABLE {identifier(TABLE_AFTER)} "
            f"({identifier(KEY)} INTEGER, 状态 TEXT, 备注 TEXT, 新字段 TEXT)"
        )
        db.executemany(
            f"INSERT INTO {identifier(TABLE_AFTER)} VALUES (?, ?, ?, ?)",
            [(9, "重复一", None, None), (9, "重复二", None, None)],
        )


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

    scratch_root = ROOT / ".tmp"
    scratch_root.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".table-compare-smoke-", dir=scratch_root) as name:
        scratch = Path(name)
        before, after = make_snapshots(scratch)
        before_hash, after_hash = digest(before), digest(after)
        environment = os.environ.copy()
        environment["TMPDIR"] = str(scratch)
        environment["PYTHONPATH"] = str(ROOT / "src") + os.pathsep + environment.get("PYTHONPATH", "")

        command = [
            sys.executable, "-m", "sqlite_scout", "table-compare", str(before), str(after),
            "--table", TABLE_BEFORE, "--after-table", TABLE_AFTER, "--key", KEY,
        ]
        all_changes = subprocess.run(
            command, cwd=ROOT, env=environment, capture_output=True, text=True, check=True
        )
        for change_type in ("新增", "删除", "修改"):
            require(f"【{change_type}】" in all_changes.stdout, f"CLI 未列出{change_type}行")
        require("旧字段" in all_changes.stdout and "新字段" in all_changes.stdout, "CLI 未列出两侧独有字段")

        csv_path = scratch / "modified.csv"
        filtered = subprocess.run(
            command + ["--type", "修改", "--csv", str(csv_path)],
            cwd=ROOT, env=environment, capture_output=True, text=True, check=True,
        )
        require("当前筛选：修改（3 条）" in filtered.stdout, "CLI 修改类型筛选不正确")
        with csv_path.open(encoding="utf-8-sig", newline="") as handle:
            rows = list(csv.DictReader(handle))
        require(rows and all(row["变化类型"] == "修改" for row in rows), "CSV 未按修改类型筛选")
        notes = {(json.loads(row["唯一键"])[KEY], row["变化前"], row["变化后"]) for row in rows if row["字段"] == "备注"}
        require((1, "（SQL NULL）", "新增中文") in notes, "CSV 未保留 SQL NULL 与中文新值")
        require((3, "", "（SQL NULL）") in notes, "CSV 未区分空字符串和 SQL NULL")

        duplicate = scratch / "duplicate.sqlite"
        make_duplicate_snapshot(duplicate)
        app = create_app(before)
        app.testing = True
        client = app.test_client()
        original_cwd = Path.cwd()
        os.chdir(scratch)
        try:
            page = client.get("/table-compare/")
            require(page.status_code == 200 and b"table-compare" in page.data, "表比较页面无法打开")
            inspected = client.post(
                "/table-compare/api/inspect", data=uploaded_pair(before, after),
                content_type="multipart/form-data",
            )
            require(inspected.status_code == 200, "网页接口无法读取快照表结构")
            metadata = inspected.get_json()
            require(metadata["before_tables"][0]["name"] == TABLE_BEFORE, "接口未保留含引号的表名")
            require(KEY in metadata["before_tables"][0]["columns"], "接口未保留含引号的字段名")

            compared = client.post(
                "/table-compare/api/compare",
                data={**uploaded_pair(before, after), "table": TABLE_BEFORE, "after_table": TABLE_AFTER, "keys": [KEY]},
                content_type="multipart/form-data",
            )
            require(compared.status_code == 200, "网页接口比较失败")
            result = compared.get_json()
            require(result["counts"] == {"新增": 1, "删除": 1, "修改": 3}, "网页接口差异分类或数量不正确")
            require(result["before_only_columns"] == ["旧字段"] and result["after_only_columns"] == ["新字段"], "接口未说明独有字段")
            require(result["schema_warning"] and "表结构存在差异" in result["schema_warning"], "接口未警告两侧表结构差异")
            schema_changes = {(change["kind"], change["column"]) for change in result["schema_changes"]}
            require(
                schema_changes == {("仅变化前存在", "旧字段"), ("仅变化后存在", "新字段")},
                f"接口未列出具体结构差异：{schema_changes}",
            )
            large = next(record for record in result["records"] if record["key"][KEY] == {"integer": str(BIG_KEY)})
            require(large["before"][KEY] == {"integer": str(BIG_KEY)}, "接口丢失大整数精度")
            null_change = next(change for record in result["records"] for change in record["changes"] if change["column"] == "备注" and record["key"][KEY] == 1)
            require(null_change["before"] is None and null_change["after"] == "新增中文", "接口未保留 NULL 与中文值")

            rejected = client.post(
                "/table-compare/api/compare",
                data={**uploaded_pair(before, duplicate), "table": TABLE_BEFORE, "after_table": TABLE_AFTER, "keys": [KEY]},
                content_type="multipart/form-data",
            )
            require(rejected.status_code == 400 and "重复" in rejected.get_json()["error"], "接口未解释重复键问题")
        finally:
            os.chdir(original_cwd)

        alias = scratch / "input-hardlink.csv"
        os.link(before, alias)
        blocked = subprocess.run(
            command + ["--csv", str(alias)], cwd=ROOT, env=environment,
            capture_output=True, text=True,
        )
        require(blocked.returncode == 2 and "不能覆盖" in blocked.stderr, "CLI 未拒绝覆盖输入数据库的硬链接")
        require(digest(before) == before_hash and digest(after) == after_hash, "对比过程修改了输入数据库")

    print("表数据快照比较冒烟通过：CLI、网页接口、CSV、唯一键校验与只读保护正常。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
