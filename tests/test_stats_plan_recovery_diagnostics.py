from pathlib import Path
import sys
import tempfile
import unittest

from scripts.stats_plan_recovery_diagnostics import (
    SmokeFailure,
    run_logged,
    save_screenshot,
    write_failure_log,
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
                Path(path).write_bytes(b"fallback screenshot")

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
            failure_path = write_failure_log(
                output_dir, raised.exception.stage, raised.exception
            )
            failure_log = failure_path.read_text(encoding="utf-8")
            self.assertIn("read-only screenshot destination", failure_log)
            self.assertIn(str(fallback_path), failure_log)


if __name__ == "__main__":
    unittest.main()
