#!/usr/bin/env python3
"""调用既有安装与端到端验收，并在仓库外保留完整执行证据。"""

from __future__ import annotations

import json
import os
import platform
from pathlib import Path
import shlex
import subprocess
import sys
import tempfile


ROOT = Path(__file__).resolve().parents[1]
CHECKS = (
    ("sqlite-scout", "安装与端到端验收", "smoke_sqlite_scout.py"),
    ("installed-query-export", "安装后查询与 CSV 导出", "smoke_installed_sqlite_query_export.py"),
)


def run_logged_step(
    *,
    command: list[str],
    cwd: Path,
    environment: dict[str, str],
    evidence: Path,
    name: str,
    label: str,
) -> tuple[int, dict[str, object]]:
    log_path = evidence / f"{name}.log"
    command_path = evidence / f"{name}.command.txt"
    command_path.write_text(
        f"cd {shlex.quote(str(cwd))}\n"
        f"{shlex.join(command)}\n",
        encoding="utf-8",
    )
    record: dict[str, object] = {
        "label": label,
        "command": command,
        "cwd": str(cwd),
        "log": str(log_path),
        "returncode": None,
    }
    print(f"开始：{label}；完整输出：{log_path}", flush=True)
    try:
        with log_path.open("w", encoding="utf-8") as output:
            completed = subprocess.run(
                command,
                cwd=cwd,
                env=environment,
                stdout=output,
                stderr=subprocess.STDOUT,
                check=False,
            )
        record["returncode"] = completed.returncode
        command_exit_code = completed.returncode if completed.returncode >= 0 else 128 - completed.returncode
    except OSError as error:
        record["error"] = f"无法执行命令：{error}"
        command_exit_code = 127
        with log_path.open("a", encoding="utf-8") as output:
            output.write(record["error"] + "\n")
    record["output_tail"] = log_path.read_text(encoding="utf-8", errors="replace").splitlines()[-30:]
    print(f"{'失败' if command_exit_code else '通过'}：{label}；退出码：{command_exit_code}", flush=True)
    return command_exit_code, record


def capture_command(command: list[str], *, cwd: Path) -> dict[str, object]:
    completed = subprocess.run(
        command,
        cwd=cwd,
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
    )
    return {
        "command": command,
        "cwd": str(cwd),
        "returncode": completed.returncode,
        "stdout": completed.stdout.strip(),
        "stderr": completed.stderr.strip(),
    }


def main() -> int:
    temporary_parent = Path(os.environ.get("TMPDIR") or tempfile.gettempdir()).resolve()
    if temporary_parent.is_relative_to(ROOT):
        print("失败：TMPDIR 必须位于仓库目录之外。", file=sys.stderr)
        return 2
    temporary_parent.mkdir(parents=True, exist_ok=True)
    evidence = Path(tempfile.mkdtemp(prefix="sqlite-install-ci-recovery-", dir=temporary_parent))
    summary_path = evidence / "summary.json"
    revision = capture_command(["git", "rev-parse", "HEAD"], cwd=ROOT)
    pip_version = capture_command([sys.executable, "-m", "pip", "--version"], cwd=ROOT)
    report = {
        "cwd": str(ROOT),
        "runtime": {
            "python_executable": sys.executable,
            "python_version": sys.version,
            "platform": platform.platform(),
            "git_revision": revision["stdout"],
            "metadata_commands": [revision, pip_version],
            "configured_pip_environment_names": sorted(
                name for name in os.environ if name.startswith("PIP_")
            ),
            "pip_environment_values_recorded": False,
        },
        "checks": [],
        "exit_code": None,
    }
    print(f"执行证据保留于：{evidence}", flush=True)
    print("沿用调用环境的包源配置，不自动重试或更换包源。", flush=True)
    print(f"Python：{sys.version.splitlines()[0]}；解释器：{sys.executable}", flush=True)
    print(f"git revision：{revision['stdout'] or '无法读取'}", flush=True)
    print(
        "包源环境变量名（值不写入证据）："
        + (", ".join(report["runtime"]["configured_pip_environment_names"]) or "无"),
        flush=True,
    )
    exit_code = 0
    environment = os.environ.copy()
    environment["TMPDIR"] = str(evidence)
    environment["PIP_CACHE_DIR"] = str(evidence / "pip-cache")
    environment["PYTHONNOUSERSITE"] = "1"
    venv = evidence / "ci-venv"
    venv_python = venv / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    setup_commands = (
        ("创建 CI 虚拟环境", [sys.executable, "-m", "venv", str(venv)]),
        ("原始 CI 安装命令", [str(venv_python), "-m", "pip", "install", ".", "pytest"]),
    )
    report["setup"] = []
    for index, (label, command) in enumerate(setup_commands, start=1):
        command_exit_code, record = run_logged_step(
            command=command,
            cwd=ROOT,
            environment=environment,
            evidence=evidence,
            name=f"{index:02d}-setup",
            label=label,
        )
        report["setup"].append(record)
        report["exit_code"] = command_exit_code
        summary_path.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        if command_exit_code:
            print(f"失败：在准备阶段停止；完整命令与输出见 {summary_path}", flush=True)
            return command_exit_code

    for name, label, filename in CHECKS:
        temporary = evidence / name
        temporary.mkdir()
        check_environment = environment.copy()
        check_environment["TMPDIR"] = str(temporary)
        command = [str(venv_python), "-u", str(ROOT / "scripts" / filename)]
        summary_path.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        command_exit_code, record = run_logged_step(
            command=command,
            cwd=ROOT,
            environment=check_environment,
            evidence=evidence,
            name=name,
            label=label,
        )
        record["tmpdir"] = str(temporary)
        report["checks"].append(record)
        if command_exit_code and not exit_code:
            exit_code = command_exit_code
        report["exit_code"] = exit_code
        summary_path.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        print(f"{'失败' if command_exit_code else '通过'}：{label}；退出码：{command_exit_code}", flush=True)

    print(f"{'失败' if exit_code else '通过'}：检查结束，命令、退出码与关键输出见 {summary_path}", flush=True)
    return exit_code


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except OSError as error:
        print(f"失败：无法写入或读取执行证据：{error}", file=sys.stderr)
        raise SystemExit(2)
