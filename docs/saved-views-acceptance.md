# 保存视图验收记录

验收日期为 2026-12-10。

在隔离 Python 3.12 虚拟环境安装项目后运行以下脚本，退出状态为 0，输出通过。

```bash
/tmp/sqlite-scout-round2-venv/bin/python scripts/smoke_table_browser.py
```

脚本创建 420 行临时 SQLite 数据库，并启动真实的 `sqlite-scout open` 本地网页服务。它保存 `status` 等于“处理中”、`note` 包含“关键词”的组合筛选，按 `id` 降序排序，并只显示 `id`、`label`、`note` 三列。读取保存视图后，接口返回相同筛选与排序下的 13 行结果，展示列顺序也与保存状态一致。导出的 CSV 包含相同三列和全部 13 行，顺序与筛选结果一致。

脚本随后重启网页服务，再次读取并打开保存视图，逐项比较持久化状态和结果数据。源 SQLite 文件哈希未变化。网页 HTML 与 JS 静态检查确认保存视图控件及恢复调用已接线，创建、重启读取、重新查询和 CSV 导出由真实 HTTP 请求验证，未使用浏览器自动化。

另运行 `PLAYWRIGHT_BROWSERS_PATH=.tmp/ms-playwright .tmp/saved-views-venv/bin/python scripts/smoke_saved_table_views_browser.py --require-browser`，通过真实 Chromium 操作 `examples/related_rows/create_demo.py` 生成的 SQLite 示例库：创建“已完成”订单筛选并调整列顺序，保存视图，切换到 `customers` 表，重启网页服务后重新打开视图；筛选条件、单行结果和三列布局均恢复，示例库哈希未变化。CI 安装 Chromium 后运行相同脚本。`python -m unittest discover -s tests -v` 的 31 项测试全部通过。

`gitleaks detect --source . --redact --no-banner` 扫描提交历史与工作树，未发现密钥。脱敏扫描检查 94 个跟踪的 UTF-8 文本文件，以及 10 个 SQLite 文件中的 12 张表、20048 行数据，未发现非示例邮箱、中国手机号格式或本机用户绝对路径。

本轮 `gitleaks detect --source . --redact --no-banner` 历史扫描未发现密钥；另将本轮 4 个暂存文件复制到临时目录并运行 `gitleaks detect --no-git --redact --no-banner`，也未发现泄漏。脱敏检查覆盖 107 个文本文件及 11 个 SQLite 文件中的 16 张表、20067 行，非示例邮箱、手机号和本机用户路径均为零命中。
