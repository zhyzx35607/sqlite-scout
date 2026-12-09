# SQLite 表关系图验收记录

验收日期：2026-12-09

使用原创数据库 `.tmp/relationship-acceptance/原创书目.sqlite3` 实测，包含 `作者`、`书目`、`出版社资质`、`版权记录` 四张表。数据库完整性检查为 `ok`，外键检查为空；验收前后 SHA-256 均为 `396164e8df94f8db39c245dc8780e5e37806e7a3c8c63c0be1f0aba359b77f91`。

其中 `书目.作者编号` 引用 `作者.作者编号`，`版权记录.书目编号` 引用 `书目.书目编号`。`版权记录(授权出版社, 授权地)` 是指向 `出版社资质` 的隐式复合外键；目标复合主键顺序为 `(出版社编号, 出版地编号)`，图中对应显示 `授权出版社 → 出版社编号, 授权地 → 出版地编号`。

用中文 CLI 分别导出独立 HTML 与 SVG：

```bash
sqlite-scout 关系图 .tmp/relationship-acceptance/原创书目.sqlite3 --html .tmp/relationship-acceptance/关系图.html
sqlite-scout 关系图 .tmp/relationship-acceptance/原创书目.sqlite3 --svg .tmp/relationship-acceptance/关系图.svg
```

另以 `sqlite-scout open .tmp/relationship-acceptance/原创书目.sqlite3 --host 127.0.0.1 --port 50207 --no-browser` 启动本地只读网页，并用 Playwright Chromium 打开关系图。网页、独立 HTML 和独立 SVG 均显示 4 张表、3 条外键，三个关系标签与上述 SQLite 声明一致。网页明确标记只读。点击“书目”表名后展开全部四个字段，并将 `书目编号` 标为主键、`作者编号` 标为外键；离线 HTML 中点击表名也能展开字段。浏览器控制台无页面脚本异常。在线关系图及离线 HTML 的截图由浏览器实测生成；SVG 同时通过 XML 解析。

关系图单元测试覆盖真实外键、只读网页和 CLI 导出、源库硬链接覆盖保护，以及带引号和 `</script>` 的特殊表名转义与隐式复合外键顺序。全量 `unittest` 共 13 项通过，`compileall` 通过。`scripts/smoke_sqlite_scout.py` 在干净虚拟环境中通过，核对 CLI、只读网页、关联浏览、快照对比、CSV/HTML 导出及源库未修改；字段分析与查询笔记真实命令冒烟也通过。

`gitleaks detect --source . --redact --no-banner` 扫描 54 个提交，未发现泄漏；另以 `gitleaks detect --no-git` 扫描工作树文本文件，未发现泄漏。脱敏检查覆盖 57 个文本文件和 4 个 SQLite 示例库（共 4 张表、29 行），密钥、令牌、非示例邮箱、电话号码模式及敏感字段名均为零命中。
