# 表数据快照比较验收记录

日期：2026-12-09

测试环境使用项目 `.venv`，Python 3.12、Playwright Python 1.65.3 和 Chromium 159.0.8154.6 Headless。真实浏览器通过本地 WSGI 服务打开 `/table-compare/`，选择 `examples/table_compare/before.db` 与 `after.db`，并在浏览器中操作表、匹配键、差异筛选和下载。

运行 CLI 和网页接口冒烟检查：

```bash
./.venv/bin/python scripts/smoke_table_compare.py
```

脚本退出码为 0，并输出“表数据快照比较冒烟通过”。CLI 检查覆盖新增、删除和修改记录，独有字段提示，按修改类型筛选及 CSV 导出。网页接口检查覆盖表结构读取、两侧表名、匹配键、差异数量、独有字段、大整数与 SQL `NULL`，并拒绝重复键。源数据库只读检查通过。

真实浏览器操作结果：

- 选择两份订单快照和 `orders` 表，使用 `id` 匹配并完成比较，页面显示新增 1 条、删除 1 条、修改 3 条。
- 将差异类型筛选为“修改”后显示 3 条，再搜索 `1004` 后显示 1 条差异记录。
- 导出当前筛选 CSV。文件含 UTF-8 BOM，解析后有 3 行，均为订单 `1004` 的修改字段 `status`、`amount` 和 `note`，差异类型均为“修改”。
- 浏览器没有 JavaScript 页面错误或控制台错误。
- 操作前后输入快照 SHA-256 一致。

```text
c4158c91132a4d9e481885565442ab899f40f9f54c73c62c890677315ca1c33f  examples/table_compare/before.db
815869663fad81eb5775899ddc70762afe2631bd966bfe09cf2d3ffc2dc010c6  examples/table_compare/after.db
```
