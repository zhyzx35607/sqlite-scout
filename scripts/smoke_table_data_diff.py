#!/usr/bin/env python3
"""用隔离创建的 SQLite 文件验证表数据差异 CLI 和 CSV/Markdown 导出。"""

from __future__ import annotations

from collections import Counter
import csv
import hashlib
import json
import os
from pathlib import Path
import shutil
import sqlite3
import subprocess
import sys
import tempfile


ROOT = Path(__file__).resolve().parents[1]
TABLE = "商品"
KEY_COLUMNS = ("地区", "编号")
BEFORE_ROWS = [
    ("华东", 101, "旧商品", None, 0),
    ("华北", 101, "北部商品", "旧备注", 7),
    ("华东", 102, "空备注", "", 0),
    ("华南", 103, "待删除", "记录", 3),
    ("华南", 104, "保持不变", "相同备注", 9),
]
AFTER_ROWS = [
    ("华东", 101, "新商品", "已补录", 1),
    ("华北", 101, "北部商品", "旧备注", 7),
    ("华东", 102, "空备注", None, 0),
    ("华东", 103, "新增商品", "新记录", 0),
    ("华南", 104, "保持不变", "相同备注", 9),
]


def create_database(
    path: Path,
    rows: list[tuple[object, ...]] = (),
    *,
    primary_key: bool = True,
    note_type: str = "TEXT",
) -> None:
    with sqlite3.connect(path) as connection:
        key_constraint = ', PRIMARY KEY ("地区", "编号")' if primary_key else ""
        connection.execute(
            'CREATE TABLE "商品" ('
            '"地区" TEXT NOT NULL, '
            '"编号" INTEGER NOT NULL, '
            '"名称" TEXT, '
            f'"备注" {note_type}, '
            '"库存" INTEGER'
            f'{key_constraint})'
        )
        if rows:
            connection.executemany('INSERT INTO "商品" VALUES (?, ?, ?, ?, ?)', rows)


def create_single_key_database(path: Path, rows: list[tuple[object, ...]]) -> None:
    with sqlite3.connect(path) as connection:
        connection.execute(
            'CREATE TABLE "商品" ('
            '"编号" INTEGER, '
            '"名称" TEXT, '
            '"备注" TEXT, '
            '"库存" INTEGER)'
        )
        connection.executemany('INSERT INTO "商品" VALUES (?, ?, ?, ?)', rows)


def create_validation_database(path: Path, rows: list[tuple[object, ...]]) -> None:
    with sqlite3.connect(path) as connection:
        connection.execute('CREATE TABLE "商品" ("键" TEXT, "值" TEXT)')
        if rows:
            connection.executemany('INSERT INTO "商品" VALUES (?, ?)', rows)


def create_many_changes_database(path: Path, *, changed: bool) -> None:
    rows = [
        (number, f"新名称 {number}" if changed else f"旧名称 {number}")
        for number in range(1, 56)
    ]
    with sqlite3.connect(path) as connection:
        connection.execute(
            'CREATE TABLE "商品" ("编号" INTEGER PRIMARY KEY, "名称" TEXT)'
        )
        connection.executemany('INSERT INTO "商品" VALUES (?, ?)', rows)


def digest(path: Path) -> bytes:
    return hashlib.sha256(path.read_bytes()).digest()


def database_snapshot(path: Path) -> dict[str, object]:
    with sqlite3.connect(f"{path.as_uri()}?mode=ro", uri=True) as connection:
        schema = tuple(
            connection.execute(
                "SELECT type, name, tbl_name, sql FROM sqlite_master ORDER BY type, name"
            )
        )
        table_names = [
            row[0]
            for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table' "
                "AND name NOT LIKE 'sqlite_%' ORDER BY name"
            )
        ]
        rows = {}
        row_counts = {}
        for table_name in table_names:
            quoted_name = '"' + table_name.replace('"', '""') + '"'
            table_rows = list(connection.execute(f"SELECT * FROM {quoted_name}"))
            rows[table_name] = tuple(sorted(table_rows, key=repr))
            row_counts[table_name] = len(table_rows)
    return {"schema": schema, "rows": rows, "row_counts": row_counts}


def require(condition: bool, message: str) -> None:
    if not condition:
        raise AssertionError(message)


def cli_environment(scratch: Path) -> dict[str, str]:
    environment = os.environ.copy()
    environment["SQLITE_SCOUT_DATA_DIR"] = str(scratch / "app-data")
    environment["TMPDIR"] = str(scratch)
    return environment


def run_cli(
    executable: str,
    before: Path,
    after: Path,
    environment: dict[str, str],
    *options: str,
    key: str | None = None,
) -> subprocess.CompletedProcess[str]:
    command = [
        executable,
        "table-data-diff",
        str(before),
        str(after),
        "--table",
        TABLE,
    ]
    if key is not None:
        command.extend(("--key", key))
    return subprocess.run(
        [*command, *options],
        cwd=ROOT,
        env=environment,
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
        timeout=30,
    )


def read_csv(path: Path) -> list[dict[str, str]]:
    with path.open(encoding="utf-8-sig", newline="") as handle:
        return list(csv.DictReader(handle))


def read_csv_changes(path: Path, key_columns: tuple[str, ...]) -> list[tuple[object, ...]]:
    with path.open(encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        require(
            reader.fieldnames == ["差异类型", "比较键", "字段", "变化前", "变化后"],
            f"差异 CSV 表头不正确：{reader.fieldnames!r}",
        )
        changes = []
        for row in reader:
            key = json.loads(row["比较键"])
            require(
                tuple(key) == key_columns,
                f"差异 CSV 比较键字段不正确：预期 {key_columns!r}，实际 {tuple(key)!r}",
            )
            changes.append(
                (
                    row["差异类型"],
                    tuple(key[column] for column in key_columns),
                    row["字段"],
                    row["变化前"],
                    row["变化后"],
                )
            )
        return changes


def markdown_value(value: str) -> str:
    if value in ("（该行不存在）", "（SQL NULL）"):
        return f"**{value}**"
    if value == "":
        return "**（空字符串）**"
    return value


def read_markdown_changes(
    path: Path, key_columns: tuple[str, ...]
) -> list[tuple[object, ...]]:
    lines = path.read_text(encoding="utf-8").splitlines()
    table_lines = [line for line in lines if line.startswith("| ")]
    require(len(table_lines) >= 2, f"Markdown 差异表缺失：{path}")
    require(
        table_lines[0] == "| 差异类型 | 匹配键值 | 字段 | 变化前 | 变化后 |",
        f"Markdown 表头不正确：{table_lines[0]!r}",
    )
    changes = []
    for line in table_lines[2:]:
        cells = [cell.strip() for cell in line.strip("|").split("|")]
        require(len(cells) == 5, f"Markdown 差异行列数不正确：{line!r}")
        key_text = cells[1]
        for character in "\\`*_{}[]()#+-.!|":
            key_text = key_text.replace("\\" + character, character)
        key = json.loads(key_text)
        require(
            tuple(key) == key_columns,
            f"Markdown 比较键字段不正确：预期 {key_columns!r}，实际 {tuple(key)!r}",
        )
        changes.append(
            (
                cells[0],
                tuple(key[column] for column in key_columns),
                cells[2],
                cells[3],
                cells[4],
            )
        )
    return changes


def verify_markdown(
    output: Path,
    expected_changes: list[tuple[object, ...]],
    counts: str,
    key_columns: tuple[str, ...] = KEY_COLUMNS,
) -> None:
    require(output.is_file(), "CLI 未创建差异 Markdown")
    text = output.read_text(encoding="utf-8")
    comparison_key = ", ".join(key_columns)
    for expected in ("# SQLite 表数据差异报告", f"- 匹配键：{comparison_key}", counts):
        require(expected in text, f"Markdown 报告缺少 {expected!r}：\n{text[:2000]}")
    rendered_expected = [
        (*change[:3], markdown_value(change[3]), markdown_value(change[4]))
        for change in expected_changes
    ]
    actual = read_markdown_changes(output, key_columns)
    require(
        Counter(rendered_expected) == Counter(actual),
        f"Markdown 差异内容不匹配，预期 {rendered_expected!r}，实际 {actual!r}",
    )


def verify_differences(
    completed: subprocess.CompletedProcess[str], output: Path, markdown: Path
) -> list[tuple[object, ...]]:
    require(
        completed.returncode == 0,
        f"表数据差异 CLI 失败（退出码 {completed.returncode}）：\n"
        f"{completed.stdout}{completed.stderr}",
    )
    for expected in (
        "比较键：地区, 编号",
        "参与比较的公共字段：名称, 备注, 库存",
        "差异总数：新增 1，删除 1，修改 2，未变化 2",
        "【新增】",
        "【删除】",
        "【修改】",
        "（SQL NULL）",
        f"已导出差异 CSV：{output.resolve()}",
        f"已导出 Markdown 差异报告：{markdown.resolve()}",
    ):
        require(expected in completed.stdout, f"CLI 输出缺少预期内容 {expected!r}：\n{completed.stdout}")
    require(output.is_file(), "CLI 未创建差异 CSV")

    rows = read_csv(output)
    require(rows, "差异 CSV 只有表头")
    changes = read_csv_changes(output, KEY_COLUMNS)
    expected_changes = [
        ("新增", ("华东", 103), "名称", "（该行不存在）", "新增商品"),
        ("新增", ("华东", 103), "备注", "（该行不存在）", "新记录"),
        ("新增", ("华东", 103), "库存", "（该行不存在）", "0"),
        ("删除", ("华南", 103), "名称", "待删除", "（该行不存在）"),
        ("删除", ("华南", 103), "备注", "记录", "（该行不存在）"),
        ("删除", ("华南", 103), "库存", "3", "（该行不存在）"),
        ("修改", ("华东", 101), "名称", "旧商品", "新商品"),
        ("修改", ("华东", 101), "备注", "（SQL NULL）", "已补录"),
        ("修改", ("华东", 101), "库存", "0", "1"),
        ("修改", ("华东", 102), "备注", "", "（SQL NULL）"),
    ]
    require(
        Counter(expected_changes) == Counter(changes),
        f"差异 CSV 内容不匹配，预期 {expected_changes!r}，实际 {changes!r}",
    )
    require(
        {row["差异类型"] for row in rows} == {"新增", "删除", "修改"},
        "差异 CSV 未包含新增、删除和修改记录",
    )
    require(
        all(
            json.loads(row["比较键"])["编号"] != 101
            or json.loads(row["比较键"])["地区"] == "华东"
            for row in rows
        ),
        "复合键比较错误地将华北的编号 101 与华东记录匹配",
    )
    require(
        not any(
            json.loads(row["比较键"])
            in ({"地区": "华北", "编号": 101}, {"地区": "华南", "编号": 104})
            for row in rows
        ),
        "差异 CSV 错误地包含未变化的复合键记录",
    )
    unchanged_keys = {
        (before_row[0], before_row[1]) for before_row in BEFORE_ROWS
    } & {(after_row[0], after_row[1]) for after_row in AFTER_ROWS}
    changed_keys = {change[1] for change in changes}
    unchanged_keys -= changed_keys
    require(
        unchanged_keys == {("华北", 101), ("华南", 104)} and len(unchanged_keys) == 2,
        f"未变化的复合键记录数量不正确：{unchanged_keys!r}",
    )
    verify_markdown(
        markdown,
        expected_changes,
        "- 差异总数：新增 1，删除 1，修改 2，未变化 2",
        KEY_COLUMNS,
    )
    return changes


def verify_reverse_differences(
    completed: subprocess.CompletedProcess[str],
    output: Path,
    markdown: Path,
    forward_changes: list[tuple[object, ...]],
    key_columns: tuple[str, ...] = KEY_COLUMNS,
    counts: str = "新增 1，删除 1，修改 2，未变化 2",
) -> None:
    require(
        completed.returncode == 0,
        f"反向比较失败（退出码 {completed.returncode}）：\n"
        f"{completed.stdout}{completed.stderr}",
    )
    require(
        f"差异总数：{counts}" in completed.stdout,
        f"反向比较差异数量不正确：\n{completed.stdout}",
    )
    for expected_output in (
        f"已导出差异 CSV：{output.resolve()}",
        f"已导出 Markdown 差异报告：{markdown.resolve()}",
    ):
        require(expected_output in completed.stdout, f"反向比较输出缺少 {expected_output!r}")
    require(output.is_file(), "CLI 未创建反向比较 CSV")
    expected = [
        (
            {"新增": "删除", "删除": "新增", "修改": "修改"}[change[0]],
            change[1],
            change[2],
            change[4],
            change[3],
        )
        for change in forward_changes
    ]
    actual = read_csv_changes(output, key_columns)
    require(
        Counter(expected) == Counter(actual),
        f"反向比较 CSV 内容不匹配，预期 {expected!r}，实际 {actual!r}",
    )
    verify_markdown(
        markdown,
        expected,
        f"- 差异总数：{counts}",
        key_columns,
    )


def verify_cli_error(
    completed: subprocess.CompletedProcess[str], expected_message: str, label: str
) -> None:
    require(
        completed.returncode == 2,
        f"{label} 应以退出码 2 失败，实际为 {completed.returncode}：\n"
        f"{completed.stdout}{completed.stderr}",
    )
    require(
        expected_message in completed.stderr,
        f"{label} 未报告 {expected_message!r}：\n{completed.stderr}",
    )


def verify_unchanged_inputs(
    input_hashes: dict[Path, bytes],
    input_snapshots: dict[Path, dict[str, object]],
) -> None:
    for path, expected_hash in input_hashes.items():
        require(digest(path) == expected_hash, f"CLI 修改了输入数据库：{path.name}")
        require(
            database_snapshot(path) == input_snapshots[path],
            f"CLI 修改了输入数据库的 schema 或数据：{path.name}",
        )


def report_cli_output(label: str, completed: subprocess.CompletedProcess[str]) -> None:
    print(f"\n--- {label}（退出码 {completed.returncode}）---")
    print("命令：" + " ".join(completed.args))
    if completed.stdout:
        print(completed.stdout, end="" if completed.stdout.endswith("\n") else "\n")
    if completed.stderr:
        print("标准错误：")
        print(completed.stderr, end="" if completed.stderr.endswith("\n") else "\n")


def verify_no_changes(
    completed: subprocess.CompletedProcess[str], output: Path, markdown: Path
) -> None:
    require(
        completed.returncode == 0,
        f"相同数据比较失败（退出码 {completed.returncode}）：\n"
        f"{completed.stdout}{completed.stderr}",
    )
    require(
        "差异总数：新增 0，删除 0，修改 0，未变化 5" in completed.stdout,
        "相同数据的差异或未变化数量不正确",
    )
    require("数据一致" in completed.stdout, "相同数据没有显示无差异提示")
    require(output.is_file(), "CLI 未创建无差异 CSV")
    require(markdown.is_file(), "CLI 未创建无差异 Markdown")
    require(f"已导出差异 CSV：{output.resolve()}" in completed.stdout, "无差异 CSV 导出路径未显示")
    require(
        f"已导出 Markdown 差异报告：{markdown.resolve()}" in completed.stdout,
        "无差异 Markdown 导出路径未显示",
    )
    with output.open(encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        require(
            reader.fieldnames == ["差异类型", "比较键", "字段", "变化前", "变化后"],
            f"无差异 CSV 表头不正确：{reader.fieldnames!r}",
        )
        require(list(reader) == [], "无差异 CSV 不应包含数据行")
    report = markdown.read_text(encoding="utf-8")
    require("# SQLite 表数据差异报告" in report, "无差异 Markdown 标题缺失")
    require("- 匹配键：地区, 编号" in report, "无差异 Markdown 匹配键标签不正确")
    require(
        "- 差异总数：新增 0，删除 0，修改 0，未变化 5" in report,
        "无差异 Markdown 的差异或未变化数量不正确",
    )
    require("数据一致。" in report, "无差异 Markdown 没有显示一致提示")


def verify_truncated_preview(
    completed: subprocess.CompletedProcess[str],
    csv_output: Path,
    markdown_output: Path,
    expected_changes: list[tuple[object, ...]],
) -> None:
    require(
        completed.returncode == 0,
        f"大量差异比较失败（退出码 {completed.returncode}）：\n"
        f"{completed.stdout}{completed.stderr}",
    )
    require(
        "差异总数：新增 0，删除 0，修改 55，未变化 0" in completed.stdout,
        f"大量差异的总数不正确：\n{completed.stdout}",
    )
    require(
        completed.stdout.count("【修改】") == 50,
        f"终端预览应恰好显示 50 条修改，实际为 {completed.stdout.count('【修改】')}",
    )
    require(
        "终端预览已截断：仅显示前 50 条，共 55 条符合条件的差异；"
        "CSV 和 Markdown 导出保留全部符合条件的差异。" in completed.stdout,
        f"终端没有报告 55 条差异的截断预览：\n{completed.stdout[-1000:]}",
    )
    require(csv_output.is_file(), "CLI 未创建大量差异 CSV")
    require(markdown_output.is_file(), "CLI 未创建大量差异 Markdown")
    require(
        f"已导出差异 CSV：{csv_output.resolve()}" in completed.stdout,
        "大量差异 CSV 导出路径未显示",
    )
    require(
        f"已导出 Markdown 差异报告：{markdown_output.resolve()}" in completed.stdout,
        "大量差异 Markdown 导出路径未显示",
    )
    csv_changes = read_csv_changes(csv_output, ("编号",))
    require(
        Counter(csv_changes) == Counter(expected_changes),
        f"大量差异 CSV 不完整或内容错误：预期 {len(expected_changes)} 条，实际 {len(csv_changes)} 条",
    )
    verify_markdown(
        markdown_output,
        expected_changes,
        "- 差异总数：新增 0，删除 0，修改 55，未变化 0",
        ("编号",),
    )


def verify_single_key_differences(
    completed: subprocess.CompletedProcess[str],
    csv_output: Path,
    markdown_output: Path,
) -> list[tuple[object, ...]]:
    expected = [
        ("新增", (3,), "名称", "（该行不存在）", "新增三号"),
        ("新增", (3,), "备注", "（该行不存在）", "新记录"),
        ("新增", (3,), "库存", "（该行不存在）", "0"),
        ("修改", (1,), "名称", "旧一号", "新一号"),
        ("修改", (1,), "备注", "（SQL NULL）", "已补录"),
        ("修改", (1,), "库存", "0", "1"),
    ]
    require(completed.returncode == 0, f"单列键比较失败：\n{completed.stdout}{completed.stderr}")
    for expected_output in (
        "比较键：编号",
        "差异总数：新增 1，删除 0，修改 1，未变化 1",
        f"已导出差异 CSV：{csv_output.resolve()}",
        f"已导出 Markdown 差异报告：{markdown_output.resolve()}",
    ):
        require(expected_output in completed.stdout, f"单列键 CLI 输出缺少 {expected_output!r}")
    actual = read_csv_changes(csv_output, ("编号",))
    require(Counter(expected) == Counter(actual), f"单列键 CSV 内容不匹配：{actual!r}")
    verify_markdown(
        markdown_output,
        expected,
        "- 差异总数：新增 1，删除 0，修改 1，未变化 1",
        ("编号",),
    )
    return expected


def main() -> int:
    executable = shutil.which("sqlite-scout")
    if executable is None:
        print(
            "未找到已安装的 sqlite-scout 命令；请先运行 python -m pip install .。",
            file=sys.stderr,
        )
        return 2

    help_result = subprocess.run(
        [executable, "table-data-diff", "--help"],
        cwd=ROOT,
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
        timeout=30,
    )
    require(help_result.returncode == 0, f"CLI 帮助失败：\n{help_result.stderr}")
    require(
        "默认比较除匹配键外的全部公共字段" in help_result.stdout,
        f"CLI 帮助未说明默认比较字段：\n{help_result.stdout}",
    )

    with tempfile.TemporaryDirectory(prefix="sqlite-scout-table-data-diff-") as temporary:
        scratch = Path(temporary).resolve()
        before = scratch / "变化前.sqlite"
        after = scratch / "变化后.sqlite"
        identical = scratch / "相同数据.sqlite"
        missing_before = scratch / "缺少主键-变化前.sqlite"
        missing_after = scratch / "缺少主键-变化后.sqlite"
        incompatible = scratch / "不兼容结构.sqlite"
        single_before = scratch / "单列键-变化前.sqlite"
        single_after = scratch / "单列键-变化后.sqlite"
        valid_key = scratch / "有效键.sqlite"
        duplicate_key = scratch / "重复键.sqlite"
        null_key = scratch / "空值键.sqlite"
        blank_key = scratch / "空字符串键.sqlite"
        whitespace_key = scratch / "纯空白键.sqlite"
        many_before = scratch / "大量差异-变化前.sqlite"
        many_after = scratch / "大量差异-变化后.sqlite"
        create_database(before, BEFORE_ROWS)
        create_database(after, AFTER_ROWS)
        create_database(identical, list(reversed(BEFORE_ROWS)))
        create_database(missing_before, primary_key=False)
        create_database(missing_after, primary_key=False)
        create_database(incompatible, note_type="INTEGER")
        create_single_key_database(
            single_before, [(1, "旧一号", None, 0), (2, "保持不变", "", 9)]
        )
        create_single_key_database(
            single_after,
            [
                (1, "新一号", "已补录", 1),
                (2, "保持不变", "", 9),
                (3, "新增三号", "新记录", 0),
            ],
        )
        create_validation_database(valid_key, [("唯一", "保持不变")])
        create_validation_database(duplicate_key, [("重复", "一号"), ("重复", "二号")])
        create_validation_database(null_key, [(None, "空值")])
        create_validation_database(blank_key, [("", "空字符串")])
        create_validation_database(whitespace_key, [(" \t ", "纯空白")])
        create_many_changes_database(many_before, changed=False)
        create_many_changes_database(many_after, changed=True)

        inputs = (
            before,
            after,
            identical,
            missing_before,
            missing_after,
            incompatible,
            single_before,
            single_after,
            valid_key,
            duplicate_key,
            null_key,
            blank_key,
            whitespace_key,
            many_before,
            many_after,
        )
        input_snapshots = {path: database_snapshot(path) for path in inputs}
        input_hashes = {path: digest(path) for path in inputs}
        environment = cli_environment(scratch)
        completed_commands = []
        completed_commands.append(("正式 CLI 帮助", help_result))

        difference_csv = scratch / "差异.csv"
        difference_markdown = scratch / "差异.md"
        difference = run_cli(
            executable,
            before,
            after,
            environment,
            "--csv",
            str(difference_csv),
            "--markdown",
            str(difference_markdown),
            key=",".join(KEY_COLUMNS),
        )
        verify_unchanged_inputs(input_hashes, input_snapshots)
        forward_changes = verify_differences(difference, difference_csv, difference_markdown)
        completed_commands.append(("新增、删除、修改与复合键 CSV/Markdown", difference))

        default_csv = scratch / "默认主键差异.csv"
        default_markdown = scratch / "默认主键差异.md"
        default_key = run_cli(
            executable,
            before,
            after,
            environment,
            "--csv",
            str(default_csv),
            "--markdown",
            str(default_markdown),
        )
        verify_unchanged_inputs(input_hashes, input_snapshots)
        default_changes = verify_differences(default_key, default_csv, default_markdown)
        require(
            Counter(default_changes) == Counter(forward_changes),
            "默认声明主键与显式复合键的比较结果不一致",
        )
        completed_commands.append(("默认声明主键 CSV/Markdown", default_key))

        single_csv = scratch / "单列键差异.csv"
        single_markdown = scratch / "单列键差异.md"
        single_key = run_cli(
            executable,
            single_before,
            single_after,
            environment,
            "--csv",
            str(single_csv),
            "--markdown",
            str(single_markdown),
            key="编号",
        )
        verify_unchanged_inputs(input_hashes, input_snapshots)
        single_changes = verify_single_key_differences(single_key, single_csv, single_markdown)
        completed_commands.append(("显式非主键单列匹配键 CSV/Markdown", single_key))

        single_reverse_csv = scratch / "单列键反向差异.csv"
        single_reverse_markdown = scratch / "单列键反向差异.md"
        single_reverse = run_cli(
            executable,
            single_after,
            single_before,
            environment,
            "--csv",
            str(single_reverse_csv),
            "--markdown",
            str(single_reverse_markdown),
            key="编号",
        )
        verify_unchanged_inputs(input_hashes, input_snapshots)
        verify_reverse_differences(
            single_reverse,
            single_reverse_csv,
            single_reverse_markdown,
            single_changes,
            ("编号",),
            "新增 0，删除 1，修改 1，未变化 1",
        )
        completed_commands.append(("单列键反向比较、新增与删除数量对调", single_reverse))

        reverse_csv = scratch / "反向差异.csv"
        reverse_markdown = scratch / "反向差异.md"
        reverse = run_cli(
            executable,
            after,
            before,
            environment,
            "--csv",
            str(reverse_csv),
            "--markdown",
            str(reverse_markdown),
            key=",".join(KEY_COLUMNS),
        )
        verify_unchanged_inputs(input_hashes, input_snapshots)
        verify_reverse_differences(reverse, reverse_csv, reverse_markdown, forward_changes)
        completed_commands.append(("反向比较 CSV/Markdown", reverse))

        no_change_csv = scratch / "无差异.csv"
        no_change_markdown = scratch / "无差异.md"
        no_change = run_cli(
            executable,
            identical,
            before,
            environment,
            "--csv",
            str(no_change_csv),
            "--markdown",
            str(no_change_markdown),
        )
        verify_unchanged_inputs(input_hashes, input_snapshots)
        verify_no_changes(no_change, no_change_csv, no_change_markdown)
        completed_commands.append(("无差异 CSV/Markdown", no_change))

        many_csv = scratch / "大量差异.csv"
        many_markdown = scratch / "大量差异.md"
        many_changes = run_cli(
            executable,
            many_before,
            many_after,
            environment,
            "--csv",
            str(many_csv),
            "--markdown",
            str(many_markdown),
        )
        verify_unchanged_inputs(input_hashes, input_snapshots)
        expected_many_changes = [
            ("修改", (number,), "名称", f"旧名称 {number}", f"新名称 {number}")
            for number in range(1, 56)
        ]
        verify_truncated_preview(many_changes, many_csv, many_markdown, expected_many_changes)
        completed_commands.append(("55 条差异、50 条终端预览及完整导出", many_changes))

        missing_pk = run_cli(
            executable, missing_before, missing_after, environment
        )
        verify_unchanged_inputs(input_hashes, input_snapshots)
        verify_cli_error(missing_pk, "数据库未声明主键", "缺少主键")
        completed_commands.append(("缺少主键", missing_pk))

        for invalid_path, message, label in (
            (duplicate_key, "重复的比较键值", "重复比较键"),
            (null_key, "NULL 比较键值", "NULL 比较键"),
            (blank_key, "空或纯空白比较键值", "空字符串比较键"),
            (whitespace_key, "空或纯空白比较键值", "纯空白比较键"),
        ):
            for before_path, after_path, side in (
                (invalid_path, valid_key, "变化前"),
                (valid_key, invalid_path, "变化后"),
            ):
                invalid_key = run_cli(
                    executable, before_path, after_path, environment, key="键"
                )
                verify_unchanged_inputs(input_hashes, input_snapshots)
                label_with_side = f"{side}{label}"
                verify_cli_error(invalid_key, message, label_with_side)
                require(
                    f"{side}表" in invalid_key.stderr,
                    f"{label_with_side} 未说明错误所在侧：\n{invalid_key.stderr}",
                )
                completed_commands.append((label_with_side, invalid_key))

        schema_mismatch = run_cli(
            executable, before, incompatible, environment
        )
        verify_unchanged_inputs(input_hashes, input_snapshots)
        verify_cli_error(schema_mismatch, "类型亲和性不兼容", "不兼容结构")
        completed_commands.append(("不兼容结构", schema_mismatch))

        for label, completed in completed_commands:
            report_cli_output(label, completed)

    print(
        "通过：已安装 CLI 的新增、删除、修改、未变化行、显式非主键单列匹配键、复合键、默认声明主键、"
        "反向比较、SQL NULL/空字符串/数值零、无差异、55 条差异完整 CSV/Markdown 导出、"
        "重复/NULL/空白键、缺少主键和不兼容结构验证；"
        "每次比较后所有输入数据库 schema、数据快照和 SHA-256 均未改变。"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
