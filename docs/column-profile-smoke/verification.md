# 字段概览核验记录

相对基线 `a975a43`，字段概览的完整变更可通过 `git diff --binary a975a43..HEAD` 查看，包含 CI 工作流、既有冒烟入口、统计实现、CLI／网页入口、回归测试和本目录验收产物。

## 实际冒烟

按 `.github/workflows/ci.yml` 浏览器 job 安装依赖后执行 `python scripts/smoke_column_profile.py`。本次在真实 Chromium 上共通过 29 项：CLI 15 项、HTTP 12 项、浏览器 1 项，以及数据库结构／内容／SHA-256 前后不变 1 项。逐项 stdout 保存在 [`smoke-run.txt`](smoke-run.txt)，机器可读明细在 [`summary.json`](summary.json)，CLI 示例在 [`cli-output.txt`](cli-output.txt)。浏览器诊断中的 console error、page error 和 HTTP 5xx 均为空。

## 关键核验

- **NULL 与空字符串**：混合值截图及 CLI 输出分别显示 `NULL` 计数为 1、空字符串 `''` 为文本常见值 1 次；整数 `0` 与文本 `"0"` 也分别计数。网页 API 结果与独立 SQL oracle 完全一致。
- **前十与稳定排序**：默认结果只展示 10 项；排序截图依次为 `rank-01` 至 `rank-10`，频次为 13 至 4。统计 SQL 先按频次降序，再按 SQLite 存储类型及 `BINARY` 值升序；并列结果由单元测试重复核对。
- **空表**：截图显示总行数、NULL 数、非空数、唯一值数均为 0，空值比例为 0.0%，且提示该表为空、无常见值。
- **只读保护**：冒烟在 CLI、HTTP 与浏览器操作前后比较合成数据库 schema、全部表内容及文件 SHA-256，三者保持不变。
- **单字段范围**：CLI 入口传入 `columns=[args.column]`，网页入口传入 `columns=[request.args.get("column", "")]`；浏览器冒烟切换到 `category` 后只返回该字段。回归测试还断言单字段 API 不调用旧的整表 profiler；不会因打开字段分析而自动统计所有字段。

## 截图核验

- [`mixed-default.png`](mixed-default.png)：人工核对 NULL、空字符串、整数 0 与文本 0 的展示互不混淆。
- [`ranked-default.png`](ranked-default.png)：人工核对默认前十项及对应的递减频次完整可见。
- [`empty-table.png`](empty-table.png)：人工核对空表提示、零计数和 0.0% 比例。
