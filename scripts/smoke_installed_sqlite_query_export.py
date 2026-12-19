#!/usr/bin/env python3
"""在临时虚拟环境中安装并验证正式 CLI 的 SQLite CSV 导出。"""

from __future__ import annotations

import csv
import hashlib
import os
from pathlib import Path
import shutil
import sqlite3
import subprocess
import sys
import tempfile


ROOT = Path(__file__).resolve().parents[1]
SQL = (
    'SELECT "文本, 列", "引号""字段", "备注", "空值", "空字符串" '
    'FROM "记录" ORDER BY "编号"'
)
COLUMNS = ["文本, 列", '引号"字段', "备注", "空值", "空字符串"]
ROWS = [
    (1, "中文, 列值", '他说："你好", 世界', "第一行\n第二行", None, ""),
    (2, "含空格 的值", '再次出现 "引号"', "普通中文", "非空值", "非空字符串"),
]


def _is_within(path: Path, directory: Path) -> bool:
    try:
        path.resolve().relative_to(directory.resolve())
    except ValueError:
        return False
    return True


def _temporary_parent() -> Path:
    parent = Path(tempfile.gettempdir()).resolve()
    if _is_within(parent, ROOT):
        raise RuntimeError("TMPDIR 必须位于仓库目录之外。")
    return parent


def run(command: list[str], *, cwd: Path, env: dict[str, str], label: str) -> subprocess.CompletedProcess[str]:
    print(f"{label}……", flush=True)
    completed = subprocess.run(
        command,
        cwd=cwd,
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
    )
    if completed.returncode != 0:
        raise RuntimeError(
            f"{label}失败（退出码 {completed.returncode}）：\n"
            f"{completed.stdout}{completed.stderr}"
        )
    return completed


def create_database(path: Path) -> None:
    with sqlite3.connect(path) as connection:
        connection.execute(
            'CREATE TABLE "记录" '
            '("编号" INTEGER, "文本, 列" TEXT, "引号""字段" TEXT, '
            '"备注" TEXT, "空值" TEXT, "空字符串" TEXT)'
        )
        connection.executemany(
            'INSERT INTO "记录" VALUES (?, ?, ?, ?, ?, ?)',
            ROWS,
        )


def read_csv(path: Path) -> list[list[str]]:
    with path.open(encoding="utf-8-sig", newline="") as handle:
        return list(csv.reader(handle))


def main() -> int:
    with tempfile.TemporaryDirectory(
        prefix="sqlite-scout-installed-query-csv-", dir=_temporary_parent()
    ) as temporary:
        scratch = Path(temporary).resolve()
        if _is_within(scratch, ROOT):
            raise RuntimeError("临时测试目录必须位于仓库之外。")

        caller = scratch / "仓库外工作目录"
        source = scratch / "source"
        venv = scratch / "venv"
        app_data = scratch / "app-data"
        home = scratch / "home"
        database = caller / "测试 数据库.sqlite"
        destination = caller / "查询 结果.csv"
        caller.mkdir()
        source.mkdir()
        for filename in ("pyproject.toml", "README.md", "LICENSE"):
            shutil.copy2(ROOT / filename, source / filename)
        shutil.copytree(
            ROOT / "src",
            source / "src",
            ignore=shutil.ignore_patterns("__pycache__", "*.py[cod]", "*.egg-info"),
        )
        app_data.mkdir()
        home.mkdir()
        create_database(database)
        original_digest = hashlib.sha256(database.read_bytes()).digest()

        environment = os.environ.copy()
        environment.pop("PYTHONPATH", None)
        environment.pop("PYTHONHOME", None)
        environment["PYTHONNOUSERSITE"] = "1"
        environment["SQLITE_SCOUT_DATA_DIR"] = str(app_data)
        environment["TMPDIR"] = str(scratch)
        environment["PIP_CACHE_DIR"] = str(scratch / "pip-cache")
        environment["HOME"] = str(home)
        environment["XDG_DATA_HOME"] = str(scratch / "xdg-data")
        environment["XDG_CONFIG_HOME"] = str(scratch / "xdg-config")

        run(
            [sys.executable, "-m", "venv", str(venv)],
            cwd=caller,
            env=environment,
            label="创建临时虚拟环境",
        )
        venv_python = venv / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
        run(
            [str(venv_python), "-m", "pip", "install", str(source)],
            cwd=caller,
            env=environment,
            label="隔离构建并安装项目及依赖",
        )

        scout = venv / (
            "Scripts/sqlite-scout.exe" if os.name == "nt" else "bin/sqlite-scout"
        )
        if not scout.is_file():
            raise RuntimeError(f"安装后未找到正式 CLI：{scout}")
        installed_package = run(
            [
                str(venv_python),
                "-c",
                "import sqlite_scout; print(sqlite_scout.__file__)",
            ],
            cwd=caller,
            env=environment,
            label="确认已安装包的导入位置",
        ).stdout.strip()
        if not _is_within(Path(installed_package), venv):
            raise RuntimeError(f"导入位置不在临时虚拟环境中：{installed_package}")

        help_result = run(
            [str(scout), "query", "--help"],
            cwd=caller,
            env=environment,
            label="检查已安装 CLI 帮助",
        )
        if "NULL" not in help_result.stdout or "空字符串" not in help_result.stdout:
            raise RuntimeError("已安装 CLI 帮助未说明 CSV 对 SQL NULL 的表示约定。")

        completed = run(
            [
                str(scout),
                "query",
                database.name,
                SQL,
                "--export",
                destination.name,
                "--format",
                "csv",
            ],
            cwd=caller,
            env=environment,
            label="调用已安装的 sqlite-scout CSV 查询",
        )
        if not destination.is_file():
            raise RuntimeError("正式 CLI 未创建预期 CSV 文件。")

        expected = [
            COLUMNS,
            *[["" if value is None else str(value) for value in row[1:]] for row in ROWS],
        ]
        actual = read_csv(destination)
        if actual != expected:
            raise AssertionError(
                f"CSV 回读内容、表头、列顺序或转义不匹配：\n"
                f"预期：{expected!r}\n实际：{actual!r}"
            )
        if actual[1][-2:] != ["", ""]:
            raise AssertionError("CSV 应将 SQL NULL 和空字符串均写为空单元格。")
        if hashlib.sha256(database.read_bytes()).digest() != original_digest:
            raise AssertionError("查询导出改变了原始 SQLite 数据库文件。")

    print(f"已安装 CLI 输出：{completed.stdout.strip()}")
    print(
        f"通过：安装位置位于临时虚拟环境；从仓库外以中文及空格相对路径查询并导出，"
        f"CSV 表头和 {len(actual) - 1} 行数据往返校验通过；SQL NULL/空字符串约定已核对；源库 SHA-256 未改变。"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
