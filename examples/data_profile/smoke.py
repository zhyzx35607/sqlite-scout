#!/usr/bin/env python3
"""安装后真实运行 profile CLI 与本地网页，核对示例字段统计及 CSV。

从仓库根目录运行 ``python3 -m pip install -e .`` 后，执行
``python3 examples/data_profile/smoke.py``。脚本只启动本机临时网页，
不访问外部服务，并会核对分析期间示例数据库未被修改。
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import math
import shutil
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any
from urllib.error import URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen


ROOT = Path(__file__).resolve().parents[2]
DEMO_DATABASE = Path(__file__).resolve().with_name("orders.sqlite")


def request(url: str) -> tuple[int, Any, bytes]:
    with urlopen(Request(url), timeout=5) as response:
        return response.status, response.headers, response.read()


def free_port() -> int:
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        return int(listener.getsockname()[1])


def wait_for_server(process: subprocess.Popen, base_url: str, log_path: Path) -> None:
    deadline = time.monotonic() + 15
    while time.monotonic() < deadline:
        if process.poll() is not None:
            raise RuntimeError(f"本地网页进程提前退出：\n{log_path.read_text(encoding='utf-8', errors='replace')}")
        try:
            status, _, _ = request(base_url + "/")
            if status == 200:
                return
        except (URLError, TimeoutError, OSError):
            time.sleep(0.15)
    raise RuntimeError(f"等待本地网页启动超时：\n{log_path.read_text(encoding='utf-8', errors='replace')}")


def read_profile_csv(path: Path) -> dict[str, dict[str, str]]:
    with path.open(encoding="utf-8-sig", newline="") as handle:
        rows = list(csv.DictReader(handle))
    assert len(rows) == 7, f"应为7个字段各生成一行统计，实际为{len(rows)}行"
    return {row["字段"]: row for row in rows}


def assert_close(value: str, expected: float, label: str) -> None:
    actual = float(value.rstrip("%"))
    if value.endswith("%"):
        actual /= 100
    assert math.isclose(actual, expected, abs_tol=1e-9), f"{label}应为{expected}，实际为{value}"


def assert_common_values(row: dict[str, str], expected: list[dict[str, Any]]) -> None:
    actual = json.loads(row["常见值"])
    assert actual == expected, f"字段{row['字段']}常见值不正确：{actual!r}"


def verify_profile_csv(path: Path) -> None:
    rows = read_profile_csv(path)
    assert set(rows) == {"order_id", "region", "amount", "quantity", "status", "order_date", "note"}
    assert all(row["总行数"] == "8" for row in rows.values()), "每个字段的总行数应为8"
    assert rows["order_id"]["实际类型"] == "integer"
    assert rows["order_id"]["SQLite 亲和类型"] == "INTEGER"
    assert rows["amount"]["实际类型"] == "real"
    assert rows["amount"]["SQLite 亲和类型"] == "REAL"
    assert rows["status"]["实际类型"] == "text"
    assert rows["status"]["SQLite 亲和类型"] == "TEXT"

    region = rows["region"]
    assert region["空值数"] == "1" and region["唯一值数"] == "3"
    assert_close(region["空值比例"], 0.125, "region空值比例")
    assert_common_values(
        region,
        [{"value": "华东", "count": 4}, {"value": "华南", "count": 2}, {"value": "华北", "count": 1}],
    )

    amount = rows["amount"]
    assert amount["空值数"] == "2" and amount["唯一值数"] == "5"
    assert_close(amount["空值比例"], 0.25, "amount空值比例")
    assert math.isclose(float(amount["最小值"]), 88.0)
    assert math.isclose(float(amount["最大值"]), 310.0)

    quantity = rows["quantity"]
    assert quantity["空值数"] == "1" and quantity["唯一值数"] == "4"
    assert math.isclose(float(quantity["最小值"]), 1)
    assert math.isclose(float(quantity["最大值"]), 4)

    status = rows["status"]
    assert status["空值数"] == "0" and status["唯一值数"] == "4"
    assert_common_values(
        status,
        [
            {"value": "已完成", "count": 4},
            {"value": "已发货", "count": 2},
            {"value": "已取消", "count": 1},
            {"value": "待付款", "count": 1},
        ],
    )

    note = rows["note"]
    assert note["空值数"] == "1" and note["唯一值数"] == "3"
    assert_common_values(
        note,
        [{"value": "加急", "count": 4}, {"value": "补货", "count": 2}, {"value": "", "count": 1}],
    )


def assert_api_profile(payload: dict[str, Any]) -> None:
    """核对网页端返回的数据与固定示例内容一致。"""
    assert payload["table"] == "orders" and payload["row_count"] == 8
    columns = {column["name"]: column for column in payload["columns"]}
    assert set(columns) == {"order_id", "region", "amount", "quantity", "status", "order_date", "note"}
    assert columns["order_id"]["affinity"] == "INTEGER"
    assert columns["order_id"]["observed_types"] == ["integer"]
    assert columns["amount"]["affinity"] == "REAL"
    assert columns["amount"]["observed_types"] == ["real"]
    assert columns["status"]["affinity"] == "TEXT"
    assert columns["status"]["observed_types"] == ["text"]

    region = columns["region"]
    assert region["null_count"] == 1 and region["unique_count"] == 3
    assert_close(str(region["null_ratio"]), 0.125, "网页region空值比例")
    assert region["common_values"][:2] == [
        {"value": "华东", "count": 4},
        {"value": "华南", "count": 2},
    ]

    amount = columns["amount"]
    assert amount["null_count"] == 2 and amount["unique_count"] == 5
    assert math.isclose(amount["min_value"], 88.0)
    assert math.isclose(amount["max_value"], 310.0)

    status = columns["status"]
    assert status["common_values"][0] == {"value": "已完成", "count": 4}


def verify_web_csv(content: bytes) -> None:
    import io

    rows = list(csv.DictReader(io.StringIO(content.decode("utf-8-sig"), newline="")))
    assert rows and {row["字段名"] for row in rows} == {
        "order_id", "region", "amount", "quantity", "status", "order_date", "note"
    }
    region = next(row for row in rows if row["字段名"] == "region" and row["常见值"] == "华东")
    assert region["行数"] == "8" and region["空值数"] == "1" and region["出现次数"] == "4"
    amount = next(row for row in rows if row["字段名"] == "amount")
    assert amount["最小值"] == "88.0" and amount["最大值"] == "310.0"
    note = next(row for row in rows if row["字段名"] == "note" and row["常见值"] == "加急")
    assert note["出现次数"] == "4"


def main() -> int:
    parser = argparse.ArgumentParser(
        description="验证已安装的 SQLite 字段分析命令、本地网页、CSV 与只读性。",
        epilog=(
            "运行步骤（在仓库根目录）：\n"
            "  python3 -m pip install -e .\n"
            "  python3 examples/data_profile/create_demo.py\n"
            "  python3 examples/data_profile/smoke.py"
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.parse_args()
    installed_cli = shutil.which("sqlite-scout")
    if installed_cli is None:
        parser.error("PATH 中未找到 sqlite-scout，请先安装本项目后再运行此冒烟脚本")

    with tempfile.TemporaryDirectory(prefix="sqlite-scout-profile-", dir=ROOT) as temporary_directory:
        scratch = Path(temporary_directory)
        executable = Path(installed_cli)

        database = DEMO_DATABASE
        original_digest = hashlib.sha256(database.read_bytes()).digest()

        cli_csv = scratch / "profile-cli.csv"
        subprocess.run(
            [executable, "profile", str(database), "--table", "orders", "--csv", str(cli_csv)],
            cwd=ROOT,
            check=True,
        )
        verify_profile_csv(cli_csv)

        port = free_port()
        log_path = scratch / "web.log"
        with log_path.open("w", encoding="utf-8") as log_file:
            server = subprocess.Popen(
                [
                    executable,
                    "open",
                    str(database),
                    "--host",
                    "127.0.0.1",
                    "--port",
                    str(port),
                    "--no-browser",
                ],
                cwd=ROOT,
                stdout=log_file,
                stderr=subprocess.STDOUT,
            )
            base_url = f"http://127.0.0.1:{port}"
            try:
                wait_for_server(server, base_url, log_path)
                page_status, _, page = request(base_url + "/")
                page_text = page.decode("utf-8", errors="replace")
                assert page_status == 200 and "orders" in page_text
                assert 'id="open-profile"' in page_text, "表详情页缺少字段分析入口"
                assert 'id="profile-search"' in page_text, "字段分析面板缺少字段搜索"
                assert 'id="download-profile"' in page_text, "字段分析面板缺少 CSV 导出入口"

                api_status, _, api_bytes = request(
                    base_url + f"/api/profile?{urlencode({'table': 'orders'})}"
                )
                assert api_status == 200, f"字段分析网页 API 返回 HTTP {api_status}"
                assert_api_profile(json.loads(api_bytes))

                web_csv_status, web_csv_headers, web_csv = request(
                    base_url + f"/profile.csv?{urlencode({'table': 'orders'})}"
                )
                assert web_csv_status == 200 and "text/csv" in web_csv_headers.get("Content-Type", "")
                verify_web_csv(web_csv)
            finally:
                server.terminate()
                try:
                    server.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    server.kill()
                    server.wait(timeout=5)

        assert hashlib.sha256(database.read_bytes()).digest() == original_digest, "分析过程修改了原始数据库"

    print("字段分析 CLI、网页 API、网页 CSV 与只读性检查通过。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
