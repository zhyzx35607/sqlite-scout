# 保存参数查询、重启恢复与 CSV 验收记录

验收日期：2026-12-13

## 真实浏览器结果

按 `.github/workflows/ci.yml` 的浏览器安装步骤安装 Playwright 与 Chromium，并执行该工作流中的同一条目标命令。脚本以临时 SQLite 数据库和独立应用数据目录运行真实 `sqlite-scout open` 服务；打开主编辑器保存具名查询后关闭服务，再以相同数据库和应用数据目录重启服务。验收使用 Chromium 159.0.8154.6。

实际命令与成功输出：

```text
+ python scripts/smoke_saved_parameter_query.py
通过：参数查询经服务重启后可恢复；历史参数可重放并正确导出 CSV。
```

脚本断言保存 API 成功，重启后同一查询重新出现在列表中，SQL、查询名称和 `customer_id`、`start_date`、`end_date` 的中文说明均恢复。随后填写 `customer_id=102`、`start_date=2025-03-01`、`end_date=2025-03-31`，验证绑定查询结果为订单 `5004`（周宁，`2025-03-12`，`349`）和订单 `5005`（周宁，`2025-03-26`，`89`）。再从查询历史重放，核对参数及两行结果仍一致；下载 CSV 后以 UTF-8 逐格校验内容：

```csv
order_id,customer_name,order_date,total_amount
5004,周宁,2025-03-12,349.0
5005,周宁,2025-03-26,89.0
```

冒烟脚本在结束时删除临时数据库、应用数据、CSV 和服务日志，不修改仓库样例数据库。

## 测试与工作流门禁

2026-12-13 按 `.github/workflows/ci.yml` 顺序在本地重跑完整 CI 命令集，结果为 `CI rerun passed`。`python -m unittest discover -s tests -v` 的 67 项测试全部通过；目标浏览器步骤和其后的 CSV、查询笔记及其他浏览器冒烟均通过，工作流最后的临时文件清理步骤也执行成功。关键回归覆盖包括：

- `tests/test_parameter_query_api.py::ParameterQueryApiTests::test_named_parameters_bind_for_pages_and_both_exports`：命名参数绑定、分页和两种导出。
- `tests/test_query_history.py::QueryHistoryTests::test_migrates_existing_history_and_persists_parameters` 与 `test_web_history_api_returns_parameters_for_replay`：历史参数持久化及重放数据。
- `tests/test_query_notebook.py::QueryNotebookTests::test_web_reopen_binds_parameters_pages_exports_and_keeps_database_read_only`：重开、参数、分页、导出及源库只读。
- `scripts/smoke_saved_parameter_query.py`：主编辑器真实浏览器跨服务重启保存/重开、参数绑定、历史重放与 CSV 逐格检查。

相对父提交，`.github/workflows/ci.yml` 只在查询计划浏览器步骤后、四格式导出步骤前新增“验证主编辑器保存参数查询、重开与导出”步骤，运行 `python scripts/smoke_saved_parameter_query.py` 并复用 `PLAYWRIGHT_BROWSERS_PATH: .tmp/ms-playwright`。原有单元测试、其它浏览器冒烟、导出检查和始终运行的临时目录清理步骤均保留，未移除或放宽既有门禁。

## 脱敏与密钥检查

- `python scripts/check_desensitization.py`：扫描 169 个文件（154 个文本文件、15 个 SQLite 文件、19 张表、15081 行），密钥、令牌、本机路径和手机号命中数均为 0。
- `gitleaks detect --source . --redact --no-banner`：扫描 22 个提交，未发现泄露项。
