# SQLite 快照对比验收记录

日期 2026-12-06

## 冒烟脚本

在主工作树以 Python 3.12.3 执行既有真实文件冒烟脚本：

```bash
python3 scripts/smoke_sqlite_scout.py
```

脚本在干净虚拟环境中安装项目并退出码为 0。终端输出“通过：干净虚拟环境安装、网页查询与导出、关联浏览、SQLite 快照对比、离线报告及源库只读检查。”快照检查直接读取仓库中的 `examples/snapshot_diff/before.db` 和 `after.db`，报告写入临时目录。

## 独立模块入口

工作者 A 在独立工作副本中安装项目后运行：

```bash
python -m sqlite_scout.snapshot_diff examples/snapshot_diff/before.db examples/snapshot_diff/after.db --html /tmp/sqlite-diff-agent-a-default.html
python -m sqlite_scout.snapshot_diff examples/snapshot_diff/before.db examples/snapshot_diff/after.db --table sync_items --key sync_items=source_ref --html /tmp/sqlite-diff-agent-a-keyed.html
```

默认终端摘要报告新增表 `audit_log`、删除表 `legacy_notes`，并显示 `customers` 新增字段 `city`、删除字段 `email`。全库记录变化合计新增 4、删除 4、修改 3。`order_lines` 按复合主键 `order_id, line_no` 识别数量从 1 变为 2 的修改记录。HTML 有可展开的记录变化，显示 `林晓`、`金卡`，并在相关记录中把已删除字段显示为“字段不存在”。

默认无键的 `sync_items` 只显示结构与行数，摘要提示没有可用主键或关联键。HTML 同样显示该提示，没有把“库存商品 A”推测为记录变化。指定 `source_ref` 后，摘要识别 `erp-A` 的 `quantity` 从 1 变为 5、删除 `erp-B`、新增 `erp-C`。离线 HTML 展开后显示逐列前后值以及新增、删除记录的列内容。

## CLI diff 子命令

工作者 B 在另一份独立工作副本中安装项目，运行复合主键、指定关联键和默认无键三种情况：

```bash
sqlite-scout diff examples/snapshot_diff/before.db examples/snapshot_diff/after.db --table order_lines --html /tmp/sqlite-snapshot-diff-worker-b-primary.html
sqlite-scout diff examples/snapshot_diff/before.db examples/snapshot_diff/after.db --table sync_items --key sync_items=source_ref --html /tmp/sqlite-snapshot-diff-worker-b-keyed.html
sqlite-scout diff examples/snapshot_diff/before.db examples/snapshot_diff/after.db --table sync_items --html /tmp/sqlite-snapshot-diff-worker-b-unkeyed.html
```

复合主键摘要显示新增、删除、修改各 1 条，修改行的 `quantity` 从 1 变为 2。离线 HTML 显示 `order_id, line_no` 键、`quantity` 前后值，以及增删行对应的“记录不存在”。

指定关联键后，摘要显示 `erp-A` 的 `quantity` 从 1 变为 5，同时识别 `erp-B` 删除和 `erp-C` 新增。HTML 的逐列变化与终端一致。未指定键时，记录变化为新增 0、删除 0、修改 0，摘要和 HTML 提示没有可用主键或关联键，且没有匹配任何商品记录。

## 源数据库完整性

两份示例数据库在两名工作者验收前后 SHA-256 保持一致，也与验收基线提交中的文件一致。

| 文件 | SHA-256 |
| --- | --- |
| `before.db` | `f3018ce7524664ab9fbb73d6423ccde054a18bf4e6c2e1b430df37da23421a8c` |
| `after.db` | `9793df75d43387966a6e20022ba9418358e47f15f6f8fab48e211ec59fd98c5e` |

主工作树的完整冒烟脚本也在每次快照对比前后校验这两个文件的哈希相同。

## 脱敏与密钥检查

`gitleaks detect --source . --redact --no-banner` 扫描当前工作树与 Git 提交历史，没有发现密钥。邮箱格式扫描只命中现有演示数据中的 `@example.com` 地址，没有发现非示例邮箱、Bearer 凭据、AWS 访问密钥或私钥标记。

## 独立副本协作

两名工作者均从 `b474ea7` 创建独立 detached Git worktree，各自安装项目并运行验收命令。工作者 A 复核模块入口及默认无键行为，工作者 B 复核 CLI 子命令的复合主键、自选关联键和无键行为。两人均确认报告内容与数据库哈希符合预期，验收后各自工作副本 `git status --short` 为空。主工作树据此集成验收记录，并在现有冒烟脚本中补充 CLI 子命令的主键和自选关联键逐列断言。
