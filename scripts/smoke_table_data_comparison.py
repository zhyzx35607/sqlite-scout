#!/usr/bin/env python3
"""从仓库外验证已安装 CLI 的表数据比较、三种报告和只读保证。"""

from __future__ import annotations

from collections import Counter
from contextlib import closing
import csv
import hashlib
import json
import os
from pathlib import Path
import shlex
import shutil
import sqlite3
import subprocess
import tempfile


ROOT = Path(__file__).resolve().parents[1]
COLUMNS = ("编码", "地区", "编号", "名称", "备注")
CHANGED_BEFORE = ("甲", "华东", 1, "旧商品", None)
CHANGED_AFTER = ("甲", "华东", 1, '新商品，"中文"\n第二行', "")
REMOVED = ("乙", "华北", 2, "删除商品", "")
ADDED = ("丙", "华北", 3, "新增商品", None)
ADDED_SECOND = ("己", "西南", 5, "另增商品", "")
UNCHANGED = (("丁", "华南", 4, "保持不变", "备注"), ("戊", "华北", 1, "同号异区", ""))
BEFORE_ROWS = (CHANGED_BEFORE, REMOVED, *UNCHANGED)
AFTER_ROWS = (*reversed(UNCHANGED), ADDED, ADDED_SECOND, CHANGED_AFTER)
CSV_COLUMNS = ["差异类型", "比较键", "字段", "变化前", "变化后"]
SQL_NULL = "（SQL NULL）"
MISSING = "（该行不存在）"


def require(condition: bool, message: str) -> None:
    if not condition:
        raise AssertionError(message)


def create_database(path: Path, *, after: bool) -> None:
    with closing(sqlite3.connect(path)) as connection, connection:
        for table, primary_key, rows in (
            ("主键商品", True, AFTER_ROWS if after else BEFORE_ROWS),
            ("无主键商品", False, AFTER_ROWS if after else BEFORE_ROWS),
            ("一致商品", True, tuple(reversed(BEFORE_ROWS)) if after else BEFORE_ROWS),
        ):
            constraint = ', PRIMARY KEY ("编码")' if primary_key else ""
            connection.execute(
                f'CREATE TABLE "{table}" ("编码" TEXT, "地区" TEXT, '
                f'"编号" INTEGER, "名称" TEXT, "备注" TEXT{constraint})'
            )
            connection.executemany(f'INSERT INTO "{table}" VALUES (?, ?, ?, ?, ?)', rows)


def snapshot(path: Path) -> dict[str, object]:
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as connection:
        dump = tuple(connection.iterdump())
        schema = tuple(connection.execute(
            "SELECT type, name, tbl_name, rootpage, sql FROM sqlite_master ORDER BY type, name"
        ))
    return {
        "SHA-256": hashlib.sha256(path.read_bytes()).hexdigest(),
        "iterdump": dump,
        "sqlite_master": schema,
        "sidecar 列表": tuple(sorted(entry.name for entry in path.parent.glob(path.name + "-*"))),
    }


def run_cli(
    executable: str,
    sources: tuple[Path, Path],
    caller: Path,
    environment: dict[str, str],
    *options: str,
) -> subprocess.CompletedProcess[str]:
    original = {path: snapshot(path) for path in sources}
    command = [executable, "table-data-diff", *(str(path) for path in sources), *options]
    print("命令：" + shlex.join(command), flush=True)
    try:
        return subprocess.run(
            command,
            cwd=caller,
            env=environment,
            capture_output=True,
            text=True,
            encoding="utf-8",
            check=False,
            timeout=30,
        )
    finally:
        for path, expected in original.items():
            actual = snapshot(path)
            for component in expected:
                require(actual[component] == expected[component], f"CLI 修改了 {path.name} 的 {component}")


def expected_changes(key_columns: tuple[str, ...]) -> list[tuple[object, ...]]:
    def key_for(row: tuple[object, ...]) -> tuple[object, ...]:
        return tuple(row[COLUMNS.index(column)] for column in key_columns)

    expected = []
    for status, row in (("新增", ADDED), ("新增", ADDED_SECOND), ("删除", REMOVED)):
        for column, value in zip(COLUMNS, row):
            if column in key_columns:
                continue
            text = SQL_NULL if value is None else str(value)
            before, after = (MISSING, text) if status == "新增" else (text, MISSING)
            expected.append((status, key_for(row), column, before, after))
    expected.extend([
        ("修改", key_for(CHANGED_BEFORE), "名称", "旧商品", CHANGED_AFTER[3]),
        ("修改", key_for(CHANGED_BEFORE), "备注", SQL_NULL, ""),
    ])
    return expected


def verify_report(
    completed: subprocess.CompletedProcess[str],
    output: Path,
    key_columns: tuple[str, ...],
    *,
    identical: bool = False,
) -> None:
    details = completed.stdout + completed.stderr
    require(completed.returncode == 0, f"CLI 失败（退出码 {completed.returncode}）：\n{details}")
    require(f"比较键：{', '.join(key_columns)}" in completed.stdout, f"比较键不正确：\n{details}")
    after_count = len(BEFORE_ROWS) if identical else len(AFTER_ROWS)
    totals = f"记录总数：变化前 {len(BEFORE_ROWS)}，变化后 {after_count}"
    require(totals in completed.stdout, f"CLI 源记录数量不正确：\n{details}")
    counts = (0, 0, 0) if identical else (2, 1, 1)
    summary = f"差异总数：新增 {counts[0]}，删除 {counts[1]}，修改 {counts[2]}"
    require(summary in completed.stdout, f"CLI 差异数量不正确：\n{details}")
    require(output.is_file(), f"未生成 CSV：{output}")
    require(output.read_bytes().startswith(b"\xef\xbb\xbf"), "CSV 缺少 UTF-8 BOM")
    with output.open(encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        require(reader.fieldnames == CSV_COLUMNS, f"CSV 表头不正确：{reader.fieldnames!r}")
        changes = []
        for row in reader:
            key = json.loads(row["比较键"])
            require(isinstance(key, dict) and list(key) == list(key_columns), f"CSV 比较键不正确：{key!r}")
            changes.append((
                row["差异类型"], tuple(key[column] for column in key_columns),
                row["字段"], row["变化前"], row["变化后"],
            ))
    expected = [] if identical else expected_changes(key_columns)
    require(Counter(changes) == Counter(expected), f"CSV 前后值不正确：\n预期 {expected!r}\n实际 {changes!r}")
    record_counts = Counter(status for status, key in {(row[0], row[1]) for row in changes})
    require(tuple(record_counts[status] for status in ("新增", "删除", "修改")) == counts, "CSV 记录总数与终端不符")
    if identical:
        require("数据一致" in completed.stdout, "相同数据未显示“数据一致”")
    else:
        for detail in (
            f"  名称：旧商品 → {CHANGED_AFTER[3]}\n",
            "  名称：（该行不存在） → 新增商品\n",
            "  备注：（SQL NULL） → （空字符串）\n",
            "  备注：（该行不存在） → （SQL NULL）\n",
            "  备注：（空字符串） → （该行不存在）\n",
        ):
            require(detail in completed.stdout, f"终端缺少前后值 {detail!r}：\n{details}")


def verify_additional_reports(markdown: Path, html_output: Path) -> None:
    report = markdown.read_text(encoding="utf-8")
    for detail in (
        "# SQLite 表数据差异报告",
        "记录总数：变化前 4，变化后 5",
        "差异总数：新增 2，删除 1，修改 1",
        "新增商品", "删除商品", CHANGED_AFTER[3].replace("\n", "<br>"),
        "**（SQL NULL）**", "**（空字符串）**", "**（该行不存在）**",
    ):
        require(detail in report, f"Markdown 报告缺少 {detail!r}")
    document = html_output.read_text(encoding="utf-8")
    _, marker, remaining = document.partition('<script id="report-data" type="application/json">')
    require(bool(marker), "HTML 缺少内嵌报告数据")
    serialized, closing_tag, _ = remaining.partition("</script>")
    require(bool(closing_tag), "HTML 报告数据未闭合")
    payload = json.loads(serialized)
    require(payload["counts"] == {"新增": 2, "删除": 1, "修改": 1}, "HTML 差异数量不正确")
    require(payload["before_count"] == 4 and payload["after_count"] == 5, "HTML 源记录数量不正确")
    require(payload["key_columns"] == ["编码"], "HTML 比较键不正确")
    records = payload["records"]
    require(Counter(record["status"] for record in records) == Counter({"新增": 2, "删除": 1, "修改": 1}), "HTML 明细数量不正确")
    changed = next(record for record in records if record["status"] == "修改")
    require(changed["key"] == {"编码": "甲"}, "HTML 修改记录的比较键不正确")
    require(changed["changes"] == [
        {"column": "名称", "before": "旧商品", "after": CHANGED_AFTER[3]},
        {"column": "备注", "before": None, "after": ""},
    ], "HTML 中文、换行或 NULL/空串前后值不正确")


def main() -> int:
    executable = shutil.which("sqlite-scout")
    require(executable is not None, "未找到已安装的 sqlite-scout；请先安装发行包并将入口加入 PATH。")
    temporary_parent = Path(tempfile.gettempdir()).resolve()
    require(not temporary_parent.is_relative_to(ROOT), "TMPDIR 必须位于仓库外。")
    with tempfile.TemporaryDirectory(prefix="sqlite-scout-table-comparison-", dir=temporary_parent) as temporary:
        scratch = Path(temporary).resolve()
        caller = scratch / "仓库外 工作目录"
        source_directory = scratch / "输入数据库"
        caller.mkdir()
        source_directory.mkdir()
        sources = (source_directory / "变化前.sqlite", source_directory / "变化后.sqlite")
        create_database(sources[0], after=False)
        create_database(sources[1], after=True)
        environment = os.environ.copy()
        environment.pop("PYTHONPATH", None)
        environment.pop("PYTHONHOME", None)
        environment["TMPDIR"] = str(scratch)
        environment["SQLITE_SCOUT_DATA_DIR"] = str(scratch / "app-data")
        print(f"已安装入口：{executable}\n工作目录（仓库外）：{caller}", flush=True)

        for label, table, keys in (
            ("默认声明主键", "主键商品", ()),
            ("无主键表显式单键", "无主键商品", ("编码",)),
            ("无主键表显式组合键", "无主键商品", ("地区", "编号")),
            ("相同数据、不同插入顺序", "一致商品", ()),
        ):
            output = caller / f"{label}.csv"
            options = ["--table", table, "--csv", str(output)]
            if keys:
                options.extend(["--key", ",".join(keys)])
            if label == "默认声明主键":
                options.extend(["--markdown", str(output.with_suffix(".md")), "--html", str(output.with_suffix(".html"))])
            completed = run_cli(executable, sources, caller, environment, *options)
            verify_report(completed, output, keys or ("编码",), identical=table == "一致商品")
            if label == "默认声明主键":
                verify_additional_reports(output.with_suffix(".md"), output.with_suffix(".html"))
            print(f"通过：{label}；CSV 前后值、数量及输入只读校验。", flush=True)

        for label, key, messages in (
            ("无默认主键", None, ("未声明主键", "--key", "唯一")),
            ("重复键", "编号", ("重复", "键")),
            ("无效键", "不存在字段", ("不存在字段", "字段")),
            ("NULL 键", "备注", ("比较键存在 NULL 值", "备注=NULL", "请补全键值")),
        ):
            output = caller / f"{label}.csv"
            options = ["--table", "无主键商品", "--csv", str(output)]
            if key is not None:
                options.extend(["--key", key])
            completed = run_cli(
                executable, sources, caller, environment,
                *options,
            )
            details = completed.stdout + completed.stderr
            require(completed.returncode == 2, f"{label} 应返回退出码 2：\n{details}")
            require(all(message in completed.stderr for message in messages), f"{label} 缺少明确中文错误：\n{details}")
            require(not output.exists(), f"{label} 不应生成 CSV")
            print(f"通过：{label}（退出码 2）；{completed.stderr.strip()}；输入只读。", flush=True)

    print("全部通过：8 个真实 CLI 场景；CSV/Markdown/HTML 已核对；CSV/JSON 独立解析；SHA-256、iterdump、sqlite_master 和 sidecar 均未改变。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
