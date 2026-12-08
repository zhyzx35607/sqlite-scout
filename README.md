# SQLite Scout

SQLite Scout 是一个在本机运行的 SQLite 浏览、查询与导出工具。安装后执行一条命令即可打开中文网页：查看表结构、预览分页数据、运行只读 SQL，并把结果下载为 CSV。数据库连接使用 SQLite 的只读模式，查询不会修改源文件；程序不需要账号、云服务或模型密钥。

## 安装与第一次运行

建议在虚拟环境中安装：

```bash
python -m venv "${TMPDIR:-/tmp}/venv"
source "${TMPDIR:-/tmp}/venv/bin/activate"
python -m pip install .
```

安装完成后运行原创订单示例：

```bash
sqlite-scout demo
```

`demo` 会在 `examples/shop.sqlite` 创建（或复用）示例数据库并打开本地网页。浏览器地址通常是 `http://127.0.0.1:8765`。示例包含客户、商品、订单和订单明细，可以直接点击页面中的查询样例。按终端提示使用 `Ctrl+C` 退出服务。

## 打开自己的数据库

```bash
sqlite-scout open /path/to/your.sqlite
```

网页提供以下功能：

- 按名称搜索表和视图，查看字段名、类型、是否为空及主键；
- 分页预览数据，避免一次加载整张大表；
- 在记录详情中打开外键指向的记录，也可查看引用当前记录的记录；
- 在 SQL 编辑器中执行只读查询，结果显示在页面中；
- 一键下载当前查询结果 CSV；
- 页面和终端都会明确提示数据库以只读方式打开。

服务只监听本机。终端显示地址和退出方式；关闭终端中的进程即可停止网页。

## 浏览外键关联

SQLite Scout 使用数据库中声明的外键展示关联入口。单列和复合外键都可以直接打开匹配记录列表，列表会显示目标表与匹配数量。在详情中也可以查看哪些记录引用当前记录。空外键或没有匹配目标记录时，关联结果为空。整个过程使用只读连接，不会修改源数据库。

生成客户、订单和订单明细示例数据库并立即打开网页：

```bash
python examples/related_rows/create_demo.py && sqlite-scout open examples/related_rows/shop.db
```

在网页中打开客户记录，再进入关联订单和订单明细；也可以从订单或明细记录查看反向引用。

## 比较两个 SQLite 快照

`diff` 以只读方式打开变化前后的数据库，选择同名表后默认按主键匹配记录，显示新增、删除和修改；没有主键时可指定一个或多个唯一字段。匹配字段在任一数据库中有重复值时，命令会报告具体重复值并停止比较，避免把不同记录误配。字段新增或删除会作为结构变化单独列出。可导出包含字段前后值的 CSV，也可生成可离线打开的 HTML 报告。

仓库提供两份原创订单数据库。重新生成后，示例中的 `orders` 表有两条新增、一条删除和两条修改记录；变化前后的字段增减会单独列出，不计入逐行修改：

```bash
python examples/snapshot_diff/create_demo.py
sqlite-scout diff examples/snapshot_diff/before.db examples/snapshot_diff/after.db --table orders --csv /tmp/orders-diff.csv
```

CSV 使用 UTF-8 编码，每个发生变化的字段各占一行，包含变化类型、匹配键、字段名及前后值。也可以输出离线 HTML：

```bash
sqlite-scout diff examples/snapshot_diff/before.db examples/snapshot_diff/after.db --table orders --html /tmp/orders-diff.html
```

如需显式指定匹配字段（包括没有主键的表），使用 `表名=字段`；复合键用逗号分隔：

```bash
sqlite-scout diff examples/snapshot_diff/before.db examples/snapshot_diff/after.db --table orders --key orders=order_id --csv /tmp/orders-diff.csv
```

也可以打开本地网页，在导航中选择“快照对比”，访问 `http://127.0.0.1:8765/snapshot-diff/`，选择两份数据库、表和匹配字段后查看可筛选、分页的记录差异并下载 CSV：

```bash
sqlite-scout open examples/snapshot_diff/before.db
```

网页和命令行比较都只读输入数据库，不会生成迁移或写回数据。

## 命令行查询与导出

不启动网页也可以在终端执行查询：

```bash
sqlite-scout query examples/shop.sqlite "SELECT name FROM customers ORDER BY id"
sqlite-scout query examples/shop.sqlite \
  "SELECT name FROM customers ORDER BY id" \
  --csv /tmp/sqlite-scout-customers.csv
```

普通输出是易读的终端表格；指定 `--csv` 后会写入 UTF-8 CSV 文件，并在终端报告导出路径。SQL 仅允许只读语句（例如 `SELECT`、`WITH`、`EXPLAIN`），写入语句会被拒绝。

查看所有参数：

```bash
sqlite-scout --help
sqlite-scout open --help
sqlite-scout query --help
sqlite-scout diff --help
```

## 从源码验证

仓库带有精简的真实冒烟脚本。它会在临时虚拟环境中安装当前项目，生成示例数据库，调用 CLI，访问实际网页并检查查询没有改变源数据库：

```bash
python scripts/smoke_sqlite_scout.py
```

项目的 GitHub Actions 也会执行安装、编译检查和该冒烟流程。

真实浏览器展开修改记录、切换差异筛选并下载 CSV 的验收记录见 [快照差异浏览器验收记录](docs/snapshot-diff-browser-acceptance.md)。

## 开发约定

运行时只需要 Python 标准库和项目声明的轻量网页依赖。示例数据库与临时文件均可删除后重新生成；源码仓库不提交虚拟环境、构建产物或用户数据库。
