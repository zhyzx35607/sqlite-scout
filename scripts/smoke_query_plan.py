#!/usr/bin/env python3
"""用真实 SQLite 数据库检查网页和 CLI 的查询计划。"""

from __future__ import annotations

import argparse
import json
import os
import shutil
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
CREATE_INDEX = ROOT / "examples/query_plan/create_index.py"
SQL = (
    "SELECT order_id, customer_name, total_amount FROM orders "
    "WHERE customer_id = :customer_id"
)
PARAMETERS = {"customer_id": 37}
JOIN_SQL = (
    "SELECT orders.order_id, customers.customer_name, orders.total_amount "
    "FROM orders LEFT JOIN customers ON customers.customer_id = orders.customer_id "
    "WHERE orders.customer_id >= :minimum_customer_id"
)
JOIN_PARAMETERS = {"minimum_customer_id": 37}
SORT_SQL = SQL + " ORDER BY total_amount DESC"
GUARD_SQL = "SELECT abs(-9223372036854775808) FROM orders WHERE customer_id = :customer_id"
AUDIT_STARTUP = r'''
import json
import os
import sqlite3


def record(operation, statement, parameters=(), rows=None):
    entry = {"operation": operation, "sql": statement, "parameters": parameters}
    if rows is not None:
        entry["rows"] = [list(row) for row in rows]
    with open(os.environ["SQLITE_SCOUT_SMOKE_AUDIT"], "a", encoding="utf-8") as audit:
        audit.write(json.dumps(entry, ensure_ascii=False) + "\n")


class RecordingCursor(sqlite3.Cursor):
    def execute(self, statement, parameters=()):
        self.statement = statement
        self.parameters = parameters
        record("cursor.execute", statement, parameters)
        return super().execute(statement, parameters)

    def executemany(self, statement, parameters):
        record("cursor.executemany", statement)
        return super().executemany(statement, parameters)

    def executescript(self, statement):
        record("cursor.executescript", statement)
        return super().executescript(statement)

    def fetchall(self):
        rows = super().fetchall()
        if self.statement.startswith("EXPLAIN QUERY PLAN "):
            record("cursor.fetchall", self.statement, self.parameters, rows)
        return rows


class RecordingConnection(sqlite3.Connection):
    def cursor(self, factory=RecordingCursor):
        return super().cursor(factory)

    def execute(self, statement, parameters=()):
        record("connection.execute", statement, parameters)
        return self.cursor().execute(statement, parameters)

    def executemany(self, statement, parameters):
        record("connection.executemany", statement)
        return self.cursor().executemany(statement, parameters)

    def executescript(self, statement):
        record("connection.executescript", statement)
        return self.cursor().executescript(statement)


original_connect = sqlite3.connect


def recording_connect(*args, **kwargs):
    kwargs["factory"] = RecordingConnection
    return original_connect(*args, **kwargs)


sqlite3.connect = recording_connect
'''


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


def direct_plan(
    database: Path,
    sql: str = SQL,
    parameters: dict | None = None,
) -> list[tuple[int, int, int, str]]:
    with sqlite3.connect(database) as connection:
        return [
            (int(row[0]), int(row[1]), int(row[2]), str(row[3]))
            for row in connection.execute(
                f"EXPLAIN QUERY PLAN {sql}", PARAMETERS if parameters is None else parameters
            ).fetchall()
        ]


def assert_web_plan(
    base_url: str,
    expected: list[tuple[int, int, int, str]],
    sql: str = SQL,
    parameters: dict | None = None,
) -> dict:
    bound_parameters = PARAMETERS if parameters is None else parameters
    status, response = request(
        base_url + "/api/query-plan",
        payload={"sql": sql, "parameters": bound_parameters},
    )
    assert status == 200, f"网页计划分析失败：{response.decode('utf-8', errors='replace')}"
    payload = json.loads(response.decode("utf-8"))
    actual = [
        (step["id"], step["parent"], step["notused"], step["detail"])
        for step in payload["steps"]
    ]
    assert actual == expected, f"网页步骤与 SQLite 原始计划不一致：{actual!r} != {expected!r}"
    return payload


def assert_plan_execution(
    audit_path: Path,
    offset: int,
    sql: str,
    parameters: dict,
    expected: list[tuple[int, int, int, str]],
) -> None:
    with audit_path.open(encoding="utf-8") as audit:
        audit.seek(offset)
        records = [json.loads(line) for line in audit]
    statement = f"EXPLAIN QUERY PLAN {sql}"
    allowed = {
        statement,
        "PRAGMA query_only = ON",
        "SELECT name FROM sqlite_master LIMIT 1",
    }
    assert all(record["sql"] in allowed for record in records), records
    for operation in ("connection.execute", "cursor.execute", "cursor.fetchall"):
        explained = [
            record for record in records
            if record["operation"] == operation and record["sql"] == statement
        ]
        assert len(explained) == 1, records
        assert explained[0]["parameters"] == parameters, explained
        if operation == "cursor.fetchall":
            assert explained[0]["rows"] == [list(row) for row in expected], explained


def assert_plan_case(
    label: str,
    database: Path,
    base_url: str,
    cli_command: list[str],
    environment: dict[str, str],
    working_directory: Path,
    audit_path: Path,
    expected: list[tuple[int, int, int, str]],
    sql: str = SQL,
    parameters: dict | None = None,
) -> dict:
    bound_parameters = PARAMETERS if parameters is None else parameters
    original_database = database.read_bytes()
    offset = audit_path.stat().st_size
    command = [*cli_command, "query-plan", str(database), sql]
    for name, value in bound_parameters.items():
        command.extend(("--param", f"{name}={json.dumps(value, ensure_ascii=False)}"))
    completed = subprocess.run(
        command, cwd=working_directory, env=environment,
        check=True, capture_output=True, text=True,
    )
    actual_details = [
        line.rsplit("：", 1)[-1]
        for line in completed.stdout.splitlines() if line.startswith("- ")
    ]
    assert actual_details == [row[3] for row in expected], completed.stdout
    assert "查询计划（未执行 SQL）" in completed.stdout, completed.stdout
    assert "客户037" not in completed.stdout and "第 1 页" not in completed.stdout
    assert_plan_execution(audit_path, offset, sql, bound_parameters, expected)
    assert database.read_bytes() == original_database, f"{label} CLI 计划分析修改了数据库"

    offset = audit_path.stat().st_size
    payload = assert_web_plan(base_url, expected, sql, bound_parameters)
    assert_plan_execution(audit_path, offset, sql, bound_parameters, expected)
    assert database.read_bytes() == original_database, f"{label}网页计划分析修改了数据库"
    print(f"{label}：正式 CLI 与真实 HTTP 的 {len(expected)} 行计划均匹配 SQLite；"
          "execute 已审计，原 SQL 未执行，完整数据库逐字节不变。")
    return payload


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--cold",
        action="store_true",
        help="在全新虚拟环境安装项目后运行 CLI 与网页冒烟",
    )
    args = parser.parse_args()

    temporary_root = Path(os.environ.get("TMPDIR") or tempfile.gettempdir()).resolve()
    temporary_root.mkdir(parents=True, exist_ok=True)
    environment = os.environ.copy()

    with tempfile.TemporaryDirectory(
        prefix="smoke-query-plan-", dir=temporary_root
    ) as scratch_name:
        scratch = Path(scratch_name)
        python_executable = sys.executable
        cli_command = [python_executable, "-m", "sqlite_scout"]
        for variable, directory in {
            "TMPDIR": "tmp", "HOME": "home", "XDG_CACHE_HOME": "cache",
            "XDG_CONFIG_HOME": "config", "XDG_DATA_HOME": "data",
            "PIP_CACHE_DIR": "pip-cache", "SQLITE_SCOUT_DATA_DIR": "app-data",
        }.items():
            destination = scratch / directory
            destination.mkdir()
            environment[variable] = str(destination)
        environment["TMP"] = environment["TEMP"] = environment["TMPDIR"]
        environment["PYTHONDONTWRITEBYTECODE"] = "1"
        environment["PYTHONNOUSERSITE"] = "1"
        if args.cold:
            for variable in (
                "PYTHONPATH", "PYTHONHOME", "VIRTUAL_ENV", "PIP_TARGET",
                "PIP_PREFIX", "PIP_USER", "PIP_FIND_LINKS",
            ):
                environment.pop(variable, None)
            environment["PIP_NO_CACHE_DIR"] = "1"
            environment["PIP_CONFIG_FILE"] = os.devnull
            environment["PIP_DISABLE_PIP_VERSION_CHECK"] = "1"
            venv = scratch / "venv"
            subprocess.run(
                [sys.executable, "-m", "venv", "--clear", str(venv)],
                cwd=scratch,
                env=environment,
                check=True,
            )
            python_executable = str(venv / "bin" / "python")
            cli_command = [str(venv / "bin" / "sqlite-scout")]
            project = scratch / "project"
            project.mkdir()
            for filename in ("pyproject.toml", "README.md"):
                shutil.copy2(ROOT / filename, project / filename)
            shutil.copytree(
                ROOT / "src", project / "src",
                ignore=shutil.ignore_patterns("__pycache__", "*.pyc", "*.egg-info"),
            )
            subprocess.run(
                [python_executable, "-m", "pip", "install", "--no-cache-dir", str(project)],
                cwd=scratch,
                env=environment,
                check=True,
            )
            installed_module = subprocess.run(
                [python_executable, "-I", "-c",
                 "import sqlite_scout; print(sqlite_scout.__file__)"],
                cwd=scratch, env=environment, check=True, capture_output=True, text=True,
            ).stdout.strip()
            assert Path(installed_module).resolve().is_relative_to(venv), installed_module
            print(f"冷安装：禁用 pip 缓存，包来自全新 venv：{installed_module}")
        else:
            source_path = str(ROOT / "src")
            environment["PYTHONPATH"] = os.pathsep.join(
                part for part in (source_path, environment.get("PYTHONPATH", "")) if part
            )

        audit_directory = scratch / "audit-startup"
        audit_directory.mkdir()
        (audit_directory / "sitecustomize.py").write_text(AUDIT_STARTUP, encoding="utf-8")
        audit_path = scratch / "execute.jsonl"
        audit_path.touch()
        environment["SQLITE_SCOUT_SMOKE_AUDIT"] = str(audit_path)
        environment["PYTHONPATH"] = os.pathsep.join(
            part for part in (str(audit_directory), environment.get("PYTHONPATH", "")) if part
        )
        database = scratch / "orders.sqlite"
        subprocess.run(
            [python_executable, str(DEMO), "--output", str(database)],
            cwd=scratch,
            env=environment,
            check=True,
            capture_output=True,
            text=True,
        )
        with sqlite3.connect(database) as connection:
            connection.executescript(
                "CREATE TABLE customers (customer_id INTEGER PRIMARY KEY, customer_name TEXT NOT NULL);"
                "INSERT INTO customers SELECT DISTINCT customer_id, customer_name FROM orders;"
            )

        port = free_port()
        base_url = f"http://127.0.0.1:{port}"
        log_path = scratch / "server.log"
        with log_path.open("w", encoding="utf-8") as log_file:
            server = subprocess.Popen(
                [
                    *cli_command, "open", str(database),
                    "--host", "127.0.0.1", "--port", str(port), "--no-browser",
                ],
                cwd=scratch,
                env=environment,
                stdout=log_file,
                stderr=subprocess.STDOUT,
            )
            try:
                wait_for_server(server, base_url + "/", log_path)
                status, page = request(base_url + "/")
                assert status == 200 and 'id="show-query-plan"' in page.decode("utf-8"), "网页未提供查询计划入口"

                before_rows = direct_plan(database)
                assert any(detail == "SCAN orders" for _, _, _, detail in before_rows), before_rows
                def check_case(label, expected, sql=SQL, parameters=None):
                    return assert_plan_case(
                        label, database, base_url, cli_command, environment, scratch,
                        audit_path, expected, sql, parameters,
                    )

                before_database = database.read_bytes()
                before = check_case("无索引", before_rows)
                assert before["summary"]["full_scan"] is True
                assert "orders" in before["summary"]["scanned_tables"]

                join_rows = direct_plan(database, JOIN_SQL, JOIN_PARAMETERS)
                assert any(detail == "SCAN orders" for _, _, _, detail in join_rows), join_rows
                assert any(
                    detail == "SEARCH customers USING INTEGER PRIMARY KEY (rowid=?) LEFT-JOIN"
                    for _, _, _, detail in join_rows
                ), join_rows
                join_payload = check_case("参数化左连接", join_rows, JOIN_SQL, JOIN_PARAMETERS)
                order_step = next(step for step in join_payload["steps"] if step.get("table") == "orders")
                customer_step = next(step for step in join_payload["steps"] if step.get("table") == "customers")
                assert order_step["full_scan"] is True and order_step["join_order"] == 1
                assert customer_step["index"] == "INTEGER PRIMARY KEY"
                assert customer_step["join_type"] == "LEFT JOIN" and customer_step["join_order"] == 2
                assert join_payload["summary"]["joins"][0]["tables"] == ["orders", "customers"]

                sort_rows = direct_plan(database, SORT_SQL)
                assert any(detail == "USE TEMP B-TREE FOR ORDER BY" for _, _, _, detail in sort_rows)
                sorted_payload = check_case("无索引排序", sort_rows, SORT_SQL)
                assert any(step["kind"] == "temporary_sort" for step in sorted_payload["steps"])

                with sqlite3.connect(database) as connection:
                    try:
                        connection.execute(GUARD_SQL, PARAMETERS).fetchall()
                    except sqlite3.OperationalError as error:
                        assert "integer overflow" in str(error), error
                    else:
                        raise AssertionError("未执行 SQL 哨兵未能触发错误")
                check_case("执行即报错的未执行哨兵", direct_plan(database, GUARD_SQL), GUARD_SQL)

                # 计划分析只读；索引由用户明确运行示例脚本创建。
                after_analysis = direct_plan(database)
                assert after_analysis == before_rows, "查看计划时数据库内容或计划发生了意外变化"
                assert database.read_bytes() == before_database, "查看计划改变了完整数据库内容"
                subprocess.run(
                    [python_executable, str(CREATE_INDEX), "--database", str(database)],
                    cwd=scratch,
                    env=environment,
                    check=True,
                    capture_output=True,
                    text=True,
                )

                after_rows = direct_plan(database)
                indexed_detail = next(
                    (detail for _, _, _, detail in after_rows if "USING INDEX idx_orders_customer_id" in detail),
                    None,
                )
                assert indexed_detail and indexed_detail.startswith("SEARCH orders "), after_rows
                after = check_case("显式创建索引后", after_rows)
                assert after["summary"]["uses_index"] is True
                assert "idx_orders_customer_id" in after["summary"]["indexes"]

                indexed_sort_rows = direct_plan(database, SORT_SQL)
                assert any(detail == "USE TEMP B-TREE FOR ORDER BY" for _, _, _, detail in indexed_sort_rows)
                assert any("idx_orders_customer_id" in detail for _, _, _, detail in indexed_sort_rows)
                check_case("有索引排序", indexed_sort_rows, SORT_SQL)

                cli = subprocess.run(
                    [
                        *cli_command, "query", str(database), SQL,
                        "--param", "customer_id=37", "--explain",
                    ],
                    cwd=scratch,
                    env=environment,
                    check=True,
                    capture_output=True,
                    text=True,
                )
                assert "使用索引：idx_orders_customer_id" in cli.stdout
                assert "客户037" in cli.stdout
            finally:
                if server.poll() is None:
                    server.terminate()
                    try:
                        server.wait(timeout=5)
                    except subprocess.TimeoutExpired:
                        server.kill()
                        server.wait(timeout=5)

    print("SQLite 查询计划网页与 CLI 冒烟验证通过。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
