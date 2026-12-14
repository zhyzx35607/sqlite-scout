#!/usr/bin/env python3
"""用真实 Chromium 操作网页，核对带参数查询的计划步骤。"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import socket
import sqlite3
import subprocess
import sys
import tempfile
import time
from urllib.error import URLError
from urllib.request import urlopen

from smoke_query_plan import (
    CREATE_INDEX,
    DEMO,
    JOIN_PARAMETERS,
    JOIN_SQL,
    PARAMETERS,
    ROOT,
    SQL,
    direct_plan,
)

SORT_SQL = (
    "SELECT order_id, customer_name, total_amount FROM orders "
    "WHERE customer_id = :customer_id ORDER BY total_amount DESC"
)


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
            with urlopen(url, timeout=3) as response:
                if response.status == 200:
                    return
        except (URLError, TimeoutError, OSError):
            time.sleep(0.15)
    raise RuntimeError(f"等待网页启动超时：\n{log_path.read_text(encoding='utf-8', errors='replace')}")


def verify_copy_matches_plan(page, sql: str) -> None:
    page.locator("#query-plan-view .query-plan-copy").click()
    copied = page.evaluate("navigator.clipboard.readText()")
    expected_copy = page.evaluate(
        """(sql) => {
          const plan = document.querySelector("#query-plan-view .query-plan");
          const lines = [
            "SQLite 查询计划说明",
            `SQL：${sql}`,
            `总体：${plan.querySelector(".query-plan-heading span").textContent.trim()}`,
          ];
          const scan = plan.querySelector(".plan-scan span");
          const index = plan.querySelector(".plan-index span");
          if (scan) lines.push(`全表扫描：${scan.textContent.trim()}`);
          if (index) lines.push(`使用索引：${index.textContent.trim()}`);
          lines.push("计划步骤：");
          const appendSteps = (list, depth = 0) => {
            for (const step of list?.children || []) {
              if (!step.matches("li.plan-step")) continue;
              const summary = step.querySelector(":scope > div").textContent.trim();
              const detail = step.querySelector(":scope > details.plan-raw code").textContent.trim();
              lines.push(`${"  ".repeat(depth)}- ${summary}（${detail}）`);
              appendSteps(step.querySelector(":scope > ol.query-plan-children"), depth + 1);
            }
          };
          appendSteps(plan.querySelector(".query-plan-steps"));
          return lines.join("\\n");
        }""",
        sql,
    )
    assert copied == expected_copy, f"剪贴板内容与页面计划不一致：{copied!r} != {expected_copy!r}"
    page.locator("#notice").filter(has_text="查询计划说明已复制。").wait_for()


def verify_join_plan(
    page,
    expected: list[tuple[int, int, int, str]],
    *,
    query_results: bool,
) -> None:
    page.locator("#sql-editor").fill(JOIN_SQL)
    page.locator('#query-parameter-fields [data-query-parameter="minimum_customer_id"]').fill("37")
    if query_results:
        page.locator("#run-query").click()
        page.locator("#query-result-table").wait_for()
        result = page.locator("#query-result-table").inner_text()
        assert "customer_name" in result.lower() and "客户037" in result, result
    else:
        page.locator("#show-query-plan").click()
    page.locator("#query-plan-view .query-plan").wait_for()
    actual = page.locator("#query-plan-view .plan-raw code").all_text_contents()
    expected_details = [row[3] for row in expected]
    assert actual == expected_details, f"页面步骤与 SQLite 原始计划不一致：{actual!r} != {expected_details!r}"
    rendered = page.locator("#query-plan-view").inner_text()
    assert "全表扫描 orders" in rendered, rendered
    assert "通过索引 INTEGER PRIMARY KEY 检索 customers" in rendered, rendered
    assert "连接步骤 1/2：全表扫描 orders" in rendered, rendered
    assert "连接步骤 2/2（左连接）：通过索引 INTEGER PRIMARY KEY 检索 customers" in rendered, rendered
    verify_copy_matches_plan(page, JOIN_SQL)


def verify_indexed_plan(page, expected: list[tuple[int, int, int, str]]) -> None:
    page.locator("#sql-editor").fill(SQL)
    page.locator('#query-parameter-fields [data-query-parameter="customer_id"]').fill("37")
    page.locator("#show-query-plan").click()
    page.locator("#query-plan-view .query-plan").wait_for()
    actual = page.locator("#query-plan-view .plan-raw code").all_text_contents()
    expected_details = [row[3] for row in expected]
    assert actual == expected_details, f"页面步骤与 SQLite 原始计划不一致：{actual!r} != {expected_details!r}"
    rendered = page.locator("#query-plan-view").inner_text()
    index_indicator = page.locator("#query-plan-view .plan-index")
    assert index_indicator.count() == 1, rendered
    assert "idx_orders_customer_id" in index_indicator.inner_text(), rendered
    assert page.locator("#query-plan-view .plan-scan").count() == 0, rendered
    assert "全表扫描 orders" not in rendered, rendered
    verify_copy_matches_plan(page, SQL)


def cached_chromium_executable(playwright) -> Path | None:
    expected = Path(playwright.chromium.executable_path)
    configured_cache = os.environ.get("PLAYWRIGHT_BROWSERS_PATH")
    cache_root = (
        Path(configured_cache).expanduser()
        if configured_cache and configured_cache != "0"
        else Path.home() / ".cache" / "ms-playwright"
    )
    candidates = [
        *cache_root.glob(
            "chromium_headless_shell-*/chrome-headless-shell-linux64/chrome-headless-shell"
        ),
        *cache_root.glob("chromium-*/chrome-linux64/chrome"),
        *cache_root.glob("chromium-*/chrome-linux/chrome"),
    ]
    candidates = [candidate for candidate in candidates if candidate.is_file()]
    if candidates:
        def build_number(path: Path) -> tuple[int, ...]:
            match = re.search(r"chromium(?:_headless_shell)?-(\d+)", str(path))
            return (int(match.group(1)),) if match else (0,)

        return max(candidates, key=build_number)
    if expected.is_file():
        return None
    else:
        raise FileNotFoundError(
            f"Playwright 期望的 Chromium 不存在：{expected}；缓存目录也没有可用 Chromium：{cache_root}"
        )


def short_temp_alias(temp_root: Path) -> Path:
    for suffix in range(100):
        alias = temp_root.parent / f".pw-{os.getpid()}-{suffix}"
        try:
            alias.symlink_to(temp_root, target_is_directory=True)
        except FileExistsError:
            continue
        return alias
    raise FileExistsError(f"无法在临时目录父级创建短路径别名：{temp_root.parent}")


def plan_tree_from_rows(rows: list[tuple[int, int, int, str]]) -> list[dict]:
    nodes = {
        step_id: {"id": step_id, "parent": parent_id, "detail": detail, "children": []}
        for step_id, parent_id, _notused, detail in rows
    }
    roots = []
    for step_id, parent_id, _notused, _detail in rows:
        node = nodes[step_id]
        parent = nodes.get(parent_id)
        if parent is None or parent is node:
            roots.append(node)
        else:
            parent["children"].append(node)
    return roots


def rendered_plan_tree(page) -> list[dict]:
    return page.evaluate(
        """() => {
          const collect = (list) => Array.from(list?.children || [])
            .filter((step) => step.matches("li.plan-step"))
            .map((step) => ({
              summary: step.querySelector(":scope > div").textContent.trim(),
              detail: step.querySelector(":scope > details.plan-raw code").textContent.trim(),
              children: collect(step.querySelector(":scope > ol.query-plan-children")),
            }));
          return collect(document.querySelector("#query-plan-view .query-plan-steps"));
        }"""
    )


def verify_plan_scenario(
    page,
    sql: str,
    parameters: dict[str, str],
    expected: list[tuple[int, int, int, str]],
    *,
    scenario: str,
    expected_kind: str,
    browser_requests: list[dict[str, str]],
    screenshot: Path | None = None,
) -> dict:
    page.locator("#sql-editor").fill(sql)
    for name, value in parameters.items():
        page.locator(f'#query-parameter-fields [data-query-parameter="{name}"]').fill(value)

    request_start = len(browser_requests)
    with page.expect_response(
        lambda response: response.url.endswith("/api/query-plan")
        and response.request.method == "POST",
        timeout=10_000,
    ) as response_info:
        page.locator("#show-query-plan").click()
    response = response_info.value
    assert response.status == 200, f"{scenario} 计划 API 返回 {response.status}"
    page.locator("#notice").filter(has_text="查询计划已读取。").wait_for()
    page.locator("#query-plan-view .query-plan").wait_for()

    requests = browser_requests[request_start:]
    query_requests = [request for request in requests if request["url"].endswith("/api/query")]
    plan_requests = [request for request in requests if request["url"].endswith("/api/query-plan")]
    assert not query_requests, f"仅查看计划时不应执行原查询：{query_requests!r}"
    assert len(plan_requests) == 1, f"应恰好发送一次计划请求：{requests!r}"

    request_payload = json.loads(response.request.post_data or "{}")
    assert request_payload == {"sql": sql, "parameters": parameters}, request_payload
    api_payload = response.json()
    assert api_payload["sql"] == sql, api_payload.get("sql")
    api_rows = [
        (step["id"], step["parent"], step["notused"], step["detail"])
        for step in api_payload["steps"]
    ]
    assert api_rows == expected, f"{scenario} API 与 SQLite 原始计划不一致：{api_rows!r} != {expected!r}"

    expected_children: dict[int, list[int]] = {row[0]: [] for row in expected}
    plan_ids = set(expected_children)
    for step_id, parent_id, _notused, _detail in expected:
        if parent_id in plan_ids and parent_id != step_id:
            expected_children[parent_id].append(step_id)
    for step in api_payload["steps"]:
        assert step["children"] == expected_children[step["id"]], (
            f"{scenario} API 父子关系与 SQLite 计划不一致：{step!r}"
        )

    webpage_tree = rendered_plan_tree(page)
    raw_tree = plan_tree_from_rows(expected)

    def details_only(nodes: list[dict]) -> list[dict]:
        return [
            {"detail": node["detail"], "children": details_only(node["children"])}
            for node in nodes
        ]

    actual_web_tree = details_only(webpage_tree)
    expected_web_tree = details_only(raw_tree)
    assert actual_web_tree == expected_web_tree, (
        f"{scenario} 网页父子树与 SQLite 原始计划不一致："
        f"{actual_web_tree!r} != {expected_web_tree!r}"
    )
    actual_details = page.locator("#query-plan-view .plan-raw code").all_text_contents()
    expected_details = [row[3] for row in expected]
    assert actual_details == expected_details, (
        f"{scenario} 网页 detail 与 SQLite 原始计划不一致："
        f"{actual_details!r} != {expected_details!r}"
    )

    rendered_text = page.locator("#query-plan-view").inner_text()
    if expected_kind == "scan":
        assert any(detail == "SCAN orders" for detail in expected_details), expected_details
        assert "全表扫描 orders" in rendered_text, rendered_text
        assert page.locator("#query-plan-view .plan-scan").count() == 1, rendered_text
        assert page.locator("#query-plan-view .plan-index").count() == 0, rendered_text
    elif expected_kind == "index":
        assert any(
            "USING INDEX idx_orders_customer_id" in detail for detail in expected_details
        ), expected_details
        index_indicator = page.locator("#query-plan-view .plan-index")
        assert index_indicator.count() == 1, rendered_text
        assert "idx_orders_customer_id" in index_indicator.inner_text(), rendered_text
        assert "全表扫描 orders" not in rendered_text, rendered_text
    elif expected_kind == "temporary-sort":
        assert any(
            detail == "USE TEMP B-TREE FOR ORDER BY" for detail in expected_details
        ), expected_details
        assert any(step["kind"] == "temporary_sort" for step in api_payload["steps"]), api_payload
        assert "使用临时 B 树排序" in rendered_text, rendered_text
    else:
        raise ValueError(f"未知计划场景类型：{expected_kind}")

    verify_copy_matches_plan(page, sql)
    webpage_output = {
        "heading": page.locator("#query-plan-view .query-plan-heading span").inner_text().strip(),
        "tree": webpage_tree,
        "raw_details": actual_details,
        "text": rendered_text,
    }
    if screenshot is not None:
        screenshot.parent.mkdir(parents=True, exist_ok=True)
        page.locator("#query-plan-view details.plan-raw").evaluate_all(
            "(elements) => elements.forEach((element) => { element.open = true; })"
        )
        page.screenshot(path=str(screenshot), full_page=True)

    return {
        "sql": sql,
        "parameters": parameters,
        "sqlite": {
            "steps": [
                {"id": step_id, "parent": parent_id, "notused": notused, "detail": detail}
                for step_id, parent_id, notused, detail in expected
            ],
            "tree": raw_tree,
        },
        "api": {"request": request_payload, "response": api_payload},
        "webpage": webpage_output,
        "screenshot": screenshot.name if screenshot is not None else None,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--require-browser", action="store_true", help="Playwright 或 Chromium 不可用时返回失败")
    parser.add_argument("--evidence-dir", type=Path, help="保存真实计划 JSON 与各场景截图的目录")
    args = parser.parse_args()
    try:
        from playwright.sync_api import Error as PlaywrightError
        from playwright.sync_api import sync_playwright
    except ImportError as error:
        if args.require_browser:
            raise RuntimeError("缺少 Playwright，请安装 playwright 并配置可用的 Chromium 浏览器缓存") from error
        print("跳过：缺少 Playwright，请用 --require-browser 将浏览器依赖缺失视为失败。")
        return 0

    environment = os.environ.copy()
    environment["PYTHONPATH"] = os.pathsep.join(
        part for part in (str(ROOT / "src"), environment.get("PYTHONPATH", "")) if part
    )
    evidence_dir = args.evidence_dir.expanduser().resolve() if args.evidence_dir else None
    if evidence_dir is not None:
        evidence_dir.mkdir(parents=True, exist_ok=True)
    scenarios = {}
    with tempfile.TemporaryDirectory(
        prefix="smoke-query-plan-browser-", dir=os.environ.get("TMPDIR") or None
    ) as scratch_name:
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
        with sqlite3.connect(database) as connection:
            connection.executescript(
                "CREATE TABLE customers (customer_id INTEGER PRIMARY KEY, customer_name TEXT NOT NULL);"
                "INSERT INTO customers SELECT DISTINCT customer_id, customer_name FROM orders;"
            )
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
                wait_for_server(server, base_url, log_path)
                temp_root = Path(os.environ.get("TMPDIR") or tempfile.gettempdir()).expanduser().resolve()
                temp_alias = short_temp_alias(temp_root)
                previous_tempdir = tempfile.tempdir
                original_temp_env = environment.get("TMPDIR")
                tempfile.tempdir = str(temp_alias)
                environment["TMPDIR"] = str(temp_alias)
                try:
                    with sync_playwright() as playwright:
                        try:
                            executable = cached_chromium_executable(playwright)
                            browser = playwright.chromium.launch(
                                headless=True,
                                **({"executable_path": str(executable)} if executable else {}),
                            )
                        except (PlaywrightError, FileNotFoundError) as error:
                            if args.require_browser:
                                raise RuntimeError(f"无法启动 Chromium：{error}") from error
                            print(f"跳过：Chromium 不可用（{error}）。使用 --require-browser 可将缺失环境视为失败。")
                            return 0
                        browser_version = browser.version
                        try:
                            context = browser.new_context(permissions=["clipboard-read", "clipboard-write"])
                            try:
                                page = context.new_page()
                                page.set_viewport_size({"width": 1280, "height": 960})
                                console_errors: list[str] = []
                                page_errors: list[str] = []
                                server_errors: list[tuple[int, str]] = []
                                browser_requests: list[dict[str, str]] = []
                                page.on(
                                    "request",
                                    lambda request: browser_requests.append({"method": request.method, "url": request.url}),
                                )
                                page.on(
                                    "console",
                                    lambda message: console_errors.append(message.text) if message.type == "error" else None,
                                )
                                page.on("pageerror", lambda error: page_errors.append(str(error)))
                                page.on(
                                    "response",
                                    lambda response: server_errors.append((response.status, response.url))
                                    if response.status >= 500 else None,
                                )
                                page.goto(base_url, wait_until="networkidle")
                                before_scan = hashlib.sha256(database.read_bytes()).hexdigest()
                                scan_plan = direct_plan(database, SQL, PARAMETERS)
                                scenarios["full-scan"] = verify_plan_scenario(
                                    page, SQL, {"customer_id": "37"}, scan_plan,
                                    scenario="无索引扫描", expected_kind="scan", browser_requests=browser_requests,
                                    screenshot=evidence_dir / "full-scan.png" if evidence_dir else None,
                                )
                                after_scan = hashlib.sha256(database.read_bytes()).hexdigest()
                                assert before_scan == after_scan, "查看无索引计划修改了数据库文件"
                                scenarios["full-scan"]["database_sha256"] = {"before": before_scan, "after": after_scan}
                                join_plan = direct_plan(database, JOIN_SQL, JOIN_PARAMETERS)
                                assert any(row[3] == "SCAN orders" for row in join_plan), join_plan
                                assert any(
                                    row[3] == "SEARCH customers USING INTEGER PRIMARY KEY (rowid=?) LEFT-JOIN"
                                    for row in join_plan
                                ), join_plan
                                verify_join_plan(page, join_plan, query_results=True)
                                verify_join_plan(page, join_plan, query_results=False)

                                subprocess.run(
                                    [sys.executable, str(CREATE_INDEX), "--database", str(database)],
                                    cwd=ROOT,
                                    env=environment,
                                    check=True,
                                    capture_output=True,
                                    text=True,
                                )
                                indexed_plan = direct_plan(database, SQL, PARAMETERS)
                                assert any("USING INDEX idx_orders_customer_id" in row[3] for row in indexed_plan), indexed_plan
                                before_indexed = hashlib.sha256(database.read_bytes()).hexdigest()
                                verify_indexed_plan(page, indexed_plan)
                                scenarios["index-search"] = verify_plan_scenario(
                                    page, SQL, {"customer_id": "37"}, indexed_plan,
                                    scenario="建立索引后的同一查询", expected_kind="index", browser_requests=browser_requests,
                                    screenshot=evidence_dir / "index-search.png" if evidence_dir else None,
                                )
                                sort_plan = direct_plan(database, SORT_SQL, PARAMETERS)
                                scenarios["temporary-sort"] = verify_plan_scenario(
                                    page, SORT_SQL, {"customer_id": "37"}, sort_plan,
                                    scenario="临时排序", expected_kind="temporary-sort", browser_requests=browser_requests,
                                    screenshot=evidence_dir / "temporary-sort.png" if evidence_dir else None,
                                )
                                compound_sql = (
                                    "SELECT customer_name FROM orders WHERE customer_id = :customer_id "
                                    "UNION ALL SELECT customer_name FROM orders WHERE customer_id = :customer_id"
                                )
                                compound_plan = direct_plan(database, compound_sql, PARAMETERS)
                                assert any(row[1] in {step[0] for step in compound_plan} for row in compound_plan), compound_plan
                                scenarios["parent-child"] = verify_plan_scenario(
                                    page, compound_sql, {"customer_id": "37"}, compound_plan,
                                    scenario="父子计划节点", expected_kind="index", browser_requests=browser_requests,
                                    screenshot=evidence_dir / "parent-child.png" if evidence_dir else None,
                                )
                                after_indexed = hashlib.sha256(database.read_bytes()).hexdigest()
                                assert before_indexed == after_indexed, "查看索引、排序或父子计划修改了数据库文件"
                                for name in ("index-search", "temporary-sort", "parent-child"):
                                    scenarios[name]["database_sha256"] = {"before": before_indexed, "after": after_indexed}
                                assert not console_errors, console_errors
                                assert not page_errors, page_errors
                                assert not server_errors, server_errors
                                if evidence_dir is not None:
                                    (evidence_dir / "plans.json").write_text(
                                        json.dumps({
                                            "browser_version": browser_version,
                                            "sqlite_version": sqlite3.sqlite_version,
                                            "console_errors": console_errors,
                                            "page_errors": page_errors,
                                            "http_5xx": server_errors,
                                            "scenarios": scenarios,
                                        }, ensure_ascii=False, indent=2) + "\n",
                                        encoding="utf-8",
                                    )
                            finally:
                                context.close()
                        finally:
                            browser.close()
                finally:
                    tempfile.tempdir = previous_tempdir
                    if original_temp_env is None:
                        environment.pop("TMPDIR", None)
                    else:
                        environment["TMPDIR"] = original_temp_env
                    temp_alias.unlink()
            finally:
                if server.poll() is None:
                    server.terminate()
                    try:
                        server.wait(timeout=5)
                    except subprocess.TimeoutExpired:
                        server.kill()
                        server.wait(timeout=5)

    print(
        f"通过：Chromium {browser_version} 实际操作查询结果页和 SQL 编辑器；"
        "全表扫描、索引查找、临时排序、父子节点与左连接顺序均与 SQLite 原始计划一致；"
        "查看计划未调用查询接口、未修改数据库，复制文本与页面一致，浏览器无错误。"
    )
    if evidence_dir is not None:
        print(f"验收证据：{evidence_dir / 'plans.json'}（含 4 张截图）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
