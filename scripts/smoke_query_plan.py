#!/usr/bin/env python3
"""使用真实 SQLite 示例检查 CLI 与网页中的查询计划展示。"""

from __future__ import annotations

import hashlib
import json
import os
import socket
import sqlite3
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen


ROOT = Path(__file__).resolve().parents[1]
DEMO = ROOT / "examples/query_plan/create_demo.py"
QUERIES = {
    "全表扫描": ROOT / "examples/query_plan/without_index.sql",
    "使用索引": ROOT / "examples/query_plan/with_index.sql",
}


def free_port() -> int:
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        return int(listener.getsockname()[1])


def request(url: str, *, payload: dict | None = None) -> tuple[int, bytes]:
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8") if payload is not None else None
    headers = {"Content-Type": "application/json"} if data is not None else {}
    try:
        with urlopen(Request(url, data=data, headers=headers), timeout=5) as response:
            return response.status, response.read()
    except HTTPError as error:
        return error.code, error.read()


def wait_for_server(process: subprocess.Popen[bytes], url: str, log_path: Path) -> None:
    deadline = time.monotonic() + 15
    while time.monotonic() < deadline:
        if process.poll() is not None:
            raise RuntimeError(f"网页进程提前退出：\n{log_path.read_text(encoding='utf-8', errors='replace')}")
        try:
            status, _ = request(url)
            if status == 200:
                return
        except (URLError, TimeoutError, OSError):
            time.sleep(0.15)
    raise RuntimeError(f"等待网页启动超时：\n{log_path.read_text(encoding='utf-8', errors='replace')}")


def main() -> int:
    # Use the source tree when run directly, while retaining the installed CLI entry module.
    environment = os.environ.copy()
    source_path = str(ROOT / "src")
    environment["PYTHONPATH"] = os.pathsep.join(
        part for part in (source_path, environment.get("PYTHONPATH", "")) if part
    )

    with tempfile.TemporaryDirectory(prefix=".smoke-query-plan-", dir=ROOT) as scratch_name:
        scratch = Path(scratch_name)
        database = scratch / "orders.sqlite"
        subprocess.run(
            [sys.executable, str(DEMO), "--output", str(database)],
            cwd=ROOT,
            env=environment,
            check=True,
            capture_output=True,
            text=True,
        )
        original_hash = hashlib.sha256(database.read_bytes()).digest()

        sql_by_case = {
            label: path.read_text(encoding="utf-8").strip()
            for label, path in QUERIES.items()
        }
        cli_output = {}
        for label, sql in sql_by_case.items():
            result = subprocess.run(
                [sys.executable, "-m", "sqlite_scout", "query", str(database), sql, "--explain"],
                cwd=ROOT,
                env=environment,
                check=True,
                capture_output=True,
                text=True,
            )
            cli_output[label] = result.stdout

        assert "查询计划：" in cli_output["全表扫描"]
        assert "全表扫描：orders_without_index" in cli_output["全表扫描"]
        assert "查询包含全表扫描" in cli_output["全表扫描"]
        assert "使用索引：idx_orders_customer_id" in cli_output["使用索引"]
        assert "查询使用了索引" in cli_output["使用索引"]

        without_rowid_database = scratch / "without-rowid.sqlite"
        with sqlite3.connect(without_rowid_database) as connection:
            connection.executescript(
                "CREATE TABLE primary_key_only (id TEXT PRIMARY KEY, value TEXT) WITHOUT ROWID;"
                "INSERT INTO primary_key_only VALUES ('one', 'value');"
            )
        primary_key_lookup = subprocess.run(
            [
                sys.executable, "-m", "sqlite_scout", "query", str(without_rowid_database),
                "SELECT value FROM primary_key_only WHERE id = 'one'", "--explain",
            ],
            cwd=ROOT,
            env=environment,
            check=True,
            capture_output=True,
            text=True,
        )
        assert "使用索引：PRIMARY KEY" in primary_key_lookup.stdout

        window_query = subprocess.run(
            [
                sys.executable, "-m", "sqlite_scout", "query", str(database),
                "SELECT row_number() OVER (ORDER BY 1)", "--explain",
            ],
            cwd=ROOT,
            env=environment,
            check=True,
            capture_output=True,
            text=True,
        )
        assert "全表扫描：" not in window_query.stdout
        assert "扫描子查询" in window_query.stdout

        materialized_cte = subprocess.run(
            [
                sys.executable, "-m", "sqlite_scout", "query", str(database),
                "WITH selected AS MATERIALIZED (SELECT * FROM orders_without_index) "
                "SELECT customer_name FROM selected",
                "--explain",
            ],
            cwd=ROOT,
            env=environment,
            check=True,
            capture_output=True,
            text=True,
        )
        assert "全表扫描：orders_without_index\n" in materialized_cte.stdout
        assert "全表扫描：orders_without_index、selected" not in materialized_cte.stdout

        explained_query = subprocess.run(
            [
                sys.executable, "-m", "sqlite_scout", "query", str(database),
                f"EXPLAIN QUERY PLAN {sql_by_case['使用索引']}", "--explain",
            ],
            cwd=ROOT,
            env=environment,
            check=True,
            capture_output=True,
            text=True,
        )
        assert "使用索引：idx_orders_customer_id" in explained_query.stdout

        environment["SQLITE_SCOUT_DATA_DIR"] = str(scratch / "app-data")
        port = free_port()
        base_url = f"http://127.0.0.1:{port}"
        log_path = scratch / "server.log"
        with log_path.open("w", encoding="utf-8") as log_file:
            server = subprocess.Popen(
                [
                    sys.executable, "-m", "sqlite_scout", "open", str(database),
                    "--host", "127.0.0.1", "--port", str(port), "--no-browser",
                ],
                cwd=ROOT,
                env=environment,
                stdout=log_file,
                stderr=subprocess.STDOUT,
            )
            try:
                wait_for_server(server, base_url + "/", log_path)
                status, page = request(base_url + "/")
                assert status == 200 and "查询" in page.decode("utf-8"), "网页查询入口未打开"
                status, script = request(base_url + "/static/app.js")
                script_text = script.decode("utf-8")
                assert status == 200 and "SQLite 查询计划" in script_text, "网页计划展示脚本未加载"
                assert "plan-scan" in script_text and "plan-index" in script_text, "网页没有标示扫描与索引"

                for label, sql in sql_by_case.items():
                    status, response = request(base_url + "/api/query", payload={"sql": sql})
                    assert status == 200, f"网页查询失败：{response.decode('utf-8', errors='replace')}"
                    payload = json.loads(response.decode("utf-8"))
                    summary = payload["query_plan"]["summary"]
                    if label == "全表扫描":
                        assert summary["full_scan"] is True
                        assert "orders_without_index" in summary["scanned_tables"]
                    else:
                        assert summary["uses_index"] is True
                        assert "idx_orders_customer_id" in summary["indexes"]
            finally:
                if server.poll() is None:
                    server.terminate()
                    try:
                        server.wait(timeout=5)
                    except subprocess.TimeoutExpired:
                        server.kill()
                        server.wait(timeout=5)

        assert hashlib.sha256(database.read_bytes()).digest() == original_hash, "查询过程修改了源数据库"

    print("SQLite 查询计划 CLI 与网页冒烟验证通过。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
