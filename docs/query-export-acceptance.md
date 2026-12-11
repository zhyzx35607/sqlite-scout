# SQL 查询结果导出验收记录

验收使用真实 SQLite 数据库和浏览器，覆盖 CSV、JSON、Markdown 三种完整结果导出。检查中文、`NULL`、空字符串、换行、列顺序、Markdown 转义、查询参数、行数、文件名和保存位置。验收脚本在 `.tmp/query-export-cli-round2/` 保留临时数据库、命令输出和导出文件。

## 现有导出测试

```bash
.tmp/query-export-round2-venv/bin/python -m pytest -q tests/test_query_export.py
# 退出码为 0，2 项通过
```

## 真实 Chromium 浏览器

```bash
PYTHONPATH=/root/.local/lib/python3.12/site-packages \
  .tmp/query-export-round2-venv/bin/python scripts/smoke_query_export_browser.py
# 退出码为 0，真实 Chromium 下载并重新打开 604 行及空结果的三种格式
```

浏览器验证了结果列顺序和完整文件内容，包含中文、`NULL`、换行和 Markdown 转义。导出预览显示最近一次成功执行的 SQL、行数、文件名和位置。空结果也能下载并重新打开。

临时虚拟环境缺少 Playwright，复跑使用已有的系统 Playwright 1.65.3 包。

## 真实 SQLite CLI 与大结果集

```bash
set -o pipefail
.tmp/query-export-round2-venv/bin/python -u scripts/smoke_query_export_cli.py \
  | tee .tmp/query-export-cli-round2.log
# 退出码为 0，三种 CLI 导出已重开核对，三种大结果集导出通过
```

CLI 为每种格式分别创建并重新打开带中文空格文件名的导出文件，逐项核对中文、`NULL`、空字符串、换行、列顺序，以及 CLI 展示的查询、参数、3 行计数、文件名和绝对保存位置。

大结果集包含 100,000 行，每行约 1 KiB。预览完整统计 100,000 行，Python 分配峰值为 0.87 MiB。CSV 写入 104,288,913 字节，峰值 0.96 MiB。JSON 写入 104,688,937 字节，峰值 0.97 MiB。Markdown 写入 104,788,929 字节，峰值 0.83 MiB。脚本还检查了三种输出的首尾内容和每行标记数量。峰值测量覆盖预览及导出写入过程，导出文件回读在测量区间之外。

## 脱敏与密钥扫描

```bash
.tmp/query-export-round2-venv/bin/python scripts/check_desensitization.py \
  --artifacts scripts/smoke_query_export_cli.py \
  --artifacts .tmp/query-export-cli-round2 \
  --output .tmp/query-export-round2-desensitization.json
# 退出码为 0，163 个文件、16 个 SQLite 文件、115085 行
# 手机号、非示例邮箱、本机用户路径、私钥和 Bearer 凭据命中均为 0

gitleaks detect --source . --redact --no-banner \
  --report-path .tmp/query-export-round2-gitleaks-history.json
# 退出码为 0，Git 历史扫描未发现泄漏

snapshot=.tmp/query-export-round2-secret-snapshot-final
mkdir -p "$snapshot/scripts" "$snapshot/docs" "$snapshot/.tmp"
cp scripts/smoke_query_export_cli.py "$snapshot/scripts/"
cp docs/query-export-acceptance.md "$snapshot/docs/"
cp -a .tmp/query-export-cli-round2 "$snapshot/.tmp/"
cp .tmp/query-export-cli-round2.log .tmp/query-export-tests-round2.log \
  .tmp/query-export-browser-round2.log "$snapshot/.tmp/"
gitleaks detect --source .tmp/query-export-round2-secret-snapshot-final \
  --no-git --redact --no-banner \
  --report-path .tmp/query-export-round2-gitleaks-final.json
# 退出码为 0，本轮改动、日志和 CLI 产物扫描未发现泄漏
```
