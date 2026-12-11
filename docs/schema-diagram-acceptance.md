# SQLite 数据库结构图验收记录

验收范围覆盖真实 SQLite 文件、命令行导出、网页入口和 Chromium 浏览器操作。测试数据库包含带字段、主键、唯一索引、普通索引和外键的 `customers`、`orders` 表，以及没有声明外键的 `import_notes` 独立表。

## 可复现命令

在项目根目录执行：

```bash
.tmp/round2-venv/bin/python -m unittest tests.test_schema_diagram tests.test_relationship_diagram -v
.tmp/round2-venv/bin/python scripts/smoke_schema_diagram_browser.py --require-browser
```

浏览器脚本会创建临时 SQLite 文件并执行以下验收项：

- `sqlite-scout schema-diagram --no-browser` 能启动结构图入口。
- `/schema-diagram/` 和兼容入口 `/relationship-diagram/` 返回页面。
- 缩放按钮会更新 SVG 的显示尺寸，表名搜索会调整节点和详情的隐藏状态。
- 点击表节点能查看字段与索引，独立表会标记“无外键”。
- “浏览表数据”能打开真实表格并显示测试行，“SQL”入口会预填查询并运行，结果表显示查询结果。
- 网页下载的 SVG、HTML 以及 CLI 导出的 SVG、HTML 都能由 XML/HTML 解析器打开，导出的文件通过 `file://` 访问。
- 源库 SHA-256、`PRAGMA integrity_check` 和 `PRAGMA foreign_key_check` 在验收前后保持通过。

## 实际结果

浏览器脚本使用本机 Chromium 完成上述操作并通过，页面没有报告 JavaScript 错误。结构图单元测试通过，覆盖字段、索引、外键、无外键独立表、CLI/Web 导出及大小写名称定位。

全量测试可用以下命令复现：

```bash
.tmp/round2-venv/bin/python -m unittest discover -s tests -p 'test_*.py'
```

本轮全量结果为 46 项中 45 项通过，`tests.test_schema_compare.SchemaCompareTests.test_web_compare_export_and_read_only` 出现既有 `KeyError: 'comparison_id'`。该失败与结构图代码无关，基线提交同样可复现。gitleaks 历史提交扫描和工作树扫描均通过。

