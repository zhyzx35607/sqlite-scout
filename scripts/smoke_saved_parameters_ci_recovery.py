#!/usr/bin/env python3
"""通过现有主编辑器浏览器验收验证参数查询保存、重开、执行及只读性。"""

from __future__ import annotations

import runpy
from pathlib import Path


if __name__ == "__main__":
    smoke_script = Path(__file__).with_name("smoke_saved_parameter_query.py")
    runpy.run_path(str(smoke_script), run_name="__main__")
