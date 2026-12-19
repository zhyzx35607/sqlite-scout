#!/usr/bin/env python3
"""实跑网页与正式 CLI，核对同一 SQL 的查询计划和只读行为。"""

from __future__ import annotations

import os
from pathlib import Path
import shlex
import subprocess
import sys
import tempfile


ROOT = Path(__file__).resolve().parents[1]
OUTPUT_DIR = Path(os.environ.get("TMPDIR") or tempfile.gettempdir())


def run(command: list[str], log: list[str]) -> None:
    completed = subprocess.run(
        command,
        cwd=ROOT,
        env=os.environ.copy(),
        capture_output=True,
        text=True,
    )
    section = [f"$ {shlex.join(command)}", completed.stdout.rstrip()]
    if completed.stderr:
        section.append("标准错误：")
        section.append(completed.stderr.rstrip())
    log.extend(section)
    if completed.stdout:
        print(completed.stdout, end="" if completed.stdout.endswith("\n") else "\n")
    if completed.stderr:
        print(completed.stderr, file=sys.stderr, end="" if completed.stderr.endswith("\n") else "\n")
    if completed.returncode:
        raise subprocess.CalledProcessError(completed.returncode, command)


def main() -> int:
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    no_index_screenshot = OUTPUT_DIR / "sqlite-scout-query-plan-without-index.png"
    index_screenshot = OUTPUT_DIR / "sqlite-scout-query-plan.png"
    log_path = OUTPUT_DIR / "sqlite-scout-web-query-plan.log"
    log: list[str] = []
    try:
        run([sys.executable, str(ROOT / "scripts/smoke_query_plan.py")], log)
        run(
            [
                sys.executable,
                str(ROOT / "scripts/smoke_query_plan_browser.py"),
                "--require-browser",
                "--without-index-screenshot",
                str(no_index_screenshot),
                "--screenshot",
                str(index_screenshot),
            ],
            log,
        )
        run([sys.executable, str(ROOT / "scripts/smoke_query_plan_response_race.py")], log)
    finally:
        log_path.write_text("\n".join(log).rstrip() + "\n", encoding="utf-8")
    print(f"实跑日志：{log_path}")
    print(f"无索引截图：{no_index_screenshot}")
    print(f"有索引截图：{index_screenshot}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
