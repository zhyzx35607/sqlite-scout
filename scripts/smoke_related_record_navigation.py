#!/usr/bin/env python3
"""通过正式 CLI、临时 SQLite 和真实 HTTP 验证外键关联导航。"""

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
from urllib.parse import quote, urlencode
from urllib.request import urlopen


ROOT = Path(__file__).resolve().parents[1]


def create_database(path: Path) -> None:
    with sqlite3.connect(path) as connection:
        connection.executescript(
            '''
            PRAGMA foreign_keys = OFF;
            CREATE TABLE "客户" (
                "客户编号" TEXT NOT NULL,
                "地区" TEXT NOT NULL,
                "姓名" TEXT NOT NULL,
                PRIMARY KEY ("客户编号", "地区")
            );
            CREATE TABLE "订单" (
                "订单号" INTEGER PRIMARY KEY,
                "客户编号" TEXT,
                "客户地区" TEXT,
                "订单状态" TEXT NOT NULL,
                FOREIGN KEY ("客户编号", "客户地区") REFERENCES "客户" ("客户编号", "地区")
            );
            CREATE TABLE "订单明细" (
                "订单号" INTEGER NOT NULL REFERENCES "订单" ("订单号"),
                "行号" INTEGER NOT NULL,
                "商品" TEXT NOT NULL,
                PRIMARY KEY ("订单号", "行号")
            );
            INSERT INTO "客户" VALUES ('C101', '上海', '林晓'), ('C101', '杭州', '程明');
            INSERT INTO "订单明细" VALUES (5001, 1, '帆布包'), (5001, 2, '保温杯');
            '''
        )
        connection.executemany(
            'INSERT INTO "订单" VALUES (?, ?, ?, ?)',
            [(order_id, "C101", "上海", "已完成") for order_id in range(5001, 5028)]
            + [
                (5901, "C101", "杭州", "同号异区客户"),
                (5997, "C101", None, "部分空外键"),
                (5998, None, None, "空外键"),
                (5999, "不存在的客户", "火星", "悬空外键"),
            ],
        )


def verify_database(path: Path) -> None:
    with sqlite3.connect(path.as_uri() + "?mode=ro", uri=True) as connection:
        connection.execute("PRAGMA query_only=ON")
        assert connection.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        assert connection.execute('SELECT count(*) FROM "客户"').fetchone()[0] == 2
        assert connection.execute('SELECT count(*) FROM "订单"').fetchone()[0] == 31
        assert connection.execute('SELECT count(*) FROM "订单明细"').fetchone()[0] == 2
        assert len(connection.execute("PRAGMA foreign_key_check").fetchall()) == 1


def free_port() -> int:
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        return int(listener.getsockname()[1])


def request(url: str) -> tuple[int, bytes]:
    try:
        response = urlopen(url, timeout=3)
    except HTTPError as error:
        response = error
    with response:
        return response.status, response.read()


def api(base_url: str, route: str, table: str, *, expected_status: int = 200, **parameters) -> dict:
    query = {
        name: json.dumps(value, ensure_ascii=False) if isinstance(value, dict) else value
        for name, value in parameters.items()
    }
    url = f"{base_url}/api/{route}/{quote(table, safe='')}?{urlencode(query)}"
    status, body = request(url)
    assert status == expected_status, f"{url}: HTTP {status}: {body.decode('utf-8', errors='replace')}"
    payload = json.loads(body)
    assert isinstance(payload, dict), f"{url} 没有返回 JSON 对象"
    return payload


def relationship(record: dict, table: str, direction: str) -> dict:
    matches = [
        relation for relation in record["relationships"]
        if relation["table"] == table and relation["direction"] == direction
    ]
    assert len(matches) == 1, f"未找到唯一关联：{table} / {direction}"
    return matches[0]


def verify_navigation(base_url: str) -> None:
    status, page = request(base_url + "/")
    assert status == 200
    for marker in ('lang="zh-CN"', 'id="record-title"', 'id="record-back"', 'id="related-table"'):
        assert marker in page.decode("utf-8"), f"主页缺少导航控件：{marker}"

    table = api(base_url, "table", "订单", page=1, page_size=25)
    assert table["total"] == 31 and table["primary_key"] == ["订单号"]
    assert table["record_keys"][0] == {"订单号": 5001}
    order = api(base_url, "record", "订单", key=table["record_keys"][0])
    assert order["values"]["订单号"] == 5001
    outgoing = relationship(order, "客户", "outgoing")
    assert outgoing["count"] == 1
    assert outgoing["columns"] == [
        {"record_column": "客户编号", "related_column": "客户编号"},
        {"record_column": "客户地区", "related_column": "地区"},
    ]
    foreign_keys = api(base_url, "foreign-keys", "订单")["foreign_keys"]
    assert len(foreign_keys) == 1 and foreign_keys[0]["id"] == outgoing["id"]
    customer_rows = api(base_url, "related", "订单", key=order["record_key"], relation=outgoing["id"])
    assert customer_rows["total"] == 1
    assert customer_rows["rows"] == [{"客户编号": "C101", "地区": "上海", "姓名": "林晓"}]
    assert customer_rows["record_keys"] == [{"客户编号": "C101", "地区": "上海"}]

    customer = api(base_url, "record", "客户", key=customer_rows["record_keys"][0])
    assert customer["values"] == customer_rows["rows"][0]
    incoming = relationship(customer, "订单", "incoming")
    assert incoming["count"] == 27
    related_pages = [
        api(base_url, "related", "客户", key=customer["record_key"], relation=incoming["id"], page=page_number)
        for page_number in (1, 2)
    ]
    for page_number, related in enumerate(related_pages, start=1):
        assert (related["page"], related["pages"], related["total"]) == (page_number, 2, 27)
        assert related["page_size"] == 25
        assert len(related["rows"]) == (25 if page_number == 1 else 2)
    order_keys = [key for related in related_pages for key in related["record_keys"]]
    assert order_keys == [{"订单号": order_id} for order_id in range(5001, 5028)]
    assert [row["订单号"] for related in related_pages for row in related["rows"]] == list(range(5001, 5028))
    last_order = api(base_url, "record", "订单", key=related_pages[1]["record_keys"][-1])
    assert last_order["values"]["订单号"] == 5027
    beyond_last_page = api(
        base_url, "related", "客户", key=customer["record_key"], relation=incoming["id"], page=3
    )
    assert beyond_last_page["total"] == 27 and beyond_last_page["rows"] == []

    items_relation = relationship(order, "订单明细", "incoming")
    assert items_relation["count"] == 2
    items = api(base_url, "related", "订单", key=order["record_key"], relation=items_relation["id"])
    assert items["total"] == 2
    assert [row["商品"] for row in items["rows"]] == ["帆布包", "保温杯"]
    item = api(base_url, "record", "订单明细", key=items["record_keys"][0])
    parent_relation = relationship(item, "订单", "outgoing")
    parent = api(base_url, "related", "订单明细", key=item["record_key"], relation=parent_relation["id"])
    assert parent["total"] == 1 and parent["record_keys"] == [order["record_key"]]

    for order_id in (5997, 5998, 5999):
        empty_order = api(base_url, "record", "订单", key={"订单号": order_id})
        empty_relation = relationship(empty_order, "客户", "outgoing")
        assert empty_relation["count"] == 0
        empty_rows = api(
            base_url, "related", "订单", key=empty_order["record_key"], relation=empty_relation["id"]
        )
        assert empty_rows["total"] == 0 and empty_rows["rows"] == [] and empty_rows["record_keys"] == []
    assert api(
        base_url, "related", "订单", key=order["record_key"], relation="missing", expected_status=400
    )["error"]
    assert api(base_url, "record", "客户", key={"客户编号": "C101"}, expected_status=400)["error"]


def wait_for_server(process: subprocess.Popen, base_url: str, log_path: Path) -> None:
    deadline = time.monotonic() + 20
    while time.monotonic() < deadline:
        if process.poll() is not None:
            break
        try:
            if request(base_url + "/")[0] == 200:
                return
        except (URLError, TimeoutError, OSError):
            pass
        time.sleep(0.15)
    raise RuntimeError(f"CLI 网页服务未启动：\n{log_path.read_text(encoding='utf-8', errors='replace')}")


def main() -> int:
    with tempfile.TemporaryDirectory(prefix="sqlite-scout-related-navigation-") as temporary:
        temporary_root = Path(temporary).resolve()
        database = temporary_root / "关联导航.sqlite3"
        log_path = temporary_root / "server.log"
        create_database(database)
        verify_database(database)
        original_digest = hashlib.sha256(database.read_bytes()).hexdigest()
        port = free_port()
        base_url = f"http://127.0.0.1:{port}"
        command = [
            sys.executable, "-m", "sqlite_scout", "open", str(database),
            "--host", "127.0.0.1", "--port", str(port), "--no-browser",
        ]
        environment = os.environ.copy()
        environment["PYTHONPATH"] = os.pathsep.join(
            value for value in (str(ROOT / "src"), environment.get("PYTHONPATH")) if value
        )
        with log_path.open("w", encoding="utf-8") as output:
            process = subprocess.Popen(command, cwd=ROOT, env=environment, stdout=output, stderr=subprocess.STDOUT)
            try:
                wait_for_server(process, base_url, log_path)
                verify_navigation(base_url)
            finally:
                if process.poll() is None:
                    process.terminate()
                    try:
                        process.wait(timeout=5)
                    except subprocess.TimeoutExpired:
                        process.kill()
                        process.wait(timeout=5)
        verify_database(database)
        assert hashlib.sha256(database.read_bytes()).hexdigest() == original_digest, "关联导航改变了 SQLite 文件"
        print("外键关联记录导航 HTTP 冒烟通过：正式 CLI、复合/单列外键、双向导航、分页、空值与悬空外键、错误响应")
        print(f"只读校验通过：31 条订单，2 条明细；SQLite SHA-256：{original_digest}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
