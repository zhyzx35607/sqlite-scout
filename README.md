# SQLite Scout

SQLite Scout 是一款本地运行的 SQLite 浏览、查询与数据检查工具。无需账号或云服务：打开数据库后即可在中文网页中浏览表结构和记录，也可以从终端查询、筛选、比较快照并导出结果。

## 功能亮点

- **快速了解数据库：** 搜索表与字段，查看索引、主键及已声明的外键关系；用结构图查看表之间的关系。
- **浏览与分析数据：** 分页浏览记录，按字段筛选和排序，查看字段分布与数据质量。
- **运行与复用查询：** 执行只读 SQL，查看查询计划，保存查询和参数化笔记，并导出 CSV、JSON 或 Markdown。
- **检查变化：** 比较数据库结构、表数据或两份数据库快照，查看新增、删除和修改内容。
- **按需修改记录：** 网页编辑具备唯一定位条件的单条记录；确认后才写入，并显示变更前后值。

## 安装与体验

需要 Python 3.10 或更高版本。建议在虚拟环境中安装：

```bash
python3 -m venv "${TMPDIR:-/tmp}/venv"
source "${TMPDIR:-/tmp}/venv/bin/activate"
python -m pip install .
```

一键创建订单示例并打开网页：

```bash
sqlite-scout demo
```

默认监听 `http://127.0.0.1:8765`，并尝试打开浏览器。终端按 `Ctrl+C` 可停止服务。也可以指定示例数据库位置或关闭自动打开浏览器：

```bash
sqlite-scout demo --database /tmp/shop.sqlite --no-browser
```

## 打开自己的数据库

```bash
sqlite-scout open /path/to/your.sqlite
```

网页默认只监听本机地址。打开后可在表列表中选择表，查看和筛选记录；需要执行查询时，切换到 SQL 编辑器。

也可以直接在终端查询。以下示例可用于 `sqlite-scout demo` 创建的数据库：

```bash
sqlite-scout query examples/shop.sqlite \
  'SELECT id, name, city FROM customers ORDER BY id LIMIT 5'
```

其他常用入口：

```bash
# 搜索表名或字段名并生成 Markdown 数据字典
sqlite-scout data-dictionary /path/to/your.sqlite --search customer

# 查看指定表的字段分布
sqlite-scout profile /path/to/your.sqlite --table customers

# 比较两份数据库的结构和数据
sqlite-scout diff before.sqlite after.sqlite

# 查看所有命令及参数
sqlite-scout --help
sqlite-scout query --help
```

## 数据安全

普通浏览、分析和查询以 SQLite 只读连接打开数据库；SQL 查询也只接受只读语句。网页中的记录编辑是明确的例外：只有用户确认提交后才会写入数据库。建议在修改前备份重要数据。

## 更多资料

- [参数化查询笔记](docs/query-notebook-acceptance.md)
- [查询结果导出](docs/query-export-acceptance.md)
- [关系图与结构图](docs/relationship-diagram-acceptance.md) · [结构图浏览](docs/schema-diagram-acceptance.md)
- [表数据比较](docs/table-compare-acceptance.md) · [关联记录浏览](docs/related-rows-browser-acceptance.md)
