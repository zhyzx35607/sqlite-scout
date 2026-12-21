#!/usr/bin/env python3
"""Verify the installed ``sqlite-scout related`` command on a read-only fixture.

The fixture deliberately uses a composite foreign key.  The command is invoked
through the installed console script so this smoke check exercises the same
entry point users run, rather than importing the implementation directly.
"""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import shlex
import shutil
import sqlite3
import subprocess
import tempfile
from typing import Any


def require(condition: bool, message: str) -> None:
    if not condition:
        raise AssertionError(message)


def quote_identifier(value: str) -> str:
    return '"' + value.replace('"', '""') + '"'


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
            CREATE TABLE orders (
                id INTEGER PRIMARY KEY,
                customer_region TEXT,
                customer_no INTEGER,
                note TEXT NOT NULL,
                FOREIGN KEY (customer_region, customer_no)
                    REFERENCES customers(region, customer_no)
            );
            CREATE TABLE order_details (
                id INTEGER PRIMARY KEY,
                order_id INTEGER NOT NULL REFERENCES orders(id),
                sku TEXT NOT NULL,
                quantity INTEGER NOT NULL
            );
            CREATE TABLE legacy_orders (
                id INTEGER PRIMARY KEY,
                customer_region TEXT,
                customer_no INTEGER,
                note TEXT NOT NULL
            );
            INSERT INTO customers VALUES
                ('north', 10, 'Target customer'),
                ('south', 20, 'Other customer');
            INSERT INTO orders VALUES
                (1001, 'north', 10, 'target order'),
                (1002, 'south', 20, 'other order'),
                (1003, NULL, NULL, 'order with no customer'),
                (1004, 'missing', 999, 'order with dangling customer');
            INSERT INTO order_details VALUES
                (5001, 1001, 'target-widget', 2),
                (5002, 1001, 'target-cable', 1),
                (5003, 1002, 'other-widget', 9);
            INSERT INTO legacy_orders VALUES
                (9001, 'north', 10, 'legacy order without foreign key');
            """
        )


def source_digest(path: Path) -> bytes:
    return hashlib.sha256(path.read_bytes()).digest()


def source_state(path: Path) -> tuple[Any, ...]:
    """Read schema and rows through SQLite's read-only URI."""

    uri = f"file:{path.as_posix()}?mode=ro"
    with sqlite3.connect(uri, uri=True) as connection:
        schema = tuple(
            connection.execute(
                "SELECT type, name, tbl_name, sql FROM sqlite_schema "
                "ORDER BY type, name"
            ).fetchall()
        )
        tables = [
            row[0]
            for row in connection.execute(
                "SELECT name FROM sqlite_schema WHERE type = 'table' "
                "AND name NOT LIKE 'sqlite_%' ORDER BY name"
            )
        ]
        contents = []
        for table in tables:
            rows = connection.execute(
                f"SELECT * FROM {quote_identifier(table)}"
            ).fetchall()
            contents.append((table, tuple(rows)))
    return schema, tuple(contents)


def decode_json_output(output: str) -> Any | None:
    """Decode either JSON-only output or a human preamble followed by JSON."""

    stripped = output.strip()
    candidates = [stripped]
    # A human-readable CLI response may contain JSON-looking record keys such
    # as ``记录定位：{"id": 1001}``. Scan embedded JSON values too, but only
    # accept payloads with the fields used by a related-record response so an
    # incidental record key cannot masquerade as the machine-readable payload.
    decoder = json.JSONDecoder()
    for offset, character in enumerate(stripped):
        if character in "[{":
            try:
                candidate, _end = decoder.raw_decode(stripped[offset:])
            except json.JSONDecodeError:
                continue
            candidates.append(candidate)
    for candidate in candidates:
        try:
            payload = json.loads(candidate) if isinstance(candidate, str) else candidate
        except json.JSONDecodeError:
            continue
        if isinstance(payload, list):
            return payload
        if isinstance(payload, dict) and any(
            key in payload for key in ("relationships", "rows", "total", "count")
        ):
            return payload
    return None


def run_related(
    executable: str,
    database: Path,
    table: str,
    key: dict[str, Any],
    environment: dict[str, str],
    baseline_state: tuple[Any, ...],
    baseline_digest: bytes,
    label: str,
) -> tuple[str, Any | None]:
    # Keep this argument sequence in sync with the documented command form.
    command = [executable, "related", str(database), table, "--key", json.dumps(key, ensure_ascii=False)]
    require(source_state(database) == baseline_state, f"{label} 前源数据库状态已变化。")
    require(source_digest(database) == baseline_digest, f"{label} 前源数据库哈希已变化。")
    print(f"\n--- {label} ---")
    print("$ " + shlex.join(command))
    completed = subprocess.run(
        command,
        cwd=database.parent,
        env=environment,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
        timeout=30,
    )
    if completed.stdout:
        print(completed.stdout, end="" if completed.stdout.endswith("\n") else "\n")
    if completed.stderr:
        print("stderr:")
        print(completed.stderr, end="" if completed.stderr.endswith("\n") else "\n")
    require(
        completed.returncode == 0,
        f"{label} 失败（退出码 {completed.returncode}）：\n"
        f"{completed.stdout}{completed.stderr}",
    )
    require(source_state(database) == baseline_state, f"{label} 修改了源数据库结构或数据。")
    require(source_digest(database) == baseline_digest, f"{label} 修改了源数据库文件字节。")
    return completed.stdout, decode_json_output(completed.stdout)


def require_present(output: str, *values: str) -> None:
    for value in values:
        require(value in output, f"关联结果缺少 {value!r}。")


def require_absent(output: str, *values: str) -> None:
    for value in values:
        require(value not in output, f"关联结果错误包含不属于目标订单的 {value!r}。")


def require_empty_result(output: str, payload: Any | None, label: str) -> None:
    """Accept the CLI's JSON or human-readable empty-result rendering."""

    if isinstance(payload, dict):
        totals = [payload[key] for key in ("total", "count") if key in payload]
        rows = payload.get("rows")
        if totals or rows is not None:
            require(all(value == 0 for value in totals), f"{label} 返回了非零关联数量：{totals}")
            if rows is not None:
                require(rows == [], f"{label} 返回了关联记录：{rows}")
            return
    lowered = output.lower()
    markers = (
        "0 条记录",
        "0条记录",
        "没有匹配的关联记录",
        '"total": 0',
        '"count": 0',
        "total: 0",
        "count: 0",
    )
    require(any(marker.lower() in lowered for marker in markers), f"{label} 没有明确报告空关联结果。")


def main() -> int:
    executable = shutil.which("sqlite-scout")
    require(executable is not None, "PATH 中找不到已安装的 sqlite-scout 控制台命令。")

    temporary_parent = Path(os.environ.get("TMPDIR") or tempfile.gettempdir()).expanduser().resolve()
    require(temporary_parent.is_dir(), f"临时目录不存在：{temporary_parent}")
    with tempfile.TemporaryDirectory(prefix="sqlite-scout-related-", dir=temporary_parent) as directory:
        scratch = Path(directory).resolve()
        database = scratch / "related.sqlite"
        create_database(database)
        baseline_state = source_state(database)
        baseline_digest = source_digest(database)
        environment = os.environ.copy()
        environment.pop("PYTHONPATH", None)
        environment.pop("PYTHONHOME", None)
        environment["PYTHONDONTWRITEBYTECODE"] = "1"
        environment["TMPDIR"] = str(scratch)
        environment["SQLITE_SCOUT_DATA_DIR"] = str(scratch / "app-data")
        environment["HOME"] = str(scratch / "home")

        target_output, target_payload = run_related(
            executable,
            database,
            "orders",
            {"id": 1001},
            environment,
            baseline_state,
            baseline_digest,
            "订单 1001 的客户和明细",
        )
        require_present(target_output, "Target customer", "target-widget", "target-cable")
        require_absent(target_output, "Other customer", "other-widget", "order with no customer")
        if isinstance(target_payload, dict):
            # JSON output exposes the same checks without depending on labels.
            encoded = json.dumps(target_payload, ensure_ascii=False)
            require_present(encoded, "Target customer", "target-widget", "target-cable")
            require_absent(encoded, "Other customer", "other-widget")

        customer_output, customer_payload = run_related(
            executable,
            database,
            "customers",
            {"region": "north", "customer_no": 10},
            environment,
            baseline_state,
            baseline_digest,
            "复合键客户 north/10 的订单",
        )
        require_present(customer_output, "target order", "1001")
        require_absent(customer_output, "other order", "1002", "other-widget")
        if isinstance(customer_payload, dict):
            encoded = json.dumps(customer_payload, ensure_ascii=False)
            require_present(encoded, "target order")
            require_absent(encoded, "other order", "other-widget")

        detail_output, detail_payload = run_related(
            executable,
            database,
            "order_details",
            {"id": 5001},
            environment,
            baseline_state,
            baseline_digest,
            "订单明细 5001 返回父订单",
        )
        require_present(detail_output, "target order", "1001")
        require_absent(detail_output, "other order", "1002")
        if isinstance(detail_payload, dict):
            encoded = json.dumps(detail_payload, ensure_ascii=False)
            require_present(encoded, "target order")
            require_absent(encoded, "other order")

        no_relation_output, no_relation_payload = run_related(
            executable,
            database,
            "legacy_orders",
            {"id": 9001},
            environment,
            baseline_state,
            baseline_digest,
            "没有声明外键的 legacy_orders 记录",
        )
        require_present(no_relation_output, "legacy order without foreign key", "没有已声明的数据库外键关联")
        require_absent(no_relation_output, "Target customer", "target order", "target-widget", "other order")
        if isinstance(no_relation_payload, dict):
            encoded = json.dumps(no_relation_payload, ensure_ascii=False)
            require_present(encoded, "legacy order without foreign key")
            require_absent(encoded, "Target customer", "target order", "other order")

        empty_output, empty_payload = run_related(
            executable,
            database,
            "orders",
            {"id": 1003},
            environment,
            baseline_state,
            baseline_digest,
            "没有客户的订单 1003",
        )
        require_empty_result(empty_output, empty_payload, "订单 1003")
        dangling_output, dangling_payload = run_related(
            executable,
            database,
            "orders",
            {"id": 1004},
            environment,
            baseline_state,
            baseline_digest,
            "悬空复合外键订单 1004",
        )
        require_empty_result(dangling_output, dangling_payload, "订单 1004")

        require(source_digest(database) == baseline_digest, "全部关联检查后源数据库 SHA-256 已变化。")

    print("通过：正式 CLI 验证了客户、订单明细、复合外键正反向遍历、无外键表和空关联结果；未混入其他订单，源数据库 SHA-256 始终不变。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
