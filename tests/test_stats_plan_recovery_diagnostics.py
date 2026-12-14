from pathlib import Path
import struct
import sys
import tempfile
import unittest
import zlib

from scripts.stats_plan_recovery_diagnostics import (
    SmokeFailure,
    run_logged,
    save_screenshot,
    write_failure_log,
)


def png_bytes() -> bytes:
    def chunk(name: bytes, payload: bytes) -> bytes:
        checksum = zlib.crc32(payload, zlib.crc32(name)) & 0xFFFFFFFF
        return struct.pack(">I", len(payload)) + name + payload + struct.pack(">I", checksum)

    image_header = struct.pack(">IIBBBBB", 1, 1, 8, 0, 0, 0, 0)
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", image_header)
        + chunk(b"IDAT", zlib.compress(b"\x00\x00"))
        + chunk(b"IEND", b"")
    )


class StatsPlanRecoveryDiagnosticsTests(unittest.TestCase):
    def test_failed_field_statistics_command_keeps_readable_process_output(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            output_dir = Path(temporary_directory)
            log_path = output_dir / "field-statistics-cli.log"
            command = [
                sys.executable,
                "-c",
                "import sys; print('profile started'); print('no such table', file=sys.stderr); sys.exit(2)",
            ]

            with self.assertRaises(SmokeFailure) as raised:
                run_logged(
                    command,
                    cwd=output_dir,
                    env={},
                    log_path=log_path,
                    stage="字段统计 CLI",
                )

            self.assertEqual(raised.exception.stage, "字段统计 CLI")
            self.assertIn("退出码：2", log_path.read_text(encoding="utf-8"))
            self.assertIn("profile started", log_path.read_text(encoding="utf-8"))
            self.assertIn("no such table", log_path.read_text(encoding="utf-8"))
            failure_path = write_failure_log(
                output_dir, raised.exception.stage, raised.exception
            )
            failure_log = failure_path.read_text(encoding="utf-8")
            self.assertIn("失败阶段：字段统计 CLI", failure_log)
            self.assertIn("no such table", failure_log)

    def test_screenshot_failure_is_logged_and_attempts_backup_evidence(self):
        class Page:
            def screenshot(self, *, path, full_page):
                if path.endswith("field-stats.png"):
                    raise OSError("read-only screenshot destination")
                Path(path).write_bytes(png_bytes())

        with tempfile.TemporaryDirectory() as temporary_directory:
            output_dir = Path(temporary_directory)
            requested_path = output_dir / "field-stats.png"
            fallback_path = output_dir / "field-stats-recovery.png"
            with self.assertRaises(SmokeFailure) as raised:
                save_screenshot(
                    Page(), requested_path, fallback_path, "保存字段统计浏览器截图"
                )

            self.assertEqual(raised.exception.stage, "保存字段统计浏览器截图")
            self.assertTrue(fallback_path.is_file())
            self.assertTrue(fallback_path.read_bytes().startswith(b"\x89PNG\r\n\x1a\n"))
            failure_path = write_failure_log(
                output_dir, raised.exception.stage, raised.exception
            )
            failure_log = failure_path.read_text(encoding="utf-8")
            self.assertIn("read-only screenshot destination", failure_log)
            self.assertIn(str(fallback_path), failure_log)

    def test_screenshot_creates_nested_parent_and_accepts_valid_png(self):
        class Page:
            def screenshot(self, *, path, full_page):
                Path(path).write_bytes(png_bytes())

        with tempfile.TemporaryDirectory() as temporary_directory:
            output_dir = Path(temporary_directory)
            requested_path = output_dir / "nested" / "field-stats.png"
            fallback_path = output_dir / "backup" / "field-stats.png"

            save_screenshot(Page(), requested_path, fallback_path, "截图")

            self.assertTrue(requested_path.is_file())
            self.assertEqual(requested_path.read_bytes(), png_bytes())
            self.assertFalse(fallback_path.exists())

    def test_noop_capture_does_not_accept_stale_primary_screenshot(self):
        class Page:
            def screenshot(self, *, path, full_page):
                if path.endswith("recovery.png"):
                    Path(path).write_bytes(png_bytes())

        with tempfile.TemporaryDirectory() as temporary_directory:
            output_dir = Path(temporary_directory)
            requested_path = output_dir / "nested" / "field-stats.png"
            fallback_path = output_dir / "backup" / "field-stats-recovery.png"
            requested_path.parent.mkdir(parents=True)
            requested_path.write_bytes(png_bytes())

            with self.assertRaises(SmokeFailure) as raised:
                save_screenshot(Page(), requested_path, fallback_path, "截图")

            self.assertIn("截图文件不存在", str(raised.exception))
            self.assertIn(str(fallback_path), str(raised.exception))
            self.assertFalse(requested_path.exists())
            self.assertEqual(fallback_path.read_bytes(), png_bytes())

    def test_invalid_primary_capture_uses_valid_fallback(self):
        class Page:
            def screenshot(self, *, path, full_page):
                if path.endswith("field-stats.png"):
                    Path(path).write_bytes(b"not a PNG")
                else:
                    Path(path).write_bytes(png_bytes())

        with tempfile.TemporaryDirectory() as temporary_directory:
            output_dir = Path(temporary_directory)
            requested_path = output_dir / "field-stats.png"
            fallback_path = output_dir / "field-stats-recovery.png"

            with self.assertRaises(SmokeFailure) as raised:
                save_screenshot(Page(), requested_path, fallback_path, "截图")

            self.assertIn("不是有效的 PNG", str(raised.exception))
            self.assertIn("备用截图已验证并保存", str(raised.exception))
            self.assertTrue(fallback_path.is_file())

    def test_screenshot_failure_reports_primary_and_fallback_errors(self):
        class Page:
            def screenshot(self, *, path, full_page):
                if path.endswith("field-stats.png"):
                    raise OSError("primary capture failed")
                Path(path).write_bytes(b"invalid fallback")

        with tempfile.TemporaryDirectory() as temporary_directory:
            output_dir = Path(temporary_directory)
            with self.assertRaises(SmokeFailure) as raised:
                save_screenshot(
                    Page(),
                    output_dir / "field-stats.png",
                    output_dir / "field-stats-recovery.png",
                    "截图",
                )

            self.assertIn("primary capture failed", str(raised.exception))
            self.assertIn("备用截图失败", str(raised.exception))
            self.assertIn("不是有效的 PNG", str(raised.exception))


if __name__ == "__main__":
    unittest.main()
