from __future__ import annotations

from pathlib import Path
import shlex
import struct
import subprocess
import traceback
import zlib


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
    def capture_and_validate(destination: Path) -> None:
        destination.parent.mkdir(parents=True, exist_ok=True)
        if destination.exists() or destination.is_symlink():
            destination.unlink()
        page.screenshot(path=str(destination), full_page=True)
        _validate_png(destination)

    try:
        capture_and_validate(path)
    except Exception as error:
        try:
            capture_and_validate(fallback_path)
        except Exception as fallback_error:
            fallback_result = (
                f"备用截图失败：{fallback_path}；"
                f"{type(fallback_error).__name__}: {fallback_error}"
            )
        else:
            fallback_result = f"备用截图已验证并保存：{fallback_path}"
        raise SmokeFailure(
            stage,
            f"保存截图失败：{path}；原始错误：{type(error).__name__}: {error}；{fallback_result}",
        ) from error


def _validate_png(path: Path) -> None:
    if not path.is_file():
        raise ValueError("截图文件不存在或不是普通文件")

    data = path.read_bytes()
    if len(data) < 8 or data[:8] != b"\x89PNG\r\n\x1a\n":
        raise ValueError("截图不是有效的 PNG 文件")

    offset = 8
    saw_ihdr = False
    saw_idat = False
    idat_closed = False
    compressed_image = bytearray()
    saw_iend = False
    while offset < len(data):
        if offset + 12 > len(data):
            raise ValueError("PNG 截图包含不完整的数据块")
        chunk_length = struct.unpack_from(">I", data, offset)[0]
        chunk_end = offset + 12 + chunk_length
        if chunk_end > len(data):
            raise ValueError("PNG 截图包含不完整的数据块")

        chunk_type = data[offset + 4 : offset + 8]
        chunk_data = data[offset + 8 : offset + 8 + chunk_length]
        expected_crc = struct.unpack_from(">I", data, offset + 8 + chunk_length)[0]
        actual_crc = zlib.crc32(chunk_data, zlib.crc32(chunk_type)) & 0xFFFFFFFF
        if expected_crc != actual_crc:
            raise ValueError("PNG 截图的数据块校验失败")

        if not saw_ihdr:
            if chunk_type != b"IHDR" or chunk_length != 13:
                raise ValueError("PNG 截图缺少有效的图像头")
            width, height = struct.unpack_from(">II", chunk_data)
            if width == 0 or height == 0:
                raise ValueError("PNG 截图的图像尺寸无效")
            saw_ihdr = True
        elif chunk_type == b"IHDR":
            raise ValueError("PNG 截图包含重复的图像头")

        if chunk_type == b"IDAT":
            if idat_closed:
                raise ValueError("PNG 截图的数据块顺序无效")
            saw_idat = True
            compressed_image.extend(chunk_data)
        elif saw_idat and chunk_type != b"IEND":
            idat_closed = True

        if chunk_type == b"IEND":
            if chunk_length != 0 or chunk_end != len(data):
                raise ValueError("PNG 截图的结束数据块无效")
            saw_iend = True
            break

        offset = chunk_end

    if not saw_ihdr or not saw_idat or not compressed_image or not saw_iend:
        raise ValueError("PNG 截图缺少图像数据或结束数据块")
    try:
        image_data = zlib.decompress(compressed_image)
    except zlib.error as error:
        raise ValueError("PNG 截图的图像数据无效") from error
    if not image_data:
        raise ValueError("PNG 截图的图像数据为空")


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
