# SQLite Scout

SQLite Scout 是一个在本机运行的 SQLite 浏览、查询与导出工具。安装后执行一条命令即可打开中文网页：查看表结构、预览分页数据、分析字段分布、运行只读 SQL，并把结果下载为 CSV。数据库连接使用 SQLite 的只读模式，查询不会修改源文件；程序不需要账号、云服务或模型密钥。

## 安装与第一次运行

建议在虚拟环境中安装：

```bash
python -m venv "${TMPDIR:-/tmp}/venv"
source "${TMPDIR:-/tmp}/venv/bin/activate"
python -m pip install .
```

安装完成后打开订单示例：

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
- 在表详情中按等于、包含、数值范围、日期文本范围及空值筛选记录，多个条件取交集；
- 选择结果列、排序和分页，查看带参数的实际 SQL，并将全部匹配记录导出为 CSV；
- 在记录详情中打开外键指向的记录，也可查看引用当前记录的记录；
- 在 SQL 编辑器中执行只读查询，结果显示在页面中；
- 一键下载当前查询结果 CSV；
- 在“查询笔记”中创建、编辑、复制和删除具名 SQL 查询，保存命名参数的中文说明，再次打开时填写参数即可运行并下载结果；
- 页面和终端都会明确提示数据库以只读方式打开。

服务只监听本机。终端显示地址和退出方式；关闭终端中的进程即可停止网页。

## 点选条件筛选订单

生成订单筛选示例数据库并打开：

```bash
python examples/row_filter/create_demo.py
sqlite-scout open examples/row_filter/orders.db
```

打开 `orders` 表后，选择 `customer_name`，比较方式选“包含”并输入 `林`；再为 `amount` 添加 `200` 到 `600` 的范围条件，为 `remark` 添加“为空”条件。首版多个条件取交集。结果可以选择展示列、按字段升序或降序，并逐页浏览。面板会显示查询 SQL 和绑定参数，下载 CSV 时会导出所有匹配记录，不受当前页限制。

也可以用同一组条件执行命令行筛选，或直接导出完整结果：

```bash
sqlite-scout filter examples/row_filter/orders.db orders \
  --contains customer_name=林 --range amount=200,600 --null remark \
  --columns order_id,customer_name,amount,remark --sort amount --page 2 --page-size 25

sqlite-scout filter examples/row_filter/orders.db orders \
  --contains customer_name=林 --range amount=200,600 --null remark \
  --columns order_id,customer_name,amount,remark --sort amount \
  --csv 筛选订单.csv
```

数值范围按 SQLite 数值比较规则执行。日期范围把字段值当作文本比较，不会自动解析或规范化日期；只有采用统一且可按字典序排序的格式（例如 `YYYY-MM-DD`）时，文本范围才等同于日期先后顺序。空值条件匹配 SQL `NULL`，不匹配空字符串。

## 字段分布与数据质量

`profile` 可查看表行数及各字段的声明类型、SQLite 亲和类型、实际存储类型、空值数量与比例、唯一值数量、数值最小值和最大值，以及出现频率最高的 10 个文本值。唯一值数量不计 `NULL`，数值范围仅统计实际存储为整数或实数的值。命令行支持导出 CSV；本地网页的表详情页也提供“字段分析”入口，可按字段名搜索并下载 CSV。整个分析以只读方式访问数据库。

仓库已附带 `examples/data_profile/orders.sqlite` 示例数据库，包含整数、实数、文本、重复值和空值。查看 `orders` 表并导出 CSV：

```bash
sqlite-scout profile examples/data_profile/orders.sqlite --table orders
sqlite-scout profile examples/data_profile/orders.sqlite --table orders --csv /tmp/orders-profile.csv
```

运行 `python examples/data_profile/create_demo.py` 可重新生成该示例数据库。

也可以在网页中查看字段概览：

```bash
sqlite-scout open examples/data_profile/orders.sqlite
```

打开 `orders` 表详情后选择“字段分析”，可搜索字段、查看统计并下载 CSV。安装项目后，仓库提供的真实命令冒烟脚本会运行 CLI、启动本地网页，并核对字段统计、CSV 导出和源数据库未被修改：

```bash
python examples/data_profile/smoke.py
```

## 分组汇总

在表详情中打开“分组汇总”，选择一个或两个分组字段，再选择记录数、指定字段的非空计数、合计或平均值。结果可按列排序、复制生成的只读 SQL，并下载完整汇总 CSV。分组字段的 `NULL` 会作为独立分组显示；记录数统计全部行，非空计数、合计和平均值按 SQLite 规则忽略聚合字段中的 `NULL`。

仓库提供可重复生成的原创订单数据库，包含多个地区、多种商品，以及缺失的地区、商品和金额：

```bash
python3 examples/group_summary/create_demo.py
sqlite-scout open examples/group_summary/orders.db
```

在网页中打开 `orders` 表的详情，选择 `region` 和 `product` 分组，再统计订单数、金额合计和金额平均值。空地区与空商品也会出现在汇总结果中。

同一汇总也可以从命令行生成，并将完整结果导出为 CSV：

```bash
sqlite-scout summarize examples/group_summary/orders.db orders \
  --group-by region --group-by product \
  --count --sum amount --avg amount \
  --csv /tmp/orders-summary.csv --show-sql
```

使用 `--count-non-null amount` 可统计金额非空的订单数。网页与 CLI 展示的 SQL 都可以直接执行并用于核对汇总结果。

## 浏览外键关联

SQLite Scout 使用数据库中声明的外键展示关联入口。单列和复合外键都可以直接打开匹配记录列表，列表会显示目标表与匹配数量。在详情中也可以查看哪些记录引用当前记录。空外键或没有匹配目标记录时，关联结果为空。列表支持分页、返回来源记录，并可展开查看实际查询条件。

数据库没有声明外键时，可在记录详情的“手动配置关联”中选择另一张表，再逐组指定当前记录字段与关联表字段的对应关系；复合字段映射也可以保存。页面会标记关系来自“数据库外键”还是“用户指定”，程序不会猜测字段关系。手动配置保存在数据库旁的独立 `<数据库文件名>.sqlite-scout.json` 文件中，源数据库仍以只读方式打开。

生成客户、订单和订单明细示例数据库并立即打开网页：

```bash
python examples/related_rows/create_demo.py && sqlite-scout open examples/related_rows/shop.db
```

示例包含客户、订单、订单明细和没有声明外键的旧系统订单。在网页中打开订单 5001，可沿外键进入客户林晓（上海），再从客户记录查看其 2 条关联订单；重新打开订单 5001 可查看 2 条订单明细。手动指定旧系统订单关系后，关闭并重新启动网页，配置仍会保留。完整页面操作步骤与本轮浏览器实测记录见 [外键及手动关联浏览验收](docs/related-rows-browser-acceptance.md)。

## 对比两个 SQLite 备份

快照对比会以只读方式打开两个数据库，列出新增、删除的表和字段变化，并按主键比较记录，显示新增、删除和逐列修改。无主键的表不会尝试猜测记录对应关系；可以通过 `--key` 为指定表提供关联键。报告是可离线打开的 HTML 文件，修改记录的前后值可展开查看。

仓库附带一组可直接运行的小型示例数据库，也可以随时重新生成：

```bash
python examples/snapshot_diff/create_demo.py
python -m sqlite_scout.snapshot_diff examples/snapshot_diff/before.db examples/snapshot_diff/after.db --html diff.html
```

示例命令会在终端显示结构和记录摘要，例如：

```text
表：新增 1，删除 1，字段变化 1
可比较记录变化：新增 4，删除 4，修改 3
【字段变化】customers（行数：2 → 2）
  + 字段 city：TEXT，非空
  - 字段 email：TEXT，非空
```

打开生成的 `diff.html` 后，点击每条记录的摘要即可展开逐列的变化前后值；报告文件不依赖在线服务。

如果已安装命令行工具，也可以运行：

```bash
sqlite-scout diff examples/snapshot_diff/before.db examples/snapshot_diff/after.db --html diff.html
```

只看指定表，或为无主键的表指定关联键：

```bash
python -m sqlite_scout.snapshot_diff before.db after.db --table events --key events=event_id --html diff.html
```

终端会显示变化摘要和报告位置；`diff.html` 不需要网络服务或浏览器扩展，直接用浏览器打开即可。整个过程不会修改输入数据库。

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

## 保存常用参数查询

查询笔记适合重复运行的只读 SQL。在网页导航的“查询笔记”中可以创建、编辑、复制和删除查询，并保存名称、SQL 与命名参数的中文说明。参数使用 SQLite 的 `:参数名` 写法，网页会为每个参数生成输入项，并将输入值作为绑定参数传给 SQLite。参数值不会拼接进 SQL 文本。

生成并打开客户订单示例数据库：

```bash
python examples/query_notebook/create_demo.py
sqlite-scout open examples/query_notebook/orders.sqlite
```

打开网页导航中的“查询笔记”（`/query-notebook/`），新建“客户日期范围内的订单”，粘贴 [客户订单 SQL 示例](examples/query_notebook/customer_orders.sql)，并为 `customer_id`、`start_date`、`end_date` 分别填写客户编号、起始日期和截止日期的中文说明。将日期设为 `2025-03-01` 至 `2025-04-30`，客户编号 `101` 会返回林晓的 3 笔订单（5001、5002、5003）；改为 `102` 会返回周宁的 2 笔订单（5004、5005）。日期使用统一的 `YYYY-MM-DD` 格式，按 SQLite 文本顺序比较。关闭网页服务并重新运行 `sqlite-scout open` 后，这条查询仍会保留；网页结果支持分页、复制 SQL 和下载完整 CSV。

查询笔记保存在 SQLite Scout 自己的本地数据中，不会写入示例数据库或正在查看的数据库。默认位置为用户数据目录；也可通过 `SQLITE_SCOUT_DATA_DIR` 指定存储目录。CLI 与网页共享查询定义和只读参数化执行实现。CLI 支持创建、编辑、复制、删除、列出和运行已保存查询；创建和编辑时可以重复使用 `--description 参数名=中文说明` 保存参数说明：

```bash
sqlite-scout query-notebook create --name "客户订单" \
  --sql "SELECT order_id FROM orders WHERE customer_id = :customer_id" \
  --description customer_id=客户编号
sqlite-scout query-notebook edit "客户订单" --name "客户订单（已调整）" \
  --sql "SELECT order_id FROM orders WHERE customer_id = :customer_id ORDER BY order_id" \
  --description customer_id=客户编号
sqlite-scout query-notebook copy QUERY_ID
sqlite-scout query-notebook delete QUERY_ID
sqlite-scout query-notebook list
sqlite-scout query-notebook run examples/query_notebook/orders.sqlite QUERY_ID \
  --param customer_id=102 \
  --param start_date=2025-03-01 \
  --param end_date=2025-03-31 \
  --csv /tmp/zhou-orders.csv
```

将 `QUERY_ID` 替换为列表中显示的查询 ID。查询笔记保存在本机应用数据目录，可通过 `SQLITE_SCOUT_DATA_DIR` 指定该目录。参数绑定与网页使用同一只读查询实现；不指定 `--csv` 时终端最多显示 1000 行，指定后会导出全部结果。

查看所有参数：

```bash
sqlite-scout --help
sqlite-scout open --help
sqlite-scout query --help
sqlite-scout query-notebook --help
sqlite-scout query-notebook create --help
sqlite-scout query-notebook edit --help
sqlite-scout query-notebook copy --help
sqlite-scout query-notebook delete --help
sqlite-scout query-notebook run --help
sqlite-scout profile --help
sqlite-scout diff --help
```

## 从源码验证

仓库带有精简的真实冒烟脚本。安装项目后，可运行以下命令检查核心网页功能与 CLI：

```bash
python scripts/smoke_sqlite_scout.py
python scripts/smoke_query_notebook.py
```

查询笔记冒烟会启动真实本地网页服务，通过网页 API 保存并重开查询，再调用已安装的 CLI 运行同一查询；它会比较网页与 CLI 的 CSV，并检查源数据库未变化。若已安装 Playwright 和 Chromium，也可运行 `python scripts/smoke_query_notebook_browser.py`，用真实浏览器操作查询编辑、复制、分页和下载。项目的 GitHub Actions 会执行安装、编译检查、通用网页冒烟、查询笔记冒烟和字段分析检查。

真实浏览器展开修改记录、切换差异筛选并下载 CSV 的验收记录见 [快照差异浏览器验收记录](docs/snapshot-diff-browser-acceptance.md)。

## 开发约定

运行时只需要 Python 标准库和项目声明的轻量网页依赖。示例数据库与临时文件均可删除后重新生成；源码仓库不提交虚拟环境、构建产物或用户数据库。
