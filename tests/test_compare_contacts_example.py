"""验证仓库提供的联系人快照可以由 compare 命令直接比较。"""

from __future__ import annotations

import hashlib
import os
import subprocess
import sys
from pathlib import Path
import unittest


ROOT = Path(__file__).resolve().parents[1]
BEFORE = ROOT / "examples" / "before.db"
AFTER = ROOT / "examples" / "after.db"


def digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


class ContactsCompareExampleTests(unittest.TestCase):
    def test_compare_command_reports_all_three_change_types_without_writes(self) -> None:
        before_hash, after_hash = digest(BEFORE), digest(AFTER)
        environment = os.environ.copy()
        environment["PYTHONPATH"] = str(ROOT / "src") + os.pathsep + environment.get("PYTHONPATH", "")
        result = subprocess.run(
            [
                sys.executable,
                "-m",
                "sqlite_scout",
                "compare",
                str(BEFORE.relative_to(ROOT)),
                str(AFTER.relative_to(ROOT)),
                "--table",
                "contacts",
                "--key",
                "id",
            ],
            cwd=ROOT,
            env=environment,
            capture_output=True,
            text=True,
            check=True,
        )

        self.assertIn("新增 1，删除 1，修改 1", result.stdout)
        self.assertIn("【新增】唯一键 {\"id\": 4}", result.stdout)
        self.assertIn("【删除】唯一键 {\"id\": 2}", result.stdout)
        self.assertIn("【修改】唯一键 {\"id\": 1}", result.stdout)
        self.assertIn("status：正常 → 已核验", result.stdout)
        self.assertIn("note：来自旧通讯录 → 补充了核验状态", result.stdout)
        self.assertEqual((before_hash, after_hash), (digest(BEFORE), digest(AFTER)))


if __name__ == "__main__":
    unittest.main()
