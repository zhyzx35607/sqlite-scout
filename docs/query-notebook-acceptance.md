# 查询笔记保存、参数执行与导出验收记录

验收日期：2026-12-09

主 README、查询笔记示例说明、CLI 帮助、网页模板和动态提示均使用简体中文。CLI 的 `--help`、`query-notebook --help` 和各管理及运行子命令帮助均实测确认包含中文用法、选项和功能说明；SQL、CLI 命令及参数名保留技术标识。

在项目虚拟环境中运行以下检查：

```bash
PYTHONPATH=src python -m unittest discover -s tests -p 'test_query_notebook*.py' -v
python scripts/smoke_query_notebook.py
python scripts/smoke_query_notebook_browser.py
```

4 个查询笔记单元测试通过。CLI 与服务端冒烟脚本通过已安装的 `sqlite-scout` 启动本地服务，创建并保存带中文参数说明的查询，重新读取后以不同参数执行；检查参数绑定结果、分页和完整 CSV，并确认源数据库哈希未变化。真实浏览器脚本使用 Playwright 1.65.3 和 Chromium 159.0.8154.6 操作页面，创建并重开查询，切换客户及日期参数，核对结果行并下载逐行比对 CSV；浏览器无 JavaScript 错误，源数据库哈希未变化。

网页操作覆盖保存和重新打开查询、填写绑定参数、运行和导出；CLI 操作覆盖创建、列出、参数运行和 CSV 导出。仓库密钥扫描 `gitleaks detect --source . --redact --no-banner` 未发现泄露项。工作树脱敏检查覆盖 53 个文本文件和 4 个 SQLite 示例库（4 张表、29 行），对密钥、令牌、路径、邮箱及电话号码模式均为零命中；两个未初始化 gitlink 没有可扫描文件。`git diff --check` 通过。
