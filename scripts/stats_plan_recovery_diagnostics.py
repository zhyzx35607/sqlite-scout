from __future__ import annotations

from pathlib import Path
import shlex
import subprocess
import traceback


class SmokeFailure(RuntimeError):
    def __init__(self, stage: str, message: str):
        super().__init__(message)
        self.stage = stage


def run_logged(
    command: list[str],
    *,
    cwd: Path,
    env: dict[str, str],
    log_path: Path,
    stage: str,
) -> None:
    try:
        completed = subprocess.run(
            command,
            cwd=cwd,
            env=env,
            check=False,
            capture_output=True,
            text=True,
        )
    except Exception as error:
        log_path.write_text(
            f"命令：{shlex.join(command)}\n启动失败：{type(error).__name__}: {error}\n",
            encoding="utf-8",
        )
        raise SmokeFailure(stage, f"命令启动失败；详见 {log_path}") from error

    log_path.write_text(
        "\n".join(
            (
                f"命令：{shlex.join(command)}",
                f"退出码：{completed.returncode}",
                "[stdout]",
                completed.stdout,
                "[stderr]",
                completed.stderr,
                "",
            )
        ),
        encoding="utf-8",
    )
    if completed.returncode:
        raise SmokeFailure(
            stage,
            f"命令退出码为 {completed.returncode}；详见 {log_path}",
        )


def save_screenshot(page, path: Path, fallback_path: Path, stage: str) -> None:
    try:
        page.screenshot(path=str(path), full_page=True)
    except Exception as error:
        try:
            page.screenshot(path=str(fallback_path), full_page=True)
        except Exception as fallback_error:
            fallback_result = (
                f"备用截图也失败：{type(fallback_error).__name__}: {fallback_error}"
            )
        else:
            fallback_result = f"备用截图已保存：{fallback_path}"
        raise SmokeFailure(
            stage,
            f"保存截图失败：{path}；原始错误：{type(error).__name__}: {error}；{fallback_result}",
        ) from error


def write_failure_log(output_dir: Path, stage: str, error: BaseException) -> Path:
    output_dir.mkdir(parents=True, exist_ok=True)
    failure_path = output_dir / "failure.log"
    sections = [
        f"失败阶段：{stage}",
        f"异常：{type(error).__name__}: {error}",
        "[traceback]",
        "".join(traceback.format_exception(type(error), error, error.__traceback__)),
    ]
    for log_path in sorted(output_dir.glob("*.log")):
        if log_path == failure_path:
            continue
        sections.extend((f"[日志：{log_path.name}]", log_path.read_text(encoding="utf-8", errors="replace")))
    failure_path.write_text("\n".join(sections), encoding="utf-8")
    return failure_path
