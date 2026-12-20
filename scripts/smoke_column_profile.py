#!/usr/bin/env python3
"""用真实 CLI、HTTP 和 Chromium 验证单字段分析及源数据库只读性。"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import socket
import sqlite3
import subprocess
import sys
import tempfile
import time
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qs, urlencode, urlsplit
from urllib.request import urlopen


ROOT = Path(__file__).resolve().parents[1]
TABLES = ("profile_values", "ranked_profile", "empty_profile")
CASES = (
    ("mixed-default", "profile_values", "value", 10, True),
    ("mixed-top-1", "profile_values", "value", 1, False),
    ("mixed-top-3", "profile_values", "value", 3, False),
    ("changed-column", "profile_values", "category", 3, False),
    ("ranked-default", "ranked_profile", "value", 10, True),
    ("ranked-top-3", "ranked_profile", "value", 3, False),
    ("empty-table", "empty_profile", "value", 10, True),
)


def require(condition: bool, message: str) -> None:
    if not condition:
        raise AssertionError(message)


def identifier(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


def read_database(path: Path) -> sqlite3.Connection:
    return sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)


def create_database(path: Path) -> None:
    with sqlite3.connect(path) as connection:
        connection.execute('CREATE TABLE "profile_values" ("value", "category")')
        values = [None, "", 0, "0", "beta", "alpha", "beta", "alpha", "华东", "华南", "华东", "华北"]
        connection.executemany(
            'INSERT INTO "profile_values" VALUES (?, ?)',
            [(value, "north" if index < 4 else "south") for index, value in enumerate(values)],
        )
        connection.execute('CREATE TABLE "ranked_profile" ("value" TEXT)')
        connection.executemany(
            'INSERT INTO "ranked_profile" VALUES (?)',
            [(f"rank-{rank:02d}",) for rank in range(1, 14) for occurrence in range(14 - rank)]
            + [(None,)],
        )
        connection.execute('CREATE TABLE "empty_profile" ("value")')


def database_snapshot(path: Path) -> tuple[object, object, str]:
    with read_database(path) as connection:
        schema = connection.execute(
            "SELECT type, name, tbl_name, sql FROM sqlite_master ORDER BY type, name"
        ).fetchall()
        contents = {}
        for table in TABLES:
            columns = connection.execute(f"PRAGMA table_info({identifier(table)})").fetchall()
            expressions = ["rowid"]
            for column in columns:
                quoted_column = identifier(str(column[1]))
                expressions.extend((f"typeof({quoted_column})", quoted_column))
            contents[table] = connection.execute(
                f"SELECT {', '.join(expressions)} FROM {identifier(table)} ORDER BY rowid"
            ).fetchall()
    return schema, contents, hashlib.sha256(path.read_bytes()).hexdigest()


def sql_oracle(path: Path, table: str, column: str, top: int) -> dict[str, object]:
    quoted_table, quoted_column = identifier(table), identifier(column)
    with read_database(path) as connection:
        total, non_null = connection.execute(
            f"SELECT COUNT(*), COUNT({quoted_column}) FROM {quoted_table}"
        ).fetchone()
        groups = connection.execute(
            f"SELECT typeof({quoted_column}), {quoted_column}, COUNT(*) "
            f"FROM {quoted_table} WHERE {quoted_column} IS NOT NULL "
            f"GROUP BY typeof({quoted_column}), {quoted_column} COLLATE BINARY "
            f"ORDER BY COUNT(*) DESC, typeof({quoted_column}) COLLATE BINARY, {quoted_column} COLLATE BINARY"
        ).fetchall()
        declared_type = next(
            str(field[2] or "")
            for field in connection.execute(f"PRAGMA table_info({quoted_table})")
            if field[1] == column
        )
        minimum, maximum = connection.execute(
            f"SELECT MIN({quoted_column}), MAX({quoted_column}) FROM {quoted_table} "
            f"WHERE typeof({quoted_column}) IN ('integer', 'real')"
        ).fetchone()
    observed = {storage_type for storage_type, value, count in groups}
    return {
        "table": table,
        "row_count": total,
        "columns": [{
            "name": column,
            "type": declared_type or "未声明",
            "declared_type": declared_type or None,
            "observed_types": [kind for kind in ("integer", "real", "text", "blob") if kind in observed],
            "null_count": total - non_null,
            "null_ratio": (total - non_null) / total if total else 0.0,
            "non_null_count": non_null,
            "unique_count": len(groups),
            "min_value": minimum,
            "max_value": maximum,
            "common_values": [
                {"storage_type": kind, "value": value, "count": count}
                for kind, value, count in groups[:top]
            ],
        }],
    }


def cli_environment() -> dict[str, str]:
    environment = os.environ.copy()
    environment.pop("PYTHONPATH", None)
    environment["PYTHONDONTWRITEBYTECODE"] = "1"
    return environment


def cli_common_value(item: dict[str, object]) -> str:
    value, count, kind = item["value"], item["count"], item["storage_type"]
    if kind == "text" and value == "":
        return f"''（空字符串，{count} 次）"
    display = json.dumps(value, ensure_ascii=False) if kind == "text" else str(value)
    label = {"integer": "整数", "real": "实数", "text": "文本", "blob": "二进制"}[kind]
    return f"{label} {display}（{count} 次）"


def check_cli_profile(stdout: str, expected: dict[str, object], top: int) -> None:
    column = expected["columns"][0]
    require(f"表：{expected['table']}，总行数：{expected['row_count']}" in stdout, "CLI 总行数与 SQL 不符")
    require("指定字段精确统计" in stdout and "不抽样" in stdout, "CLI 缺少精确统计范围说明")
    require(f"--top {top}" in stdout, "CLI 未说明常见值数量限制")
    require("空值数（NULL）" in stdout and "非空唯一值数" in stdout, "CLI 统计标题不完整")
    rows = [
        [cell.strip() for cell in line.split("|")]
        for line in stdout.splitlines()
        if "|" in line and line.split("|", 1)[0].strip() == column["name"]
    ]
    expected_cells = [
        column["name"], str(column["non_null_count"]), str(column["null_count"]),
        f"{column['null_ratio']:.2%}", str(column["unique_count"]),
    ]
    require(rows == [expected_cells], f"CLI 字段统计与独立 SQL 不符：{rows!r} != {[expected_cells]!r}")
    common_lines = [
        line.strip()
        for line in stdout.splitlines()
        if line.strip().startswith(tuple(f"{rank}. " for rank in range(1, top + 1)))
    ]
    expected_common = [
        f"{rank}. {cli_common_value(item)}"
        for rank, item in enumerate(column["common_values"], start=1)
    ]
    require(
        common_lines == expected_common,
        f"CLI 常见值、次数或稳定排序与独立 SQL 不符：{common_lines!r} != {expected_common!r}",
    )
    if not expected_common:
        require("常见值（value，按出现次数排序）：\n  —" in stdout, "CLI 空表缺少常见值空结果")
    if expected["row_count"] == 0:
        require("数据表为空" in stdout, "CLI 缺少空表提示")


def compare_payload(actual: dict[str, object], expected: dict[str, object]) -> None:
    require(actual.get("table") == expected["table"], "API 表名与 SQL 不符")
    require(actual.get("row_count") == expected["row_count"], "API 总行数与 SQL 不符")
    require(len(actual.get("columns", [])) == 1, "API 未仅返回指定字段")
    column = actual["columns"][0]
    for key, value in expected["columns"][0].items():
        require(column.get(key) == value, f"API {key} 与独立 SQL 不符：{column.get(key)!r} != {value!r}")


def free_port() -> int:
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        return int(listener.getsockname()[1])


def wait_for_server(process: subprocess.Popen[bytes], url: str) -> None:
    deadline = time.monotonic() + 20
    while time.monotonic() < deadline:
        require(process.poll() is None, "本地网页服务提前退出")
        try:
            with urlopen(url, timeout=2) as response:
                if response.status == 200:
                    return
        except (URLError, TimeoutError, OSError):
            time.sleep(0.2)
    raise RuntimeError("等待本地网页服务超时")


def stop_server(process: subprocess.Popen[bytes] | None) -> None:
    if process is not None and process.poll() is None:
        process.terminate()
        try:
            process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=5)


def chromium_executable(playwright) -> Path | None:
    if Path(playwright.chromium.executable_path).is_file():
        return None
    browser_root = Path(os.environ.get("PLAYWRIGHT_BROWSERS_PATH", Path.home() / ".cache" / "ms-playwright"))
    candidates = [
        candidate
        for directory in browser_root.glob("chromium-*")
        for candidate in (directory / "chrome-linux64" / "chrome", directory / "chrome-linux" / "chrome")
        if candidate.is_file()
    ]
    return max(candidates, key=lambda candidate: candidate.parent.parent.name) if candidates else None


def check_dom(page, expected: dict[str, object]) -> dict[str, object]:
    page.locator("#profile-results .profile-table tbody tr").wait_for()
    table = page.locator("#profile-results .profile-table")
    headers = table.locator("thead th").all_text_contents()
    rows = table.locator("tbody tr")
    require(rows.count() == 1, "网页未仅显示指定字段")
    cells = rows.locator("td").all_text_contents()
    actual = dict(zip(headers, (cell.strip() for cell in cells)))
    column = expected["columns"][0]
    expected_cells = {
        "字段": column["name"], "声明类型": column["type"],
        "实际类型": "、".join(column["observed_types"]) or "—",
        "行数": str(expected["row_count"]), "空值数（NULL）": str(column["null_count"]),
        "空值比例（NULL）": f"{column['null_ratio'] * 100:.1f}%",
        "非空值数": str(column["non_null_count"]), "非空唯一值数": str(column["unique_count"]),
        "最小值": "—" if column["min_value"] is None else str(column["min_value"]),
        "最大值": "—" if column["max_value"] is None else str(column["max_value"]),
    }
    for name, value in expected_cells.items():
        require(actual.get(name) == value, f"网页 {name} 与独立 SQL 不符：{actual.get(name)!r} != {value!r}")
    require(page.locator("#profile-row-count").inner_text() == f"共 {expected['row_count']} 行", "网页行数说明不正确")
    common = [
        [item.locator("span").inner_text(), item.locator("small").inner_text()]
        for item in table.locator("ol.profile-values > li").all()
    ]
    expected_common = [
        ['""（空字符串）' if item["value"] == "" else str(item["value"]),
         f"{item['storage_type']} · {item['count']} 次"]
        for item in column["common_values"]
    ]
    require(common == expected_common, f"网页常见值、类型、次数或排序与独立 SQL 不符：{common!r} != {expected_common!r}")
    if not expected["row_count"]:
        require("该表为空" in page.locator(".profile-empty-table").inner_text(), "网页缺少空表提示")
        require("空表没有可统计值" in page.locator(".profile-no-values").inner_text(), "网页空表常见值提示不正确")
    return {"cells": expected_cells, "common_values": common}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--artifacts", type=Path, default=ROOT / "docs" / "column-profile-smoke", help="脱敏日志和截图目录")
    parser.add_argument("--require-browser", action="store_true", help="兼容参数；真实 Chromium 校验始终必需")
    args = parser.parse_args()
    artifacts = args.artifacts.resolve()
    require(shutil.which("sqlite-scout") is not None, "未找到已安装的 sqlite-scout 命令；请先按 README 安装项目")
    artifacts.mkdir(parents=True, exist_ok=True)
    for name in ("mixed-default.png", "ranked-default.png", "empty-table.png", "summary.json", "cli-output.txt"):
        (artifacts / name).unlink(missing_ok=True)
    temporary_root = Path(os.environ.get("TMPDIR") or ROOT / ".tmp")
    temporary_root.mkdir(parents=True, exist_ok=True)
    evidence = {"status": "running", "fixture": "synthetic-only", "checks": [], "browser": {}, "read_only": False}
    cli_output = []
    failures = []
    replacements = [(str(ROOT), "<workspace>"), (str(Path.home()), "<home>")]

    def sanitize(value: str) -> str:
        for original, replacement in sorted(replacements, key=lambda item: len(item[0]), reverse=True):
            value = value.replace(original, replacement)
        return value

    def record(name: str, action) -> None:
        try:
            result = action()
            evidence["checks"].append({"name": name, "status": "passed", "result": result})
            print(f"通过：{name}")
        except Exception as error:
            message = sanitize(f"{type(error).__name__}: {error}")
            failures.append({"name": name, "error": message})
            evidence["checks"].append({"name": name, "status": "failed", "error": message})
            print(f"失败：{name}: {message}", file=sys.stderr)

    with tempfile.TemporaryDirectory(prefix="column-profile-", dir=temporary_root) as temporary:
        scratch = Path(temporary)
        database = scratch / "fixture.sqlite"
        replacements.extend(((str(database), "<fixture.sqlite>"), (str(scratch), "<scratch>")))
        create_database(database)
        original = database_snapshot(database)
        oracles = {name: sql_oracle(database, table, column, top) for name, table, column, top, default in CASES}
        evidence["sql_oracles"] = oracles

        def unchanged() -> None:
            require(database_snapshot(database) == original, "源数据库结构、类型化内容或 SHA-256 已改变")

        def cli(arguments: list[str]) -> subprocess.CompletedProcess[str]:
            completed = subprocess.run(
                ["sqlite-scout", *arguments], cwd=ROOT, env=cli_environment(),
                capture_output=True, text=True, encoding="utf-8", check=False, timeout=20,
            )
            command = " ".join(["$ sqlite-scout", *arguments])
            cli_output.append(sanitize(f"{command}\nexit={completed.returncode}\n{completed.stdout}{completed.stderr}"))
            unchanged()
            return completed

        for name, table, column, top, default in CASES:
            def check_cli(name=name, table=table, column=column, top=top, default=default):
                arguments = ["column-profile", str(database), "--table", table, "--column", column]
                if not default:
                    arguments.extend(("--top", str(top)))
                completed = cli(arguments)
                require(completed.returncode == 0, f"CLI 退出码错误：{completed.returncode}")
                check_cli_profile(completed.stdout, oracles[name], top)
            record(f"cli/{name}", check_cli)

        def check_help() -> None:
            completed = cli(["column-profile", "--help"])
            require(completed.returncode == 0, "CLI 帮助失败")
            require(all(argument in completed.stdout for argument in ("--table", "--column", "--top", "数据库")), "CLI 帮助参数不完整")
        record("cli/help", check_help)
        invalid_cases = (
            (["--table", "missing_profile", "--column", "value"], "找不到数据表：missing_profile"),
            (["--table", "profile_values", "--column", "missing_value"], "找不到字段：missing_value"),
            (["--table", "profile_values"], "--column"),
            (["--column", "value"], "--table"),
            *[( ["--table", "profile_values", "--column", "value", "--top", value], message)
              for value, message in (("0", "top 必须是正整数"), ("-1", "top 必须是正整数"), ("invalid", "invalid int value"))],
        )
        for index, (arguments, message) in enumerate(invalid_cases, start=1):
            def check_invalid(arguments=arguments, message=message):
                completed = cli(["column-profile", str(database), *arguments])
                require(completed.returncode != 0, "非法 CLI 参数未返回非零退出码")
                require(message in completed.stdout + completed.stderr, "非法 CLI 参数错误信息不正确")
            record(f"cli/invalid-{index}", check_invalid)

        process = None
        try:
            base_url = f"http://127.0.0.1:{free_port()}"
            replacements.append((base_url, "<local-server>"))
            environment = cli_environment()
            environment["SQLITE_SCOUT_DATA_DIR"] = str(scratch / "app-data")
            with (scratch / "server.log").open("wb") as server_log:
                process = subprocess.Popen(
                    ["sqlite-scout", "open", str(database), "--host", "127.0.0.1",
                     "--port", str(urlsplit(base_url).port), "--no-browser"],
                    cwd=ROOT, env=environment, stdout=server_log, stderr=subprocess.STDOUT,
                )
                wait_for_server(process, base_url)
                for name, table, column, top, default in CASES:
                    def check_http(name=name, table=table, column=column, top=top, default=default):
                        query = {"table": table, "column": column}
                        if not default:
                            query["top"] = str(top)
                        with urlopen(f"{base_url}/api/profile?{urlencode(query)}", timeout=10) as response:
                            require(response.status == 200, "API 未返回 HTTP 200")
                            compare_payload(json.load(response), oracles[name])
                        unchanged()
                    record(f"http/{name}", check_http)
                for label, query in (
                    ("missing-table", {"table": "missing_profile", "column": "value"}),
                    ("missing-column", {"table": "profile_values", "column": "missing_value"}),
                    *[(f"top-{value}", {"table": "profile_values", "column": "value", "top": value})
                      for value in ("0", "-1", "invalid")],
                ):
                    def check_http_error(query=query):
                        try:
                            with urlopen(f"{base_url}/api/profile?{urlencode(query)}", timeout=10):
                                raise AssertionError("非法 API 参数未拒绝")
                        except HTTPError as error:
                            require(error.code == 400, f"非法 API 参数状态码错误：{error.code}")
                            require(bool(json.load(error).get("error")), "API 缺少错误说明")
                        unchanged()
                    record(f"http/{label}", check_http_error)

                def check_browser() -> None:
                    from playwright.sync_api import sync_playwright

                    diagnostics = {"console_errors": [], "page_errors": [], "http_5xx": []}
                    evidence["browser"] = {"engine": "chromium", "real_browser": False, "diagnostics": diagnostics, "cases": {}}
                    with sync_playwright() as playwright:
                        executable = chromium_executable(playwright)
                        options = {"headless": True}
                        if executable is not None:
                            options["executable_path"] = str(executable)
                        browser = playwright.chromium.launch(**options)
                        evidence["browser"]["real_browser"] = True
                        evidence["browser"]["version"] = browser.version
                        try:
                            page = browser.new_page(viewport={"width": 1680, "height": 1200}, device_scale_factor=1)
                            page.on("console", lambda message: diagnostics["console_errors"].append(sanitize(message.text)) if message.type == "error" else None)
                            page.on("pageerror", lambda error: diagnostics["page_errors"].append(sanitize(str(error))))
                            page.on("response", lambda response: diagnostics["http_5xx"].append({"path": urlsplit(response.url).path, "status": response.status}) if response.status >= 500 else None)
                            page.goto(base_url, wait_until="networkidle")
                            page.wait_for_function("document.querySelector('#profile-column') && !document.querySelector('#profile-column').disabled")
                            require(page.locator("#profile-top").input_value() == "10", "网页默认 top 不是 10")
                            active_table = None
                            for name, table, column, top, default in CASES:
                                if table != active_table:
                                    with page.expect_response(lambda response, table=table: urlsplit(response.url).path == f"/api/table/{table}"):
                                        page.locator(f'.table-item[data-table="{table}"]').click()
                                    page.wait_for_function("!document.querySelector('#profile-column').disabled")
                                    require(page.locator("#profile-panel").is_hidden(), "切换表后字段分析未重置")
                                    page.locator("#open-profile").click()
                                    page.locator("#profile-panel").wait_for(state="visible")
                                    active_table = table
                                page.locator("#profile-column").select_option(column)
                                page.locator("#profile-top").fill(str(top))
                                require(page.locator("#profile-results .profile-table").count() == 0, "修改字段或 top 后仍展示旧结果")
                                with page.expect_response(lambda response: urlsplit(response.url).path == "/api/profile") as response_info:
                                    page.locator("#analyze-profile").click()
                                response = response_info.value
                                require(response.status == 200, f"网页字段分析 HTTP 状态错误：{response.status}")
                                parameters = parse_qs(urlsplit(response.url).query)
                                require(parameters == {"table": [table], "column": [column], "top": [str(top)]}, "网页未提交当前表、字段和 top")
                                compare_payload(response.json(), oracles[name])
                                try:
                                    evidence["browser"]["cases"][name] = check_dom(page, oracles[name])
                                finally:
                                    if name in ("mixed-default", "ranked-default", "empty-table"):
                                        page.locator("#profile-panel").screenshot(path=str(artifacts / f"{name}.png"), animations="disabled")
                                unchanged()
                            page.wait_for_load_state("networkidle")
                        finally:
                            browser.close()
                    require(not any(diagnostics.values()), f"浏览器诊断非零：{diagnostics!r}")
                record("browser/real-chromium", check_browser)
        except Exception as error:
            record("server/lifecycle", lambda: (_ for unused in ()).throw(error))
        finally:
            stop_server(process)
            record("database/schema-content-and-sha256-unchanged", unchanged)
            evidence["read_only"] = database_snapshot(database) == original

    evidence["status"] = "failed" if failures else "passed"
    evidence["failures"] = failures
    cli_evidence = "\n".join("\n".join(line.rstrip() for line in block.splitlines()) for block in cli_output)
    (artifacts / "cli-output.txt").write_text(cli_evidence, encoding="utf-8")
    (artifacts / "summary.json").write_text(
        sanitize(json.dumps(evidence, ensure_ascii=False, indent=2)) + "\n", encoding="utf-8"
    )
    artifact_label = artifacts.relative_to(ROOT) if artifacts.is_relative_to(ROOT) else "<artifacts>"
    print(f"脱敏验收产物：{artifact_label}")
    if failures:
        print(f"字段分析冒烟失败：{len(failures)} 项。", file=sys.stderr)
        return 1
    print("字段分析 CLI / API / 真实 Chromium 校验通过；源数据库未改变；浏览器错误为 0。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
