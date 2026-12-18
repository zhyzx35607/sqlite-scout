# 表数据差异离线报告验收记录

验收日期：2026-12-18。验证对象为当前工作区中的 `table-data-diff` CLI、Markdown 导出及单文件 HTML 离线报告。

## 原有 Markdown 链路

原有 `--markdown`（兼容别名 `--md`）导出保持可单独使用；HTML 是新增的并行产物，不替代 Markdown。一次比较也可同时输出两种格式：

```bash
sqlite-scout table-data-diff before.sqlite after.sqlite \
  --table 订单 --key 门店,单号 \
  --markdown 订单差异.md --html 订单差异.html
```

验收时用同一次真实 CLI 调用生成了[Markdown 报告](evidence/table-data-diff-round2/离线差异报告.md)和[离线 HTML 报告](evidence/table-data-diff-round2/离线差异报告.html)。Markdown 报告保留 SQL `NULL`（`（SQL NULL）`）与空字符串（`（空字符串）`）的不同标记。

## 真实浏览器证据

可复现命令（从仓库根目录运行）：

```bash
PLAYWRIGHT_BROWSERS_PATH=.tmp/ms-playwright .tmp/round2-venv/bin/python scripts/smoke_offline_data_diff_report.py --artifacts-dir docs/evidence/table-data-diff-round2
```

该命令通过正式 CLI 生成报告，再由真实 Chromium 以 `file://` 打开；报告、合成 SQLite 输入、完整终端输出及截图都保存在 `docs/evidence/table-data-diff-round2/`。命令和退出码见[浏览器冒烟日志](evidence/table-data-diff-round2/browser-smoke.log)，截图对应的就是该目录内的 HTML 报告。目标目录可重复使用，冒烟脚本会在重新创建合成数据库前删除同名旧文件。

![真实 Chromium 打开的离线差异报告](evidence/table-data-diff-round2/离线数据差异报告.png)

| 验收项 | 结果 |
| --- | --- |
| 按变化类别筛选 | 通过；仅显示所选类型 |
| 复合主键搜索 | 通过；按两列键查找目标记录 |
| 旧值与新值并列 | 通过；修改详情同时显示变化前后值 |
| SQL `NULL` 与空字符串 | 通过；界面和 Markdown 均明确区分 |
| 恶意单元格 | 通过；注入样例仅按文本显示，未执行 |
| 无外网依赖 | 通过；离线 `file://` 浏览期间无 HTTP(S) 请求；HTML 中唯一的 `https://` 字样来自恶意单元格测试载荷 |
| 数据库只读 | 通过；两份输入文件比较前后 SHA-256 一致 |

输入数据库 SHA-256：变化前 `40662ae961395f52be90fbde49d5d00da1f56562fc2a9186b833c8ff806b23ae`；变化后 `ff9cfd551b504f0d4c49c79813242b2605fdb719c4794cfe96ed19ba2816b07a`。完整输出包含每项断言、报告/截图路径和进程退出码。

## 测试与 CI 复跑

最初的导入失败来自选错 Python 环境：系统 `/usr/local/bin/python` 没有 Flask，导入时报 `ModuleNotFoundError: No module named 'flask'`；不是比较引擎故障。项目已安装到 `.tmp/round2-venv`，该环境为 Python 3.12.3、Flask 3.1.3、pytest 9.2.0、Playwright 1.66.0。复跑使用此项目环境及 CI 中的原命令，没有重写比较引擎，也没有放宽测试。

| 工作流套件 / 验证 | 结果 | 完整日志 |
| --- | --- | --- |
| `python -m pip install . pytest` | 退出码 0 | [安装](evidence/table-data-diff-round2/ci-install.log) |
| `python -m unittest discover -s tests -v`（156 项） | 退出码 0 | [unittest](evidence/table-data-diff-round2/ci-unittest.log) |
| `python -m pytest`（156 项） | 退出码 0 | [pytest](evidence/table-data-diff-round2/ci-pytest.log) |
| 结构报告、编译和脱敏检查套件 | 退出码 0 | [结构与脱敏](evidence/table-data-diff-round2/ci-structure-desensitization.log) |
| 查询与导出套件 | 退出码 0 | [查询与导出](evidence/table-data-diff-round2/ci-query-export.log) |
| 表浏览与统计套件 | 退出码 0 | [表浏览与统计](evidence/table-data-diff-round2/ci-table-browse-statistics.log) |
| 数据库比较套件 | 退出码 0 | [数据库比较](evidence/table-data-diff-round2/ci-database-compare.log) |
| 安装与端到端套件 | 退出码 0 | [安装与端到端](evidence/table-data-diff-round2/ci-install-e2e.log) |
| 浏览器作业（含所有 `--require-browser` 流程） | 退出码 0 | [浏览器作业](evidence/table-data-diff-round2/ci-browser-job.log) |

针对本功能的定向测试命令为 `.tmp/round2-venv/bin/python -m pytest tests/test_table_data_diff.py tests/test_table_data_diff_html.py`；浏览器冒烟的真实命令、逐项结果和退出码分别记录在[定向测试日志](evidence/table-data-diff-round2/targeted-tests.log)与[浏览器冒烟日志](evidence/table-data-diff-round2/browser-smoke.log)。

## CI 失败根因审计

已复现并定位本轮工作区出现的导入失败：调用系统 Python 时其环境没有项目依赖 Flask；用项目安装流程在 `.tmp/round2-venv` 安装项目后，定向测试及完整 CI 命令均通过。因此本地失败根因是环境/解释器不匹配，不支持据此修改比较逻辑或削弱测试。

另一次真实浏览器冒烟重跑曾以退出码 1 结束，错误为 `table "records" already exists`：证据目录保留了前次生成的 SQLite 文件，而脚本直接在旧文件中重复建表。已确认是验收脚本对复用 `--artifacts-dir` 不幂等，并非比较引擎或数据差异断言失败；修复为创建合成数据库前移除同名旧文件后，针对测试与真实 Chromium 重跑均退出码 0。完成日志和退出码见上方链接的定向测试及浏览器冒烟日志。

远端 GitHub Actions 最近运行记录本轮无法核验：`gh auth status` 返回“未登录”，退出码 1。故本记录不把未访问的远端运行推断成某个失败原因；如需确认远端某次运行的具体日志，需在已认证环境提供该运行记录或重新授权后审计。
