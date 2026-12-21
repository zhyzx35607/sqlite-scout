#!/usr/bin/env python3
"""调用既有安装与端到端验收，并在仓库外保留完整执行证据。"""

from __future__ import annotations

import json
import os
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


def main() -> int:
    temporary_parent = Path(os.environ.get("TMPDIR") or tempfile.gettempdir()).resolve()
    if temporary_parent.is_relative_to(ROOT):
        print("失败：TMPDIR 必须位于仓库目录之外。", file=sys.stderr)
        return 2
    temporary_parent.mkdir(parents=True, exist_ok=True)
    evidence = Path(tempfile.mkdtemp(prefix="sqlite-install-ci-recovery-", dir=temporary_parent))
    summary_path = evidence / "summary.json"
    report = {"cwd": str(ROOT), "checks": [], "exit_code": None}
    print(f"执行证据保留于：{evidence}", flush=True)
    print("沿用调用环境的包源配置，不自动重试或更换包源。", flush=True)
    exit_code = 0

    for name, label, filename in CHECKS:
        temporary = evidence / name
        temporary.mkdir()
        log_path = evidence / f"{name}.log"
        command_path = evidence / f"{name}.command.txt"
        command = [sys.executable, "-u", str(ROOT / "scripts" / filename)]
        environment = os.environ.copy()
        environment["TMPDIR"] = str(temporary)
        command_path.write_text(
            f"cd {shlex.quote(str(ROOT))}\n"
            f"TMPDIR={shlex.quote(str(temporary))} {shlex.join(command)}\n",
            encoding="utf-8",
        )
        record = {
            "label": label,
            "command": command,
            "cwd": str(ROOT),
            "tmpdir": str(temporary),
            "log": str(log_path),
            "returncode": None,
        }
        report["checks"].append(record)
        summary_path.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        print(f"开始：{label}；完整输出：{log_path}", flush=True)
        try:
            with log_path.open("w", encoding="utf-8") as output:
                completed = subprocess.run(
                    command,
                    cwd=ROOT,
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
