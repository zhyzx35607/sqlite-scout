#!/usr/bin/env python3
"""在临时安装的正式 CLI 中检查 SQLite 外键失联记录及只读性。"""

from __future__ import annotations

import os
from pathlib import Path
import shutil
import sqlite3
import subprocess
import sys
import tempfile


ROOT = Path(__file__).resolve().parents[1]


def require(condition: bool, message: str) -> None:
    if not condition:
        raise AssertionError(message)


def _is_within(path: Path, directory: Path) -> bool:
    try:
        path.resolve().relative_to(directory.resolve())
    except ValueError:
        return False
    return True


def _temporary_parent() -> Path:
    parent = Path(tempfile.gettempdir()).resolve()
    require(not _is_within(parent, ROOT), "TMPDIR 必须位于仓库目录之外。")
    return parent


def run(
    command: list[str], *, cwd: Path, env: dict[str, str], label: str
) -> subprocess.CompletedProcess[str]:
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


def _build_options() -> list[str]:
    try:
        import setuptools
    except ImportError:
        return []

    try:
        major_version = int(setuptools.__version__.split(".", 1)[0])
    except (AttributeError, ValueError):
        return []
    return ["--no-build-isolation"] if major_version >= 68 else []


def create_database(path: Path) -> None:
    with sqlite3.connect(path) as connection:
        connection.execute("PRAGMA foreign_keys = OFF")
        connection.execute("CREATE TABLE single_parent (id INTEGER PRIMARY KEY)")
        connection.execute("INSERT INTO single_parent VALUES (1)")
        connection.execute(
            "CREATE TABLE single_child ("
            "id INTEGER PRIMARY KEY, parent_id INTEGER, note TEXT, "
            "FOREIGN KEY (parent_id) REFERENCES single_parent (id))"
        )
        connection.executemany(
            "INSERT INTO single_child VALUES (?, ?, ?)",
            [(1, 1, "single-valid"), (2, 999, "single-orphan")],
        )

        connection.execute(
            "CREATE TABLE composite_parent ("
            "owner TEXT, area TEXT, PRIMARY KEY (owner, area))"
        )
        connection.execute("INSERT INTO composite_parent VALUES ('known-owner', 'west')")
        connection.execute(
            "CREATE TABLE composite_child ("
            "id INTEGER PRIMARY KEY, owner_ref TEXT, area_ref TEXT, note TEXT, "
            "FOREIGN KEY (owner_ref, area_ref) "
            "REFERENCES composite_parent (owner, area))"
        )
        connection.executemany(
            "INSERT INTO composite_child VALUES (?, ?, ?, ?)",
            [
                (1, "known-owner", "west", "composite-valid"),
                (2, None, "west", "composite-partial-null"),
                (3, "missing-owner", "north", "composite-orphan"),
            ],
        )

        connection.execute("CREATE TABLE unlocatable_parent (id INTEGER PRIMARY KEY)")
        connection.execute(
            "CREATE TABLE unlocatable_child ("
            "rowid TEXT, _rowid_ TEXT, oid TEXT, parent_ref INTEGER, note TEXT, "
            "FOREIGN KEY (parent_ref) REFERENCES unlocatable_parent (id))"
        )
        connection.execute(
            "INSERT INTO unlocatable_child VALUES "
            "('shadow-rowid', 'shadow-_rowid_', 'shadow-oid', 999, 'unlocatable-orphan')"
        )

        connection.execute(
            "CREATE TABLE clean_child ("
            "id INTEGER PRIMARY KEY, parent_id INTEGER, "
            "FOREIGN KEY (parent_id) REFERENCES single_parent (id))"
        )
        connection.execute("INSERT INTO clean_child VALUES (1, 1)")
        connection.execute("CREATE TABLE plain_records (id INTEGER PRIMARY KEY, note TEXT)")
        connection.execute("INSERT INTO plain_records VALUES (1, 'no-foreign-key')")


def database_snapshot(path: Path) -> tuple[tuple[tuple[str, ...], ...], tuple[tuple[str, tuple[tuple[object, ...], ...]], ...]]:
    with sqlite3.connect(f"{path.as_uri()}?mode=ro", uri=True) as connection:
        schema = tuple(
            tuple(row)
            for row in connection.execute(
                "SELECT type, name, tbl_name, sql FROM sqlite_schema "
                "WHERE name NOT LIKE 'sqlite_%' ORDER BY type, name"
            )
        )
        table_names = [
            row[0]
            for row in connection.execute(
                "SELECT name FROM sqlite_schema "
                "WHERE type = 'table' AND name NOT LIKE 'sqlite_%' ORDER BY name"
            )
        ]
        data = []
        for table_name in table_names:
            escaped_name = table_name.replace('"', '""')
            rows = [tuple(row) for row in connection.execute(f'SELECT * FROM "{escaped_name}"')]
            data.append((table_name, tuple(sorted(rows, key=repr))))
    return schema, tuple(data)


def run_check(
    executable: Path,
    database: Path,
    caller: Path,
    env: dict[str, str],
    table: str | None = None,
) -> str:
    command = [str(executable), "foreign-key-check", database.name]
    if table is not None:
        command.extend(["--table", table])
    before = database_snapshot(database)
    completed = run(
        command,
        cwd=caller,
        env=env,
        label=f"检查外键{f'（表 {table}）' if table else '（全库）'}",
    )
    after = database_snapshot(database)
    require(before == after, f"foreign-key-check 改变了数据库结构或数据：{table or '全库'}")
    return completed.stdout


def main() -> int:
    with tempfile.TemporaryDirectory(
        prefix="sqlite-scout-foreign-key-orphans-", dir=_temporary_parent()
    ) as temporary:
        scratch = Path(temporary).resolve()
        caller = scratch / "CLI 工作目录"
        source = scratch / "source"
        venv = scratch / "venv"
        wheelhouse = scratch / "wheelhouse"
        app_data = scratch / "app-data"
        home = scratch / "home"
        database = caller / "外键检查.sqlite"
        caller.mkdir()
        source.mkdir()
        wheelhouse.mkdir()
        app_data.mkdir()
        home.mkdir()
        for filename in ("pyproject.toml", "README.md", "LICENSE"):
            shutil.copy2(ROOT / filename, source / filename)
        shutil.copytree(
            ROOT / "src",
            source / "src",
            ignore=shutil.ignore_patterns("__pycache__", "*.py[cod]", "*.egg-info"),
        )
        create_database(database)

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
            [sys.executable, "-m", "venv", "--system-site-packages", str(venv)],
            cwd=caller,
            env=environment,
            label="创建临时虚拟环境",
        )
        venv_python = venv / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
        run(
            [
                sys.executable,
                "-m",
                "pip",
                "wheel",
                *_build_options(),
                "--no-deps",
                "--wheel-dir",
                str(wheelhouse),
                str(source),
            ],
            cwd=caller,
            env=environment,
            label="从仓库外源码快照构建发行 wheel",
        )
        distributions = sorted(wheelhouse.glob("sqlite_scout-*.whl"))
        require(
            len(distributions) == 1,
            f"期望恰好构建一个 sqlite-scout wheel，实际为：{distributions}",
        )
        distribution = distributions[0]
        run(
            [
                str(venv_python),
                "-m",
                "pip",
                "install",
                "--no-index",
                "--no-deps",
                "--find-links",
                str(wheelhouse),
                str(distribution),
            ],
            cwd=caller,
            env=environment,
            label="从实际构建的 wheel 离线安装发行包",
        )
        executable = venv / (
            "Scripts/sqlite-scout.exe" if os.name == "nt" else "bin/sqlite-scout"
        )
        require(executable.is_file(), f"安装后未找到正式 CLI：{executable}")
        installed_package = run(
            [str(venv_python), "-c", "import sqlite_scout; print(sqlite_scout.__file__)"],
            cwd=caller,
            env=environment,
            label="确认已安装包的导入位置",
        ).stdout.strip()
        require(
            _is_within(Path(installed_package), venv),
            f"导入位置不在临时虚拟环境中：{installed_package}",
        )

        complete_output = run_check(executable, database, caller, environment)
        require("违规数量" in complete_output, f"全库结果缺少违规数量：{complete_output}")
        require("single-orphan" in complete_output, f"全库结果缺少单字段失联行：{complete_output}")
        require("composite-orphan" in complete_output, f"全库结果缺少组合外键失联行：{complete_output}")
        require("unlocatable-orphan" in complete_output, f"全库结果遗漏无法按 rowid 定位的失联行：{complete_output}")
        require("composite-partial-null" not in complete_output, "组合外键含 NULL 的合法行被误报。")
        require("原始行" in complete_output, f"失联记录未展示原始行：{complete_output}")

        single_output = run_check(executable, database, caller, environment, "single_child")
        require("single-orphan" in single_output, f"指定表结果缺少失联行：{single_output}")
        require("composite-orphan" not in single_output, f"指定表过滤泄漏了其他表结果：{single_output}")

        composite_output = run_check(executable, database, caller, environment, "composite_child")
        require("composite-orphan" in composite_output, f"指定组合外键表缺少失联行：{composite_output}")
        require("single-orphan" not in composite_output, f"指定表过滤泄漏了其他表结果：{composite_output}")
        require("composite-partial-null" not in composite_output, "部分 NULL 的组合外键行被误报。")

        unlocatable_output = run_check(
            executable, database, caller, environment, "unlocatable_child"
        )
        require(
            "unlocatable-orphan" in unlocatable_output,
            f"无法按 rowid 定位的失联行被遗漏：{unlocatable_output}",
        )
        require(
            "无法通过 rowid 定位" in unlocatable_output,
            f"未明确说明原始行定位限制：{unlocatable_output}",
        )
        require(
            unlocatable_output.count("失联记录 ") == 1,
            f"SQLite 检出的违规数量未完整保留：{unlocatable_output}",
        )

        clean_output = run_check(executable, database, caller, environment, "clean_child")
        require(
            "已声明外键，未发现违规" in clean_output,
            f"无违规外键表的提示不正确：{clean_output}",
        )
        plain_output = run_check(executable, database, caller, environment, "plain_records")
        require("未声明外键" in plain_output, f"无外键表的提示不正确：{plain_output}")

        print(f"已安装 CLI：{executable}")
        print(f"安装包导入位置：{installed_package}")
        print(
            "通过：单字段与组合外键失联、部分 NULL 合法值、指定表过滤、"
            "rowid 定位限制说明、无违规及未声明外键结果均符合预期；"
            "所有 CLI 调用前后数据库结构与数据一致。"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
