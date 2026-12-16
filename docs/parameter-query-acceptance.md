# 参数查询绑定安全与只读验收记录

验收日期：2026-12-16

验收范围：保存常用参数查询、服务重启后重开、参数绑定重跑及只读性。以下截图、CSV、JSON 均由本次真实 Chromium smoke 运行生成。

## 运行方式

需要 Python 3.10 或更高版本、项目依赖、Playwright，以及与 Playwright 兼容的 Chromium。运行环境应预先提供浏览器，并通过 `PLAYWRIGHT_BROWSERS_PATH` 指向浏览器目录；脚本不会下载浏览器。

```bash
python -m pip install . playwright
PLAYWRIGHT_BROWSERS_PATH="${PLAYWRIGHT_BROWSERS_PATH:-$HOME/.cache/ms-playwright}" \
  python scripts/smoke_saved_parameter_query.py \
  --artifacts-dir docs/evidence/parameter-query-round2
```

该脚本在系统临时目录创建 SQLite 测试库和服务数据目录，通过 Chromium 操作主查询编辑器。它保存具名参数查询、重启服务后重新打开查询，检查 SQL 和中文参数说明恢复；以日期范围和包含中文、单引号、SQL 注入式文本的关键词重跑，确认输入按 SQLite 绑定参数处理且其他客户未混入结果。脚本还检查缺参提示、历史查询重放、CSV 逐格结果、日志和输入库只读性。测试数据库、应用数据目录和日志退出时清理；指定的证据目录保留。

## 验收结果

- 日期范围为 `2025-03-01` 至 `2025-03-31`（含首尾）；关键词为合成测试值 `周宁' OR 1=1 --`，参数名为 `customer_keyword`，绑定查询只返回订单 `5004`、`5005`。
- 服务重启后重新打开保存查询成功；未填写 `customer_keyword` 时界面阻止执行，API 返回 HTTP 400，并显示“请填写查询参数：customer_keyword”。
- 输入库 `orders.sqlite` 前后 SHA-256 均为 `fc3a4df97fde932259b66f63cc760282162e22d2f59fd8699850f33a26e5c79e`；前后只读 `PRAGMA integrity_check` 均为 `ok`。
- 浏览器控制台错误、页面错误及 HTTP 5xx 均为零；普通服务日志不含上述测试关键词值。
- 成功运行产物： [缺参提示截图](evidence/parameter-query-round2/missing-parameter-error.png)、[重启后重跑结果截图](evidence/parameter-query-round2/saved-query-results.png)、[逐格校验的 CSV](evidence/parameter-query-round2/orders.csv)、[机器可读验收结果](evidence/parameter-query-round2/evidence.json)。

运行结果：`通过：服务重启后可打开保存查询；中文引号参数安全绑定，缺参提示、历史重放和 CSV 均正确。`

## 差异与验证

完整源文件差异见 [source-diff.patch](evidence/parameter-query-round2/source-diff.patch)，基线为 `7431393`（`main`）。该补丁覆盖 README、工作流、验收文档、示例、冒烟脚本、网页脚本和测试；截图及运行数据作为独立验收产物链接在上节。

- CI 的 `push` 触发仅包含 `main`，PR 触发目标为 `main`，避免功能分支 push 与 PR 重复运行；浏览器 job 增加保存参数查询 smoke。其余既有矩阵命令、检查和断言均保留。
- `tests/test_parameter_query_api.py` 新增缺少具名参数时 HTTP 400 和具体参数名提示的断言；`tests/test_query_notebook_cli.py` 新增模块入口创建、列出、绑定执行保存查询及帮助文本断言。两个文件的既有测试和断言均未删除或改写。
- 已按当前 `.github/workflows/ci.yml` 本地执行所有 checks 矩阵命令和 browser job 命令，全部通过；脱敏扫描及 `git diff --check` 通过。详细命令如下：

```text
python -m unittest discover -s tests -v
python -m pytest
python -m compileall -q src scripts
python scripts/smoke_schema_reference_export.py
python scripts/smoke_schema_report.py
python scripts/check_desensitization.py
git diff --check
python scripts/smoke_query_export.py
python scripts/smoke_saved_queries.py
python scripts/smoke_query_notebook.py
python scripts/smoke_query_plan.py
python scripts/smoke_query_charts.py
python scripts/smoke_table_browser.py
python examples/data_profile/smoke.py
python scripts/smoke_duplicate_values.py
python scripts/smoke_schema_compare.py
python scripts/smoke_table_compare.py
python scripts/smoke_database_compare.py
python scripts/smoke_sqlite_scout.py
python scripts/smoke_saved_parameter_query.py
python scripts/smoke_schema_diagram_browser.py --require-browser
```

前置“双单放行”状态：无法从当前仓库的提交记录或验收文档核验，本记录不将其表述为已放行；请由流程责任方补充确认。
