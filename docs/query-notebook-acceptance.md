# 查询笔记保存、参数执行与导出验收记录

验收日期：2026-12-09

主 README、查询笔记示例说明、CLI 帮助、网页模板和动态提示均使用简体中文。CLI 的 `--help`、`query-notebook --help` 和各管理及运行子命令帮助均实测确认包含中文用法、选项和功能说明；SQL、CLI 命令及参数名保留技术标识。

在项目虚拟环境中运行以下检查：

```bash
PYTHONPATH=src python -m unittest discover -s tests -p 'test_query_notebook*.py' -v
python scripts/smoke_query_notebook.py
python scripts/smoke_query_notebook_browser.py
```

完整 unittest 套件的 14 项测试通过，其中 5 项覆盖查询笔记。CLI 与服务端冒烟脚本通过已安装的 `sqlite-scout` 启动本地服务，创建、列出、编辑、复制、删除并重新读取带中文参数说明的查询；以不同参数执行，检查绑定结果、注入值作为普通参数处理、分页、只读拒绝和完整 CSV，并确认源数据库哈希未变化。真实浏览器脚本使用 Playwright 1.65.3 和 Chromium 159.0.8154.6 操作页面，通过表单创建并重开查询，编辑名称、SQL 和中文说明，复制并删除副本，读取剪贴板确认 SQL 内容，切换客户及日期参数并核对结果行，下载逐行比对 CSV；重启服务后再次运行已保存查询，浏览器无 JavaScript 错误，源数据库哈希未变化。

网页操作覆盖创建、编辑、复制、删除、重新打开查询、复制 SQL、填写绑定参数、运行和导出；CLI 操作覆盖创建、列出、编辑、复制、删除、参数运行和 CSV 导出。仓库密钥扫描 `gitleaks detect --source . --redact --no-banner` 未发现泄露项。脱敏检查扫描 62 个文本文件及 4 个 SQLite 示例库（4 张表、29 行），未发现密钥、令牌、本机用户路径或电话号码；9 个邮箱格式字符串全部使用保留的 `example.com` 示例域名。`.agent-docs` 和 `.agent-ui` 是没有 `.gitmodules` 映射的 gitlink，工作树目录为空。`git diff --check` 通过。
