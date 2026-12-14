#!/usr/bin/env python3
"""用真实 SQLite 文件核验结构报告 CLI 与本地网页下载。"""

from __future__ import annotations

import hashlib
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
sys.dont_write_bytecode = True
os.environ["PYTHONDONTWRITEBYTECODE"] = "1"


def require(condition: bool, message: str) -> None:
    if not condition:
        raise AssertionError(message)


def digest(path: Path) -> bytes:
    return hashlib.sha256(path.read_bytes()).digest()


def _inside(path: Path, parent: Path) -> bool:
    try:
        path.relative_to(parent)
        return True
    except ValueError:
        return False


def external_temporary_parent() -> Path:
    candidates = [tempfile.gettempdir(), os.environ.get("TMPDIR"), "/tmp", "/var/tmp"]
    for candidate in candidates:
        if not candidate:
            continue
        path = Path(candidate).resolve()
        if path.is_dir() and os.access(path, os.W_OK) and not _inside(path, ROOT):
            return path
    raise RuntimeError("找不到仓库之外可写的临时目录")


def python_source_snapshot() -> dict[str, str]:
    snapshot: dict[str, str] = {}
    for directory in ("src", "scripts"):
        for path in sorted((ROOT / directory).rglob("*.py")):
            snapshot[path.relative_to(ROOT).as_posix()] = digest(path).hex()
    return snapshot


def require_python_sources_unchanged(before_snapshot: dict[str, str]) -> None:
    after_snapshot = python_source_snapshot()
    before_paths = set(before_snapshot)
    after_paths = set(after_snapshot)
    added = sorted(after_paths - before_paths)
    removed = sorted(before_paths - after_paths)
    changed = sorted(
        path for path in before_paths & after_paths if before_snapshot[path] != after_snapshot[path]
    )
    if added or removed or changed:
        details = []
        if added:
            details.append(f"新增：{', '.join(added[:5])}")
        if removed:
            details.append(f"删除：{', '.join(removed[:5])}")
        if changed:
            details.append(f"内容变化：{', '.join(changed[:5])}")
        raise AssertionError("运行期间 Python 源文件快照发生变化（" + "；".join(details) + "）")


def create_database(path: Path) -> None:
    with sqlite3.connect(path) as connection:
        connection.executescript(
            """
            PRAGMA foreign_keys = ON;
            CREATE TABLE customers (
                customer_id INTEGER PRIMARY KEY,
                email TEXT NOT NULL,
                display_name TEXT
            );
            CREATE UNIQUE INDEX idx_customers_email ON customers(email);
            CREATE TABLE orders (
                order_id INTEGER PRIMARY KEY,
                customer_id INTEGER NOT NULL
                    REFERENCES customers(customer_id)
                    ON UPDATE CASCADE ON DELETE RESTRICT,
                total NUMERIC NOT NULL DEFAULT 0,
                note TEXT
            );
            CREATE INDEX idx_orders_customer ON orders(customer_id);
            CREATE TABLE notes (
                note_id INTEGER PRIMARY KEY,
                title TEXT
            );
            """
        )


def create_single_table_database(path: Path) -> None:
    with sqlite3.connect(path) as connection:
        connection.execute("CREATE TABLE standalone_records (record_id INTEGER PRIMARY KEY, label TEXT)")


def free_port() -> int:
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        return int(listener.getsockname()[1])


def request(url: str) -> tuple[int, object, bytes]:
    try:
        with urlopen(Request(url), timeout=10) as response:
            return response.status, response.headers, response.read()
    except HTTPError as error:
        return error.code, error.headers, error.read()


def cli_command(*arguments: str) -> subprocess.CompletedProcess[str]:
    environment = os.environ.copy()
    environment["PYTHONDONTWRITEBYTECODE"] = "1"
    source_path = str(ROOT / "src")
    environment["PYTHONPATH"] = os.pathsep.join(
        part for part in (source_path, environment.get("PYTHONPATH", "")) if part
    )
    return subprocess.run(
        [sys.executable, "-m", "sqlite_scout", *arguments],
        cwd=ROOT,
        env=environment,
        capture_output=True,
        text=True,
        check=False,
        timeout=20,
    )


def check_cli_reports(scratch: Path, database: Path) -> None:
    markdown_path = scratch / "schema-report.md"
    markdown_export = cli_command(
        "schema-report", str(database), "--format", "markdown", "--output", str(markdown_path)
    )
    require(markdown_export.returncode == 0, f"CLI 导出 Markdown 失败：{markdown_export.stderr.strip()}")
    require(markdown_path.is_file(), "CLI 未生成 Markdown 报告文件")
    require(str(markdown_path.resolve()) in markdown_export.stdout, "CLI 未打印 Markdown 输出路径")

    markdown = markdown_path.read_text(encoding="utf-8")
    for expected in (
        "# SQLite 数据库结构说明",
        "## 表：customers",
        "## 表：orders",
        "## 表：notes",
        "email",
        "TEXT",
        "主键",
        "非空",
        "idx_customers_email",
        "idx_orders_customer",
        "orders.customer_id",
        "customers.customer_id",
        "```mermaid",
        "erDiagram",
    ):
        require(expected in markdown, f"Markdown 结构报告缺少内容：{expected}")
    require("display_name" in markdown and "| — |" in markdown, "Markdown 未保留可空字段约束信息")

    stdout_markdown = cli_command("schema-report", str(database))
    require(stdout_markdown.returncode == 0, f"CLI 标准输出 Markdown 失败：{stdout_markdown.stderr.strip()}")
    require(stdout_markdown.stdout == markdown, "CLI 默认 Markdown 标准输出与文件报告不一致")

    mermaid_path = scratch / "schema-report.mmd"
    mermaid_export = cli_command(
        "schema-report", str(database), "--format", "mermaid", "-o", str(mermaid_path)
    )
    require(mermaid_export.returncode == 0, f"CLI 导出 Mermaid 失败：{mermaid_export.stderr.strip()}")
    require(mermaid_path.is_file(), "CLI 未生成 Mermaid 文件")
    mermaid = mermaid_path.read_text(encoding="utf-8")
    require("erDiagram" in mermaid and "customers" in mermaid and "orders" in mermaid,
            "Mermaid 报告缺少关系图或关联表")
    require("customer_id" in mermaid and "notes" in mermaid,
            "Mermaid 报告缺少外键字段或无关联表")

    stdout_mermaid = cli_command("schema-report", str(database), "--format", "mermaid")
    require(stdout_mermaid.returncode == 0, f"CLI 标准输出 Mermaid 失败：{stdout_mermaid.stderr.strip()}")
    require(stdout_mermaid.stdout == mermaid, "CLI Mermaid 标准输出与文件报告不一致")

    protected_hash = digest(database)
    overwrite = cli_command("schema-report", str(database), "--output", str(database))
    require(overwrite.returncode != 0, "CLI 错误地允许报告覆盖源数据库")
    require("错误：" in overwrite.stderr, f"覆盖源数据库失败时未提供中文错误：{overwrite.stderr.strip()}")
    require(digest(database) == protected_hash, "拒绝报告覆盖后源数据库发生变化")


def check_simple_reports(scratch: Path) -> tuple[Path, Path]:
    independent = scratch / "independent.sqlite"
    create_single_table_database(independent)
    independent_markdown = cli_command("schema-report", str(independent))
    require(independent_markdown.returncode == 0, "无外键数据库无法生成 Markdown 报告")
    require("无外键关联。" in independent_markdown.stdout,
            "无外键数据库的 Markdown 报告没有说明不存在外键关系")
    independent_report = cli_command("schema-report", str(independent), "--format", "mermaid")
    require(independent_report.returncode == 0, "无外键数据库无法生成 Mermaid 报告")
    require("erDiagram" in independent_report.stdout and "standalone_records" in independent_report.stdout,
            "无外键 Mermaid 报告未展示独立实体")

    empty = scratch / "empty.sqlite"
    sqlite3.connect(empty).close()
    empty_report = cli_command("schema-report", str(empty))
    require(empty_report.returncode == 0, f"空数据库无法生成报告：{empty_report.stderr.strip()}")
    require("# SQLite 数据库结构说明" in empty_report.stdout and "```mermaid" in empty_report.stdout,
            "空数据库 Markdown 报告缺少标题或 Mermaid 图块")
    return independent, empty


def start_server(database: Path, scratch: Path) -> tuple[subprocess.Popen[bytes], object, str, Path]:
    port = free_port()
    base_url = f"http://127.0.0.1:{port}"
    environment = os.environ.copy()
    environment["TMPDIR"] = str(scratch)
    environment["PYTHONDONTWRITEBYTECODE"] = "1"
    source_path = str(ROOT / "src")
    environment["PYTHONPATH"] = os.pathsep.join(
        part for part in (source_path, environment.get("PYTHONPATH", "")) if part
    )
    log_path = scratch / f"web-{port}.log"
    log_file = log_path.open("wb")
    process = subprocess.Popen(
        [sys.executable, "-m", "sqlite_scout", "open", str(database), "--host", "127.0.0.1",
         "--port", str(port), "--no-browser"],
        cwd=ROOT,
        env=environment,
        stdout=log_file,
        stderr=subprocess.STDOUT,
    )
    deadline = time.monotonic() + 20
    while time.monotonic() < deadline:
        if process.poll() is not None:
            log_file.close()
            log_text = log_path.read_text(encoding="utf-8", errors="replace")
            raise RuntimeError(f"网页服务提前退出：\n{log_text}")
        try:
            status, _, _ = request(base_url + "/schema-catalog/")
            if status == 200:
                return process, log_file, base_url, log_path
        except (URLError, TimeoutError, OSError):
            time.sleep(0.15)
    process.terminate()
    process.wait(timeout=5)
    log_file.close()
    raise RuntimeError(f"等待结构报告网页超时：\n{log_path.read_text(encoding='utf-8', errors='replace')}")


def stop_server(process: subprocess.Popen[bytes], log_file: object) -> None:
    if process.poll() is None:
        process.terminate()
        try:
            process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=5)
    log_file.close()


def check_web_reports(database: Path, scratch: Path) -> None:
    source_hash = digest(database)
    process, log_file, base_url, _ = start_server(database, scratch)
    try:
        status, _, root_page = request(base_url + "/")
        require(status == 200 and "SQLite Scout" in root_page.decode("utf-8"), "数据库首页不可访问")

        status, _, catalog_page = request(base_url + "/schema-catalog/")
        page_text = catalog_page.decode("utf-8")
        require(status == 200 and "完整 Markdown 结构报告源码" in page_text,
                "结构报告网页未显示完整 Markdown 源码预览")
        for expected in ("customers", "orders", "notes", "idx_customers_email", "erDiagram", "无外键"):
            require(expected in page_text, f"结构报告网页缺少内容：{expected}")

        status, markdown_headers, markdown_bytes = request(base_url + "/schema-catalog/markdown")
        markdown = markdown_bytes.decode("utf-8")
        require(status == 200 and "```mermaid" in markdown and "orders.customer_id" in markdown,
                "网页 Markdown 下载缺少 Mermaid 图或外键关系")
        markdown_disposition = markdown_headers.get("Content-Disposition", "")
        require('filename="sqlite-scout-schema.md"' in markdown_disposition
                and "filename*=UTF-8''" in markdown_disposition,
                "网页 Markdown 下载缺少兼容的文件名")

        status, mermaid_headers, mermaid_bytes = request(base_url + "/schema-catalog/mermaid")
        mermaid = mermaid_bytes.decode("utf-8")
        require(status == 200 and "erDiagram" in mermaid and "customers" in mermaid and "orders" in mermaid,
                "网页 Mermaid 下载未显示结构图")
        mermaid_disposition = mermaid_headers.get("Content-Disposition", "")
        require('filename="sqlite-scout-schema.mmd"' in mermaid_disposition
                and "filename*=UTF-8''" in mermaid_disposition,
                "网页 Mermaid 下载缺少兼容的文件名")
        require(digest(database) == source_hash, "CLI 或网页结构报告修改了源数据库")
    finally:
        stop_server(process, log_file)


def check_web_simple_report(database: Path, scratch: Path, *, empty: bool) -> None:
    source_hash = digest(database)
    process, log_file, base_url, _ = start_server(database, scratch)
    try:
        status, _, page_bytes = request(base_url + "/schema-catalog/")
        page = page_bytes.decode("utf-8")
        require(status == 200, "空库或无外键数据库的结构报告页面不可访问")
        require("完整 Markdown 结构报告源码" in page and "Mermaid 源码预览" in page,
                "简单数据库网页未展示完整报告预览")

        status, _, markdown_bytes = request(base_url + "/schema-catalog/markdown")
        markdown = markdown_bytes.decode("utf-8")
        require(status == 200 and "# SQLite 数据库结构说明" in markdown and "```mermaid" in markdown,
                "空库或无外键数据库的 Markdown 下载缺少报告内容")
        require("无外键关联。" in markdown, "无外键数据库的 Markdown 下载未说明没有外键关联")

        status, _, mermaid_bytes = request(base_url + "/schema-catalog/mermaid")
        mermaid = mermaid_bytes.decode("utf-8")
        require(status == 200 and mermaid.startswith("erDiagram"),
                "空库或无外键数据库的 Mermaid 下载缺少 ER 图")
        if empty:
            require("数据库中没有用户表" in page, "空库网页未显示空库提示")
            require("%% no tables" in mermaid, "空库 Mermaid 下载未标记无用户表")
        else:
            require("数据库未声明外键" in page, "无外键网页未显示独立实体提示")
            require("standalone_records" in page and "standalone_records" in mermaid,
                    "无外键数据库网页或 Mermaid 下载缺少独立实体")
        require(digest(database) == source_hash, "简单数据库网页结构报告修改了源数据库")
    finally:
        stop_server(process, log_file)


def check_damaged_database(scratch: Path) -> None:
    damaged = scratch / "damaged.sqlite"
    create_single_table_database(damaged)
    process, log_file, base_url, _ = start_server(damaged, scratch)
    try:
        damaged.write_bytes(b"this is not a SQLite database")
        page_status, _, page_bytes = request(base_url + "/schema-catalog/")
        page_message = page_bytes.decode("utf-8", errors="replace")
        require(page_status == 200, f"损坏数据库结构页面应返回 HTTP 200，实际为 {page_status}")
        require("无法以只读方式打开数据库" in page_message,
                f"损坏数据库页面未显示中文错误：{page_message[:200]}")

        for endpoint in ("/schema-catalog/markdown", "/schema-catalog/mermaid"):
            status, _, content = request(base_url + endpoint)
            message = content.decode("utf-8", errors="replace")
            require(status == 400, f"损坏数据库下载 {endpoint} 应返回 HTTP 400，实际为 {status}")
            require("无法以只读方式打开数据库" in message,
                    f"损坏数据库请求 {endpoint} 未返回中文错误：{message[:200]}")

        opened = cli_command(
            "open", str(damaged), "--host", "127.0.0.1", "--port", str(free_port()), "--no-browser"
        )
        require(opened.returncode != 0 and "错误：无法读取 SQLite 数据库" in opened.stderr,
                f"open CLI 未对损坏数据库显示中文启动错误：{opened.stderr.strip()}")
    finally:
        stop_server(process, log_file)


def main() -> int:
    before_snapshot = python_source_snapshot()
    primary_error: BaseException | None = None
    try:
        temporary_parent = external_temporary_parent()
        with tempfile.TemporaryDirectory(prefix="sqlite-scout-schema-report-", dir=temporary_parent) as temporary:
            scratch = Path(temporary)
            os.environ["TMPDIR"] = str(scratch)
            database = scratch / "schema.sqlite"
            create_database(database)
            check_cli_reports(scratch, database)
            independent, empty = check_simple_reports(scratch)
            check_web_reports(database, scratch)
            check_web_simple_report(independent, scratch, empty=False)
            check_web_simple_report(empty, scratch, empty=True)
            check_damaged_database(scratch)
    except BaseException as exc:
        primary_error = exc
        raise
    finally:
        try:
            require_python_sources_unchanged(before_snapshot)
        except BaseException as snapshot_error:
            if primary_error is None:
                raise
            print(f"警告：{snapshot_error}", file=sys.stderr)
    print("通过：CLI 与网页报告、覆盖保护、空库、无外键、损坏库错误及源库只读完整性均已核验；src/ 与 scripts/ Python 源文件哈希未变化。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
