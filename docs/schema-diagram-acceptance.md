# SQLite 数据库结构图验收记录

验收使用真实 SQLite 文件，覆盖外键关系、无外键独立表、字段和索引详情、缩放、表名搜索、表数据浏览、SQL 编辑器，以及 SVG/HTML 导出后重新打开。测试数据库包含带字段、主键、唯一索引、普通索引和外键的 `customers`、`orders`，以及没有声明外键的 `import_notes`。

## 结构图验收

```bash
.tmp/round2-venv/bin/python -m unittest tests.test_schema_diagram tests.test_relationship_diagram -v
# 退出码 0：7 项通过

.tmp/round2-venv/bin/python scripts/smoke_schema_diagram_browser.py \
  --require-browser \
  --artifacts-dir .tmp/round3-schema-diagram-artifacts
# 退出码 0：Chromium 真实浏览器验收通过
```

浏览器脚本确认了外键连线和 `import_notes` 独立节点，节点详情中的字段、主键、普通索引和唯一索引，四档缩放、表名搜索及详情显示；从真实表打开数据页显示 `101 / 1 / 42.5`，SQL 入口预填并执行查询；CLI、网页和离线 HTML 的再次导出均可由 Chromium 以 `file://` 打开。验收期间无 JavaScript 异常，源文件 SHA-256 未变化，`PRAGMA integrity_check=ok` 且 `foreign_key_check` 为空。产物保存在 `.tmp/round3-schema-diagram-artifacts/`。

第一次 SQL 浏览器冒烟发现“运行”按钮把点击事件对象误传为分页参数，导致查询失败；已改为显式调用 `runQuery()`，并以同一真实 SQLite 文件重跑通过。离线页面的 Blob 导出也已限定在 `file:` 页面，在线页面继续使用服务端导出端点。

## 结构比较回归

```bash
.tmp/round2-venv/bin/python -m unittest tests.test_schema_compare -v
# 退出码 0：1 项通过

.tmp/round2-venv/bin/python scripts/smoke_schema_compare.py
# 退出码 0：真实 SQLite 文件的 CLI/HTTP 比较、报告和 CSV 导出通过

PLAYWRIGHT_CHROMIUM_EXECUTABLE=/root/.cache/ms-playwright/chromium-1255/chrome-linux64/chrome \
  .tmp/round2-venv/bin/python scripts/smoke_schema_compare_browser.py
# 退出码 0：真实浏览器文件选择、变化筛选、左右字段对照和前后结构目录跳转通过
```

网页比较返回 `comparison_id`，目录快照只保存结构元数据；上传文件在请求结束后清理，快照按服务实例隔离，最多保留 16 组且保存 30 分钟。此前全量测试中缺失该契约，现已补齐。

## 全量与静态检查

```bash
.tmp/round2-venv/bin/python -m unittest discover -s tests -p 'test_*.py'
# 退出码 0：47 项通过

git diff --check
# 退出码 0

node --check src/sqlite_scout/static/app.js
node --check src/sqlite_scout/schema_compare_ui/static/schema_compare.js
# 两条命令退出码均为 0
```

## 脱敏与密钥扫描

```bash
.tmp/round2-venv/bin/python scripts/check_desensitization.py \
  --artifacts .tmp/round3-schema-diagram-artifacts \
  --artifacts src/sqlite_scout/schema_compare_ui/templates/schema_compare_catalog.html \
  --output .tmp/round3-desensitization.json
# 退出码 0：扫描 156 个文件（143 文本、13 SQLite），17 张表、15073 行、15196 个 TEXT 单元；
# 非示例邮箱、手机号、本机用户路径、私钥、Bearer 凭据均为 0

gitleaks detect --source . --redact --no-banner \
  --report-path .tmp/round3-gitleaks-history.json
# 退出码 0：21 个历史提交，未发现泄漏

gitleaks detect --source .tmp/round3-secret-snapshot --no-git --redact --no-banner \
  --report-path .tmp/round3-gitleaks-final.json
# 退出码 0：源码和导出快照未发现泄漏
```
