# 参数查询绑定安全与只读验收记录

验收日期：2026-12-16

## 运行方式

需要 Python 3.10 或更高版本、项目依赖、Playwright，以及与 Playwright 兼容的 Chromium。运行环境应预先提供浏览器，并通过 `PLAYWRIGHT_BROWSERS_PATH` 指向浏览器目录；脚本不会下载浏览器。

```bash
python -m pip install . playwright
PLAYWRIGHT_BROWSERS_PATH="${PLAYWRIGHT_BROWSERS_PATH:-$HOME/.cache/ms-playwright}" \
  python scripts/smoke_saved_parameter_query.py \
  --artifacts-dir "$TMPDIR/saved-parameter-query-acceptance"
```

脚本在系统临时目录创建 SQLite 测试库和服务数据目录，通过 Chromium 操作主查询编辑器。它保存具名参数查询、重启服务后重新打开查询，检查 SQL 和中文参数说明恢复；以包含中文、单引号和 SQL 注入式文本的关键词执行日期范围查询，确认输入按 SQLite 绑定参数处理且其他客户未混入结果。脚本还验证缺少 `customer_keyword` 时 API 返回 HTTP 400、页面提示具体参数名，重放历史查询并逐格校验 CSV。

成功运行后，证据目录包含：

- `missing-parameter-error.png`：主编辑器缺参提示截图。
- `saved-query-results.png`：填写参数后的查询结果截图。
- `orders.csv`：导出 CSV，内容经 UTF-8 逐格比对。
- `evidence.json`：重启恢复、参数绑定、缺参提示、浏览器错误、服务日志及输入库完整性证据。

## 本次验收

真实 Chromium 浏览器未检测到控制台错误、页面错误或 HTTP 5xx；服务日志未记录测试参数值。测试输入库运行前后 SHA-256 一致，且只读 `PRAGMA integrity_check` 均返回 `ok`。测试库、应用数据目录和服务日志在系统临时目录创建并于脚本退出时清理；通过 `--artifacts-dir` 指定的截图、CSV 和 JSON 证据会保留。

运行命令：`python scripts/smoke_saved_parameter_query.py --artifacts-dir "$TMPDIR/saved-parameter-query-acceptance"`

运行结果：`通过：服务重启后可打开保存查询；中文引号参数安全绑定，缺参提示、历史重放和 CSV 均正确。`
