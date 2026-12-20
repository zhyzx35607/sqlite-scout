#!/usr/bin/env python3
"""端到端核对字段分析 CLI、本地网页、CSV 导出和只读性。"""

from __future__ import annotations

import argparse
import csv
import hashlib
import io
import json
import math
import shutil
import socket
import subprocess
import tempfile
import time
from pathlib import Path
from urllib.error import URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen


ROOT = Path(__file__).resolve().parents[2]
DATABASE = Path(__file__).resolve().with_name("orders.sqlite")
FIELDS = {"order_id", "region", "amount", "quantity", "status", "order_date", "note"}


def get(url: str) -> tuple[object, bytes]:
    with urlopen(Request(url), timeout=4) as response:
        return response.headers, response.read()


def check_close(actual: object, expected: float, label: str) -> None:
    assert math.isclose(float(actual), expected, abs_tol=1e-9), f"{label}应为{expected}，实际为{actual}"


def check_cli_csv(path: Path) -> None:
    with path.open(encoding="utf-8-sig", newline="") as handle:
        rows = {row["字段"]: row for row in csv.DictReader(handle)}
    assert set(rows) == FIELDS and all(row["总行数"] == "8" for row in rows.values())
    assert (rows["order_id"]["实际类型"], rows["order_id"]["SQLite 亲和类型"]) == ("integer", "INTEGER")
    assert (rows["amount"]["实际类型"], rows["amount"]["SQLite 亲和类型"]) == ("real", "REAL")
    assert (rows["status"]["实际类型"], rows["status"]["SQLite 亲和类型"]) == ("text", "TEXT")

    region = rows["region"]
    assert (region["空值数"], region["唯一值数"]) == ("1", "3")
    check_close(region["空值比例"], 0.125, "region 空值比例")
    assert json.loads(region["常见值"]) == [
        {"value": "华东", "count": 4}, {"value": "华南", "count": 2}, {"value": "华北", "count": 1}
    ]

    amount = rows["amount"]
    assert (amount["空值数"], amount["唯一值数"]) == ("2", "5")
    check_close(amount["最小值"], 88.0, "amount 最小值")
    check_close(amount["最大值"], 310.0, "amount 最大值")
    quantity = rows["quantity"]
    assert (quantity["空值数"], quantity["唯一值数"]) == ("1", "4")
    check_close(quantity["最小值"], 1, "quantity 最小值")
    check_close(quantity["最大值"], 4, "quantity 最大值")
    assert json.loads(rows["status"]["常见值"])[0] == {"value": "已完成", "count": 4}
    assert json.loads(rows["note"]["常见值"])[-1] == {"value": "", "count": 1}


def check_api(payload: dict) -> None:
    assert payload["table"] == "orders" and payload["row_count"] == 8
    columns = {column["name"]: column for column in payload["columns"]}
    assert set(columns) == FIELDS
    assert columns["order_id"]["affinity"] == "INTEGER"
    assert columns["order_id"]["observed_types"] == ["integer"]
    assert columns["amount"]["affinity"] == "REAL"
    assert columns["amount"]["observed_types"] == ["real"]
    assert columns["status"]["affinity"] == "TEXT"
    assert columns["status"]["observed_types"] == ["text"]
    assert (columns["region"]["null_count"], columns["region"]["unique_count"]) == (1, 3)
    check_close(columns["region"]["null_ratio"], 0.125, "网页 region 空值比例")
    assert columns["region"]["common_values"][0] == {"value": "华东", "count": 4}
    amount = columns["amount"]
    assert (amount["null_count"], amount["unique_count"]) == (2, 5)
    check_close(amount["min_value"], 88, "网页 amount 最小值")
    check_close(amount["max_value"], 310, "网页 amount 最大值")


def free_port() -> int:
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        return int(listener.getsockname()[1])


def wait_for_server(process: subprocess.Popen, base_url: str, log: Path) -> None:
    deadline = time.monotonic() + 15
    while time.monotonic() < deadline:
        if process.poll() is not None:
            raise RuntimeError(f"本地网页进程已退出：\n{log.read_text(encoding='utf-8', errors='replace')}")
        try:
            get(base_url + "/")
            return
        except (URLError, TimeoutError, OSError):
            time.sleep(0.15)
    raise RuntimeError(f"等待本地网页启动超时：\n{log.read_text(encoding='utf-8', errors='replace')}")


def main() -> int:
    parser = argparse.ArgumentParser(
        description="验证已安装的字段分析 CLI、本地网页、CSV 与只读性。",
        epilog="先运行 python3 -m pip install -e .，再运行 python3 examples/data_profile/smoke.py。",
    )
    parser.parse_args()
    executable = shutil.which("sqlite-scout")
    if executable is None:
        parser.error("PATH 中未找到 sqlite-scout，请先安装本项目")

    original_digest = hashlib.sha256(DATABASE.read_bytes()).digest()
    with tempfile.TemporaryDirectory(prefix="sqlite-scout-profile-") as directory:
        scratch = Path(directory)
        cli_csv = scratch / "profile.csv"
        subprocess.run(
            [executable, "profile", str(DATABASE), "--table", "orders", "--csv", str(cli_csv)],
            cwd=ROOT, check=True, stdout=subprocess.DEVNULL,
        )
        check_cli_csv(cli_csv)

        port = free_port()
        log = scratch / "web.log"
        with log.open("w", encoding="utf-8") as output:
            server = subprocess.Popen(
                [executable, "open", str(DATABASE), "--host", "127.0.0.1", "--port", str(port), "--no-browser"],
                cwd=ROOT, stdout=output, stderr=subprocess.STDOUT,
            )
            base = f"http://127.0.0.1:{port}"
            try:
                wait_for_server(server, base, log)
                _, page = get(base + "/")
                page = page.decode("utf-8", errors="replace")
                assert all(marker in page for marker in (
                    'id="open-profile"', 'id="profile-column"', 'id="profile-top"',
                    'id="analyze-profile"', 'id="profile-results"', 'id="download-profile"',
                ))
                assert 'id="profile-top" type="number" min="1" step="1" value="10"' in page
                _, app_js = get(base + "/static/app.js")
                app_js = app_js.decode("utf-8")
                assert '$("#open-profile").addEventListener("click", openProfile);' in app_js
                assert '$("#analyze-profile").addEventListener("click", loadProfile);' in app_js
                open_profile = app_js.split("const openProfile = () => {", 1)[1].split("\n  };", 1)[0]
                assert "fetch(" not in open_profile and "loadProfile(" not in open_profile
                assert "new URLSearchParams({ table, column, top })" in app_js

                _, selected_content = get(base + f"/api/profile?{urlencode({'table': 'orders', 'column': 'region'})}")
                selected = json.loads(selected_content)
                assert selected["table"] == "orders" and selected["row_count"] == 8
                assert len(selected["columns"]) == 1
                region = selected["columns"][0]
                assert region["name"] == "region"
                assert (region["null_count"], region["non_null_count"], region["unique_count"]) == (1, 7, 3)
                check_close(region["null_ratio"], 0.125, "单字段 region 空值比例")
                assert region["common_values"] == [
                    {"value": "华东", "count": 4, "storage_type": "text"},
                    {"value": "华南", "count": 2, "storage_type": "text"},
                    {"value": "华北", "count": 1, "storage_type": "text"},
                ]
                _, limited_content = get(base + f"/api/profile?{urlencode({'table': 'orders', 'column': 'region', 'top': '1'})}")
                limited = json.loads(limited_content)["columns"][0]
                assert limited["common_values"] == region["common_values"][:1]
                assert all(limited[key] == region[key] for key in (
                    "null_count", "null_ratio", "non_null_count", "unique_count",
                ))

                _, payload = get(base + f"/api/profile?{urlencode({'table': 'orders'})}")
                check_api(json.loads(payload))

                headers, content = get(base + f"/profile.csv?{urlencode({'table': 'orders'})}")
                assert "text/csv" in headers.get("Content-Type", "")
                csv_rows = list(csv.DictReader(io.StringIO(content.decode("utf-8-sig"), newline="")))
                assert {row["字段名"] for row in csv_rows} == FIELDS
                region = next(row for row in csv_rows if row["字段名"] == "region" and row["常见值"] == "华东")
                amount = next(row for row in csv_rows if row["字段名"] == "amount")
                assert (region["行数"], region["空值数"], region["出现次数"]) == ("8", "1", "4")
                assert (amount["最小值"], amount["最大值"]) == ("88.0", "310.0")
            finally:
                server.terminate()
                try:
                    server.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    server.kill()
                    server.wait(timeout=5)

    assert hashlib.sha256(DATABASE.read_bytes()).digest() == original_digest, "分析修改了示例数据库"
    print("字段分析 CLI、网页、CSV 与数据库只读性检查通过。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
