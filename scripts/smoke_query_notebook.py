#!/usr/bin/env python3
"""通过已安装的 CLI 和真实网页检查查询笔记持久化、参数绑定与 CSV。"""

from __future__ import annotations

import csv
import hashlib
import io
import json
import os
import shutil
import socket
import sqlite3
import subprocess
import tempfile
import time
from pathlib import Path
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

ROOT = Path(__file__).resolve().parents[1]
DEMO_SCRIPT = ROOT / "examples/query_notebook/create_demo.py"
QUERY_FILE = ROOT / "examples/query_notebook/customer_orders.sql"
QUERY_NAME = "客户日期范围内的订单"
API_ROOT = "/query-notebook/api/query-notebook"


def request(url: str, *, method: str = "GET", payload: dict[str, Any] | None = None):
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8") if payload is not None else None
    headers = {"Content-Type": "application/json"} if data is not None else {}
    try:
        with urlopen(Request(url, data=data, headers=headers, method=method), timeout=5) as response:
            return response.status, response.headers, response.read()
    except HTTPError as error:
        return error.code, error.headers, error.read()


def free_port() -> int:
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        return int(listener.getsockname()[1])


def wait_for_server(process: subprocess.Popen[bytes], url: str, log_path: Path) -> None:
    deadline = time.monotonic() + 15
    while time.monotonic() < deadline:
        if process.poll() is not None:
            raise RuntimeError(f"网页进程提前退出：\n{log_path.read_text(encoding='utf-8', errors='replace')}")
        try:
            status, _, _ = request(url)
            if status == 200:
                return
        except (URLError, TimeoutError, OSError):
            time.sleep(0.15)
    raise RuntimeError(f"等待网页启动超时：\n{log_path.read_text(encoding='utf-8', errors='replace')}")


def start_server(scout: str, database: Path, port: int, environment: dict[str, str], log_path: Path):
    log_file = log_path.open("w", encoding="utf-8")
    process = subprocess.Popen(
        [scout, "open", str(database), "--host", "127.0.0.1", "--port", str(port), "--no-browser"],
        cwd=ROOT,
        env=environment,
        stdout=log_file,
        stderr=subprocess.STDOUT,
    )
    return process, log_file


def stop_server(process: subprocess.Popen[bytes], log_file) -> None:
    if process.poll() is None:
        process.terminate()
        try:
            process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=5)
    log_file.close()


def run_web_query(
    base_url: str,
    query_id: str,
    parameters: dict[str, Any],
    *,
    page: int = 1,
    page_size: int = 100,
) -> dict[str, Any]:
    status, _, response = request(
        f"{base_url}{API_ROOT}/{query_id}/run",
        method="POST",
        payload={"parameters": parameters, "page": page, "page_size": page_size},
    )
    assert status == 200, f"网页运行查询失败：{response.decode('utf-8', errors='replace')}"
    return json.loads(response.decode("utf-8"))


def main() -> int:
    scout = shutil.which("sqlite-scout")
    if scout is None:
        raise RuntimeError("请先安装项目，再运行查询笔记冒烟检查。")

    scratch = Path(tempfile.mkdtemp(prefix="query-notebook-smoke-"))
    environment = os.environ.copy()
    environment["SQLITE_SCOUT_DATA_DIR"] = str(scratch / "query-notebook-data")
    environment["TMPDIR"] = str(scratch)
    database = scratch / "orders.sqlite"
    log_path = scratch / "server.log"
    csv_path = scratch / "cli-orders.csv"
    process = None
    log_file = None

    try:
        subprocess.run(
            [os.environ.get("PYTHON", "python3"), str(DEMO_SCRIPT), "--output", str(database)],
            cwd=ROOT,
            env=environment,
            check=True,
            capture_output=True,
            text=True,
        )
        original_hash = hashlib.sha256(database.read_bytes()).digest()
        port = free_port()
        base_url = f"http://127.0.0.1:{port}"
        process, log_file = start_server(scout, database, port, environment, log_path)
        wait_for_server(process, base_url + "/query-notebook/", log_path)

        status, _, page = request(base_url + "/query-notebook/")
        page_text = page.decode("utf-8")
        assert status == 200 and "查询笔记" in page_text, "查询笔记页面未打开"
        for label in ("参数中文说明", "复制查询", "复制 SQL", "上一页", "下载 CSV"):
            assert label in page_text, f"查询笔记页面缺少中文操作：{label}"
        status, _, script = request(base_url + "/query-notebook/static/query_notebook.js")
        script_text = script.decode("utf-8")
        assert status == 200 and "navigator.clipboard.writeText" in script_text, "网页复制 SQL 操作未加载"
        assert 'data-api-root="/query-notebook/api/query-notebook"' in page_text, "网页查询笔记 API 地址未注入"
        assert 'const API_ROOT = $(".layout").dataset.apiRoot;' in script_text, "网页查询笔记脚本未读取 API 地址"

        help_commands = [
            [scout, "--help"],
            [scout, "query-notebook", "--help"],
            *[[scout, "query-notebook", subcommand, "--help"] for subcommand in (
                "create", "edit", "copy", "delete", "run"
            )],
        ]
        for command in help_commands:
            help_result = subprocess.run(command, cwd=ROOT, env=environment, check=True, capture_output=True, text=True)
            assert "用法：" in help_result.stdout and "选项：" in help_result.stdout, "CLI 帮助未使用简体中文"
            assert any("查询" in line or "参数" in line for line in help_result.stdout.splitlines()), (
                f"CLI 帮助缺少中文功能说明：{command[-2]}"
            )

        sql = QUERY_FILE.read_text(encoding="utf-8").strip()
        status, _, created_bytes = request(
            base_url + API_ROOT,
            method="POST",
            payload={
                "name": QUERY_NAME,
                "sql": sql,
                "parameter_descriptions": {
                    "customer_keyword": "客户名称关键词",
                    "start_date": "起始日期",
                    "end_date": "截止日期",
                },
            },
        )
        created = json.loads(created_bytes.decode("utf-8"))
        assert status == 201 and created["query"]["parameter_names"] == [
            "customer_keyword", "start_date", "end_date"
        ], "查询笔记未保存参数及说明"
        query_id = created["query"]["id"]

        updated_name = QUERY_NAME + "（已修改）"
        updated_sql = sql.replace("ORDER BY order_date, order_id;", "ORDER BY order_date DESC, order_id DESC;")
        updated_descriptions = {
            "customer_keyword": "客户名称关键词（已更新）",
            "start_date": "起始日期",
            "end_date": "截止日期",
        }
        status, _, updated_bytes = request(
            f"{base_url}{API_ROOT}/{query_id}",
            method="PUT",
            payload={"name": updated_name, "sql": updated_sql, "parameter_descriptions": updated_descriptions},
        )
        assert status == 200, f"网页修改查询失败：{updated_bytes.decode('utf-8', errors='replace')}"
        updated = json.loads(updated_bytes.decode("utf-8"))["query"]
        assert updated["name"] == updated_name and updated["sql"] == updated_sql, "网页修改查询未保留更新内容"
        assert updated["parameter_descriptions"] == updated_descriptions, "修改查询时参数说明没有保存"

        status, _, copied_bytes = request(f"{base_url}{API_ROOT}/{query_id}/copy", method="POST")
        copied = json.loads(copied_bytes.decode("utf-8"))["query"]
        copied_id = copied["id"]
        assert status == 201 and copied_id != query_id, "网页复制查询失败"
        assert copied["name"] == updated_name + " 副本" and copied["sql"] == updated_sql, "复制查询未保留定义"
        assert copied["parameter_descriptions"] == updated_descriptions, "复制查询未保留参数说明"
        status, _, _ = request(f"{base_url}{API_ROOT}/{copied_id}", method="DELETE")
        assert status == 200, "网页删除复制的查询失败"
        status, _, _ = request(f"{base_url}{API_ROOT}/{copied_id}")
        assert status == 404, "已删除的复制查询仍可打开"

        status, _, reopened_bytes = request(f"{base_url}{API_ROOT}/{query_id}")
        reopened = json.loads(reopened_bytes.decode("utf-8"))["query"]
        assert status == 200 and reopened["parameter_descriptions"] == updated_descriptions, "重新打开查询后参数说明不正确"

        stop_server(process, log_file)
        process, log_file = start_server(scout, database, port, environment, log_path)
        wait_for_server(process, base_url + "/query-notebook/", log_path)
        status, _, listed_bytes = request(base_url + API_ROOT)
        listed = json.loads(listed_bytes.decode("utf-8"))["queries"]
        assert status == 200 and any(item["id"] == query_id for item in listed), "重启后查询笔记没有保留"
        status, _, reopened_bytes = request(f"{base_url}{API_ROOT}/{query_id}")
        reopened = json.loads(reopened_bytes.decode("utf-8"))["query"]
        assert status == 200 and reopened["parameter_descriptions"] == updated_descriptions, "重启后参数说明没有保留"

        first_parameters = {"customer_keyword": "林", "start_date": "2025-03-01", "end_date": "2025-03-31"}
        first_page = run_web_query(base_url, query_id, first_parameters, page=1, page_size=1)
        second_page = run_web_query(base_url, query_id, first_parameters, page=2, page_size=1)
        assert first_page["pages"] == 2 and first_page["rows"][0][0] == 5002, "网页第一页参数结果或分页不正确"
        assert second_page["page"] == 2 and second_page["rows"][0][0] == 5001, "网页第二页参数结果不正确"

        second_result = run_web_query(
            base_url,
            query_id,
            {"customer_keyword": "周", "start_date": "2025-03-01", "end_date": "2025-03-31"},
        )
        assert [row[0] for row in second_result["rows"]] == [5005, 5004], "客户关键词的网页绑定参数结果不正确"
        injected_result = run_web_query(
            base_url,
            query_id,
            {
                "customer_keyword": "林' OR 1=1 --",
                "start_date": "2025-03-01",
                "end_date": "2025-03-31",
            },
        )
        assert injected_result["rows"] == [], "参数值被当作 SQL 文本执行，而非绑定值"

        paged_sql = (
            "WITH RECURSIVE numbers(value) AS (SELECT 1 UNION ALL "
            "SELECT value + 1 FROM numbers WHERE value < :last_number) "
            "SELECT value FROM numbers ORDER BY value"
        )
        status, _, paged_bytes = request(
            base_url + API_ROOT,
            method="POST",
            payload={"name": "网页分页验证", "sql": paged_sql, "parameter_descriptions": {"last_number": "最后一个数字"}},
        )
        paged_id = json.loads(paged_bytes.decode("utf-8"))["query"]["id"]
        assert status == 201, "无法创建分页验证查询"
        page_one = run_web_query(base_url, paged_id, {"last_number": 205}, page=1, page_size=100)
        page_two = run_web_query(base_url, paged_id, {"last_number": 205}, page=2, page_size=100)
        page_three = run_web_query(base_url, paged_id, {"last_number": 205}, page=3, page_size=100)
        assert (page_one["pages"], page_one["rows"][0][0], page_one["rows"][-1][0]) == (3, 1, 100), "网页分页第一页不正确"
        assert (page_two["page"], page_two["rows"][0][0], page_two["rows"][-1][0]) == (2, 101, 200), "网页分页第二页不正确"
        assert page_three["page"] == 3 and page_three["rows"] == [[201], [202], [203], [204], [205]], "网页分页末页不正确"

        parameters = [
            "--param", "customer_keyword=周",
            "--param", "start_date=2025-03-01",
            "--param", "end_date=2025-03-31",
        ]
        listing = subprocess.run(
            [scout, "query-notebook", "list"],
            cwd=ROOT,
            env=environment,
            check=True,
            capture_output=True,
            text=True,
        )
        assert updated_name in listing.stdout, "CLI 查询列表没有显示已修改的查询"

        cli_name = "Ä CLI 参数查询"
        cli_created = subprocess.run(
            [
                scout, "query-notebook", "create",
                "--name", cli_name,
                "--sql", "SELECT order_id FROM orders WHERE customer_id = :customer_id ORDER BY order_id",
                "--description", "customer_id=客户编号",
            ],
            cwd=ROOT,
            env=environment,
            check=True,
            capture_output=True,
            text=True,
        )
        cli_query_id = cli_created.stdout.strip().split("\t")[-1]
        assert len(cli_query_id) == 32, "CLI 没有返回已创建查询的编号"

        cli_updated_name = "CLI 参数订单已编辑"
        cli_updated = subprocess.run(
            [
                scout, "query-notebook", "edit", "ä cli 参数查询",
                "--name", cli_updated_name,
                "--sql",
                "SELECT order_id FROM orders WHERE customer_id = :customer_id "
                "AND order_date >= :start_date ORDER BY order_id",
                "--description", "customer_id=客户编号",
                "--description", "start_date=起始日期",
            ],
            cwd=ROOT,
            env=environment,
            check=True,
            capture_output=True,
            text=True,
        )
        assert "已更新查询" in cli_updated.stdout, "CLI 未按 Unicode 大小写不敏感名称编辑查询"
        cli_listing = subprocess.run(
            [scout, "query-notebook", "list"],
            cwd=ROOT,
            env=environment,
            check=True,
            capture_output=True,
            text=True,
        )
        assert (
            f"{cli_updated_name}\t{cli_query_id}\t参数：:customer_id（客户编号）、:start_date（起始日期）"
            in cli_listing.stdout
        ), "CLI 编辑后没有列出命名参数及中文说明"

        cli_copied = subprocess.run(
            [scout, "query-notebook", "copy", cli_query_id],
            cwd=ROOT,
            env=environment,
            check=True,
            capture_output=True,
            text=True,
        )
        copied_cli_id = cli_copied.stdout.strip().split("\t")[-1]
        assert len(copied_cli_id) == 32 and copied_cli_id != cli_query_id, "CLI 没有创建查询副本"
        subprocess.run(
            [scout, "query-notebook", "delete", copied_cli_id],
            cwd=ROOT,
            env=environment,
            check=True,
            capture_output=True,
            text=True,
        )
        cli_listing = subprocess.run(
            [scout, "query-notebook", "list"],
            cwd=ROOT,
            env=environment,
            check=True,
            capture_output=True,
            text=True,
        )
        assert copied_cli_id not in cli_listing.stdout, "CLI 删除后副本仍在查询列表中"

        crud_csv_path = scratch / "cli-crud-orders.csv"
        subprocess.run(
            [
                scout, "query-notebook", "run", str(database), cli_query_id,
                "--param", "customer_id=102",
                "--param", "start_date=2025-03-01",
                "--csv", str(crud_csv_path),
            ],
            cwd=ROOT,
            env=environment,
            check=True,
            capture_output=True,
            text=True,
        )
        with crud_csv_path.open("r", encoding="utf-8-sig", newline="") as csv_file:
            crud_csv_rows = list(csv.reader(csv_file))
        assert crud_csv_rows == [["order_id"], ["5004"], ["5005"]], "CLI 参数绑定查询或 CSV 导出结果不正确"
        subprocess.run(
            [scout, "query-notebook", "delete", cli_query_id],
            cwd=ROOT,
            env=environment,
            check=True,
            capture_output=True,
            text=True,
        )

        subprocess.run(
            [
                scout,
                "query-notebook",
                "run",
                str(database),
                query_id,
                *parameters,
                "--max-rows",
                "1",
                "--csv",
                str(csv_path),
            ],
            cwd=ROOT,
            env=environment,
            check=True,
            capture_output=True,
            text=True,
        )

        status, headers, web_csv = request(
            f"{base_url}{API_ROOT}/{query_id}/csv",
            method="POST",
            payload={
                "parameters": {
                    "customer_keyword": "周",
                    "start_date": "2025-03-01",
                    "end_date": "2025-03-31",
                }
            },
        )
        assert status == 200 and "text/csv" in headers.get("Content-Type", ""), "网页 CSV 下载失败"
        web_rows = list(csv.reader(io.StringIO(web_csv.decode("utf-8-sig"))))
        with csv_path.open("r", encoding="utf-8-sig", newline="") as csv_file:
            cli_rows = list(csv.reader(csv_file))
        assert cli_rows == web_rows, "CLI CSV 与网页 CSV 结果不一致"
        assert [int(row[0]) for row in web_rows[1:]] == [5005, 5004], "网页 CSV 参数结果不正确"

        write_name = "只读限制验证"
        status, _, write_bytes = request(
            base_url + API_ROOT,
            method="POST",
            payload={"name": write_name, "sql": "DELETE FROM orders WHERE order_id = 5001"},
        )
        write_id = json.loads(write_bytes.decode("utf-8"))["query"]["id"]
        assert status == 201, "无法创建只读限制验证查询"
        status, _, write_response = request(
            f"{base_url}{API_ROOT}/{write_id}/run", method="POST", payload={"parameters": {}}
        )
        assert status == 400 and write_response, "网页执行器没有拒绝修改数据库的 SQL"
        cli_write = subprocess.run(
            [scout, "query-notebook", "run", str(database), write_id],
            check=False,
            cwd=ROOT,
            env=environment,
            capture_output=True,
            text=True,
        )
        assert cli_write.returncode != 0, "CLI 执行器没有拒绝修改数据库的 SQL"

        notebook_path = Path(environment["SQLITE_SCOUT_DATA_DIR"]) / "query-notebook.sqlite3"
        assert notebook_path.exists() and notebook_path.resolve() != database.resolve(), "查询笔记没有与被查看数据库分开保存"
        assert hashlib.sha256(database.read_bytes()).digest() == original_hash, "查询笔记操作修改了源数据库"
        with sqlite3.connect(f"file:{database}?mode=ro", uri=True) as connection:
            assert connection.execute("SELECT COUNT(*) FROM orders").fetchone()[0] == 6

        print("通过：真实网页与安装后的 CLI 覆盖查询增删改复制、说明重开、绑定参数、三页分页、只读拒绝和一致 CSV；笔记与源数据库分开保存且源库未变化。")
        return 0
    finally:
        if process is not None and log_file is not None:
            stop_server(process, log_file)
        shutil.rmtree(scratch, ignore_errors=True)


if __name__ == "__main__":
    raise SystemExit(main())
