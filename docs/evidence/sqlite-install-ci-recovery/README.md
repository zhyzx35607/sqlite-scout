# SQLite 安装与端到端：CI 因果恢复取证

记录日期：2026-12-21（UTC）。首轮工作区基线为
`497e588a3048f303b1ceac00da61d9e0042631ef`。本记录不代表该提交或待合并提交的远端检查已通过。

## 状态：因果修复仍阻塞

- 已确认目标运行失败，但尚未取得目标 job 的完整日志，首个异常及具体失败子命令未知。
- 本机默认索引连接失败、换可访问镜像后通过，只证明本机包源可达性影响复跑；不能据此推定远端 CI 根因，更不能宣称完成因果修复。
- 尚未建立同等环境、相同命令链下“原失败提交可重现失败 → 最小修复后通过”的证据，也未核验待合并 SHA 的远端必需检查。

## 运行身份与远端证据边界

以下两个 run/SHA 对应关系已在任务交接中确认，证据不得混用：

| Run | 提交 SHA | 本地可见证据 |
| --- | --- | --- |
| `50706850913` | `c4d1bc10834320f28453b8d0145202b25608a3db` | `$TMPDIR/sqlite-run-50706850913.html` 显示 `@c4d1bc1`、2026-12-21T01:20:46Z、PR #105 synchronize、Failure；安装与端到端 job 为 `156468197129`。 |
| `50699083653` | `78779be6fab5b13795c2297ef496a5c8510d3861` | 未取得该 run 的独立页面或完整日志，本地亦无该 SHA 的 git 对象；不能用其他运行补齐。 |

- 目标页面的 `#step:6:70` annotation 仅有 `Process completed with exit code 1.`，不能由此认定首个异常或哪条 smoke 命令失败。
- `$TMPDIR/gh-download` 实际对应 run `50692783743`，不是上述任一目标运行。
- `$TMPDIR/actions-50706850913-job-156468197129.log` 是 HTTP 403 权限错误，不是完整 job 日志；`$TMPDIR/run-logs.body` 为 `Not Found`。
- `$TMPDIR/gh-api-run.json`、`$TMPDIR/run-api.json`、`$TMPDIR/attempt-logs.zip` 实际为 API 限流错误响应，不是有效运行元数据或日志压缩包；不将其响应原文入库。
- `$TMPDIR/workflow-audit-20261221T024700Z-wQwARe.log` 与 `$TMPDIR/workflow-audit-exact-sha-20261221T024916Z-B8BEQo.log` 中，`gh run list`、分支保护/rulesets、check-runs/status 等相关查询因未登录退出 `4`。因此 required checks、分支保护及精确 SHA 的远端绿灯仍未验证。

## 目标失败 SHA 的原始 CI 命令

已通过 `git show c4d1bc10834320f28453b8d0145202b25608a3db:.github/workflows/ci.yml` 核对：
runner 为 `ubuntu-latest`，Python 为 `3.12`，先安装项目，再按以下顺序执行安装与端到端 suite。

```sh
python -m pip install . pytest
python scripts/smoke_sqlite_scout.py
python scripts/smoke_installed_sqlite_query_export.py
python scripts/smoke_foreign_key_orphans.py
```

当前基线 `497e588` 的该 suite 只有前两条 smoke 命令。前轮本地配对记录在第二条 smoke 失败时未运行第三条，不能表述为完整复现了目标 SHA 的全部命令链。

隔离语义也不同：目标 `c4d1bc1` 的 installed-query smoke 使用 `venv --system-site-packages`，构建带 `--no-deps`，安装带 `--no-index --no-deps`；基线 `497e588` 改为干净 venv，并构建、离线安装全部依赖。因此两者通过不能直接等同为相同隔离强度下的修复前后对照。

## 前轮本地对照：不是远端因果证明

这些日志证明执行结果，但未完整保留统一的外层命令头和环境；不补造执行器路径、包源切换命令或环境完全一致的结论。

| 条件 | 观察结果 | 临时证据 |
| --- | --- | --- |
| 目标 `c4d1bc1`，初次非隔离尝试 | 安装遇到 PEP 668 `externally-managed-environment`；首条 smoke 连接本地服务失败后被中断，出现 `KeyboardInterrupt`。不是有效的完整失败复现。 | `$TMPDIR/failed-sha-python__m_pip_install_._pytest.log`；`$TMPDIR/failed-sha-python_scripts_smoke_sqlite_scout.py.log` |
| 目标 `c4d1bc1`，隔离重跑、默认索引 | 项目安装及首条 smoke 通过；installed-query 在构建源码快照 wheel 时获取 `setuptools>=68` 连接被拒，退出 `1`，尚未执行到安装后 CLI 断言。 | `$TMPDIR/isolated-failed-sha-python__m_pip_install_._pytest.log`；`$TMPDIR/isolated-failed-sha-python_scripts_smoke_sqlite_scout.py.log`；`$TMPDIR/isolated-failed-sha-python_scripts_smoke_installed_sqlite_query_export.py.log` |
| 目标 `c4d1bc1` 与基线 `497e588`，默认索引配对 | 两者项目安装、首条 smoke 均通过；第二条均在获取构建依赖 `setuptools>=68` 时连接被拒。只定位了本机复跑的失败点。 | `$TMPDIR/causal-recovery-repro-497e588/c4d1bc1.log`；`$TMPDIR/causal-recovery-repro-497e588/497e588.log` |
| 目标 `c4d1bc1` 与基线 `497e588`，换可访问镜像后重跑 installed-query | 两者均退出 `0`；CSV 表头及两行数据、特殊字符、NULL/空字符串约定和源库摘要不变检查通过。目标脚本仍可继承宿主依赖，不能忽略该隔离差异。 | `$TMPDIR/verified-failed-sha-installed-query-with-mirror.log`；`$TMPDIR/verified-current-installed-query-with-mirror.log` |

补充复跑也得到同样的本机现象：`$TMPDIR/audit-smoke-sqlite-scout-Pd9GsF.log` 通过，`$TMPDIR/audit-smoke-installed-query-export-E2k4yk.log` 在默认索引获取构建依赖失败，`$TMPDIR/audit-smoke-installed-query-export-mirror-wZHeDC.log` 换镜像后通过。换镜像不是已验证的 CI 修复。

## Round 2 本地精确命令复核（2026-12-21 UTC）

- 本轮检查基线完整 SHA 为 `9c657df4780bafb467a62326c19a71161a52b92b`，执行时工作区代码来自该提交。当前 workflow 的 unittest、pytest、结构报告与脱敏、查询与导出、表浏览与统计、数据库比较、浏览器依赖安装及浏览器 smoke 均退出 `0`。安装与端到端 suite 退出 `1`；因此本地等价的 `smoke` 聚合条件为 `CHECKS_RESULT=failure`、`BROWSER_RESULT=success`，聚合必须失败。
- 在新建临时 venv 后，原样执行 workflow 安装命令 `python -m pip install . pytest` 退出 `0`。随后按 workflow 原顺序执行 `python scripts/smoke_sqlite_scout.py`（退出 `0`）和 `python scripts/smoke_installed_sqlite_query_export.py`（退出 `1`）；原样重复这两条 suite 命令仍得到同样结果。没有切换包源或放宽安装隔离。
- 当前本地重现的**首个底层异常**出现在第二条 smoke 里，源码快照 wheel 的隔离构建环境访问 `/simple/setuptools/` 时连续收到 `NewConnectionError ... [Errno 111] Connection refused`。其后 pip 汇总为 `No matching distribution found for setuptools>=68`，smoke 在 `scripts/smoke_installed_sqlite_query_export.py:53` 将它包装为 `RuntimeError`，CI suite 最终返回 `1`。这些是该本地复跑的网络/依赖解析失败链，不是目标 GitHub run 的已确认异常；由于 wheel 尚未构建，正式 CLI 的仓库外临时 SQLite 查询断言没有执行。
- 该复跑的完整日志、命令记录和退出码保存在仓库外：`/data/factory-tmp/auto-20261220-sqlite-install-e2e-causal-recovery/sqlite-ci-round2-20261221T031436Z/install_and_e2e.log`、`install_and_e2e.retry.log`、对应 `.command.txt` 与 `.exit_code`；其余 suite 各有相同命名的 `.log`、`.command.txt` 和 `.exit_code`。`01-install.log` 记录原安装命令成功。日志中的本地异常不能补足缺失的目标 run 原始日志。
- 目标 run `50706850913`（完整 SHA `c4d1bc10834320f28453b8d0145202b25608a3db`）仍未取得完整 job 日志：其 annotation 只有下游 `Process completed with exit code 1.`，无法区分远端的首个有效异常及失败子命令。故本轮未做代码层因果修复，也未证明干净安装后的正式入口查询成功；因果结论仍阻塞。
- 本轮重新取证时，`gh auth status` 显示 CLI 未登录，`gh run view 50706850913 --repo zhyzx35607/sqlite-scout --log` 退出 `4`；匿名查询该 run 与 jobs 的 GitHub API 均返回 HTTP `403`（共享出口 IP 的未认证 API rate limit 已用尽）。这只是日志读取受阻证据，不是目标运行日志或其异常证据。
- `python scripts/check_desensitization.py` 退出 `0`；非示例邮箱、手机号、本机用户路径、私钥和 bearer credential 的命中数均为 `0`。其余完整结构/脱敏 suite 记录在同一目录的 `structure_and_desensitization.log`。

## 禁止合并条件与后续取证

以下条件未全部满足前，不得将本轮记录或本地绿色结果作为合并依据：

1. 取得目标 run/job 的完整原始日志，核对 run、完整 SHA、workflow 和 job 身份，定位首个异常及失败子命令。
2. 在同等环境、同一完整命令链下重现该异常；针对已确认根因作最小改动，并保留失败前、修复后及回归验证证据。
3. 核验实际待合并 SHA 的 required checks 和聚合检查全部成功，且满足分支保护要求；其他 SHA 的成功不能替代。
4. 不得通过删除测试、跳过或吞掉异常、降低安装隔离强度、依赖宿主包、自动换源重试等方式掩盖失败并将绿色称作修复。

原始日志保留在仓库外，仅以 `$TMPDIR/<相对路径>` 引用；未将个人路径、email、secret、IP 或未脱敏 API 响应复制进本记录。
