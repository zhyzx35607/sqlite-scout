# SQLite Scout

SQLite Scout 是一个在本机运行的 SQLite 浏览、查询、记录编辑与导出工具。安装后执行一条命令即可打开中文网页：通过可交互的结构图了解表、字段、索引和外键关系，再从图中进入表数据或 SQL 编辑器。也可像电子表格一样筛选数据、分析字段分布、运行只读 SQL、将结果绘成图表或导出为 CSV、JSON、Markdown 和可离线搜索的 HTML 数据页；`diff-data`（兼容别名 `table-data-diff`）可只读比较两份数据库中的同名表，并将数据差异导出为 CSV、Markdown 或支持类别筛选和比较键搜索的单文件离线 HTML 报告。普通浏览和查询使用 SQLite 只读连接，记录编辑仅在用户确认后写入。程序不需要账号、云服务或模型密钥。

## 安装与第一次运行

安装好 `uv` 后，在仓库根目录执行以下命令。虚拟环境会创建在临时目录中。

```bash
uv venv "${TMPDIR:-/tmp}/sqlite-scout-venv"
source "${TMPDIR:-/tmp}/sqlite-scout-venv/bin/activate"
uv pip install .
```

安装完成后打开订单示例：

```bash
sqlite-scout demo
```

`demo` 会在 `examples/shop.sqlite` 创建（或复用）示例数据库并打开本地网页。浏览器地址通常是 `http://127.0.0.1:8765`。示例包含客户、商品、订单和订单明细，可以直接点击页面中的查询样例。按终端提示使用 `Ctrl+C` 退出服务。

### 安装后用命令行查询并导出 CSV

完成上面的安装并保持虚拟环境已激活后，在项目根目录执行以下命令。示例会生成独立的临时目录，再从源码目录外调用已安装的 `sqlite-scout`，使用带中文和空格的数据库及 CSV 路径。`TMPDIR` 应位于源码目录之外，未设置时使用 `/tmp`；括号中的目录切换不会改变当前终端的工作目录。

```bash
demo_dir="$(mktemp -d "${TMPDIR:-/tmp}/sqlite-scout 初次使用.XXXXXX")"
python3 examples/query_notebook/create_demo.py --output "$demo_dir/订单 示例.sqlite"
(
  cd "$demo_dir" || exit
  query_sql="SELECT order_id, customer_id, total_amount FROM orders ORDER BY order_id"
  sqlite-scout query "订单 示例.sqlite" "$query_sql"
  sqlite-scout query "订单 示例.sqlite" "$query_sql" --csv "订单 结果.csv"
)
printf 'CSV 保存位置：%s\n' "$demo_dir/订单 结果.csv"
```

`--csv` 是 `--export` 的兼容别名；CSV 默认带列名表头。CSV 中 SQL `NULL` 与空字符串都会写成空单元格，无法仅凭 CSV 区分；需要保留此区别时请导出 JSON（SQL `NULL` 写为 `null`）。

## 打开自己的数据库

```bash
sqlite-scout open /path/to/your.sqlite
```

网页提供以下功能：

- 按名称搜索表和视图，查看字段名、类型、是否为空及主键；
- 直接选择表分页浏览真实数据，按字段排序并搜索关键词；
- 从“表数据差异”选择两份数据库中的表，以单列或组合键比较新增、删除及字段修改，筛选差异类型并导出 CSV；
- 按字段筛选空值或指定值，并将当前筛选结果导出为 CSV；
- 在表详情中按等于、包含、数值范围、日期文本范围及空值筛选记录，多个条件取交集；
- 在表详情页选择单个字段查看精确分布，并下载包含整张表空值比例、唯一值、数值范围和文本常见值的字段概览 CSV；
- 选择结果列、排序和分页，查看带参数的实际 SQL，并将全部匹配记录导出为 CSV；
- 在记录详情中打开外键指向的记录，也可查看引用当前记录的记录；
- 对具有唯一定位键的记录进入编辑模式，修改文本、数字、空值或布尔值，先查看字段级前后值，再确认写入并查看更新后的记录与受影响行数；
- 在记录详情中预览字段修改，查看前后差异并生成可复制的 `UPDATE`、`INSERT` 或 `DELETE` SQL；
- 在“结构图”中缩放、按表名搜索，查看字段、主键、索引与外键关系；没有显式外键的表也完整展示，可直接打开表数据或 SQL 编辑器，并导出 SVG、HTML；
- 在 SQL 编辑器中执行只读查询，查看执行耗时、分页结果和查询历史；点击“查看查询计划”可按父子关系浏览 SQLite 实际返回的步骤、查看全表扫描和索引使用，并展开原始计划文本；也可收藏带中文名称与备注的常用 SQL，或保存可填写命名参数的查询，稍后再次执行；
- 从表名与字段生成基础查询，定位 SQL 错误，将完整查询结果导出为 CSV、JSON、Markdown，或选择要分享的列生成单文件离线 HTML 数据页；
- 从当前查询结果选择横轴、纵轴和聚合方式，预览柱状图、折线图或散点图，并下载 PNG 图片；
- 在“查询笔记”中创建、编辑、复制和删除具名 SQL 查询，保存命名参数的中文说明，再次打开时填写参数即可运行并下载结果；
- 普通浏览、分析和查询使用只读连接；只有确认记录编辑时才会执行写入。

无需编写 SQL：打开数据库后，在左侧选择表即可逐页查看数据。在排序字段下拉框选择字段和顺序，在关键词框输入内容搜索整张表；需要缩小结果时，选择字段并设置空值或指定值条件，再下载当前筛选结果的 CSV。

服务只监听本机。终端显示地址和退出方式；关闭终端中的进程即可停止网页。

## 直接浏览与筛选订单

生成订单筛选示例数据库并打开：

```bash
python examples/row_filter/create_demo.py
sqlite-scout open examples/row_filter/orders.db
```

如果只是临时查看数据，在表列表中选择 `orders` 即可直接浏览记录，无需编写 SQL。表格支持分页、按字段排序和关键词搜索；选择字段后可筛选空值或指定值，并下载当前筛选结果的 CSV。

在表详情中也可以组合条件：选择 `customer_name`，比较方式选“包含”并输入 `林`；再为 `amount` 添加 `200` 到 `600` 的范围条件，为 `remark` 添加“为空”条件。多个条件取交集。结果可以选择展示列、按字段升序或降序，并逐页浏览。面板会显示查询 SQL 和绑定参数，下载 CSV 时会导出所有匹配记录，不受当前页限制。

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

## 保存与恢复常用表格视图

在数据表页面设置筛选条件和关键词，在“排序字段”“顺序”中选择排序方式，并在“展示列”中勾选字段、使用字段旁的上移和下移按钮调整列顺序。点击“保存当前视图”并输入名称，即可把当前表格浏览方式加入左侧“常用视图”列表。列表会显示视图名称、所属数据表及筛选摘要。

用订单示例创建两个不同的常用视图：

```bash
python examples/row_filter/create_demo.py
sqlite-scout open examples/row_filter/orders.db
```

在网页中选择 `orders` 表，添加“客户名称包含 `林`”“金额范围 `200` 到 `600`”和“备注为空”三个条件，按 `amount` 降序排序，选择需要显示的列并调整列顺序。点击“保存当前视图”，输入名称“林姓高金额订单”。然后将筛选条件改为 `status` 等于“待付款”，调整排序和展示列后再次保存，名称可用“待付款订单”。

重新打开数据库后，左侧“常用视图”会列出该数据库的视图及其表名和筛选摘要。点击视图名称即可切换到对应数据表并恢复筛选条件、关键词、排序、可见列及其顺序；页面会标明当前使用的视图。使用“重命名”可修改名称，使用“删除”可移除视图。视图按数据库文件分别保存在 SQLite Scout 的本地应用数据中，不会写入源数据库。重启服务后再次打开同一个 `orders.db`，两个视图仍可一键恢复；打开其他数据库时，列表会显示该数据库自己的视图。

真实 SQLite 与本地网页服务的保存视图验收结果见[保存视图验收记录](docs/saved-views-acceptance.md)。

## 字段分布与数据质量

`profile` 可查看表行数及各字段的声明类型、SQLite 亲和类型、实际存储类型、空值数量与比例、唯一值数量、数值最小值和最大值，以及出现频率最高的 10 个文本值。空值比例按表总行数计算，唯一值数量不计 `NULL`；唯一值和文本频次均按 `BINARY` 排序规则比较，因此声明为 `NOCASE` 的文本字段中 `A` 与 `a` 仍分别统计。数值范围只统计实际存储为整数或实数的值，文本常见值只统计实际存储为文本的值（包括空字符串）。命令行支持导出 CSV；本地网页的表详情页也提供“字段分析”入口，可选择单个字段查看统计，并下载包含整张表字段概览的 CSV。整个分析以只读方式访问数据库。

仓库已附带 `examples/data_profile/orders.sqlite` 示例数据库，包含整数、实数、文本、重复值和空值。查看 `orders` 表并导出 CSV：

```bash
sqlite-scout profile examples/data_profile/orders.sqlite --table orders
sqlite-scout profile examples/data_profile/orders.sqlite --table orders --csv "${TMPDIR:-/tmp}/orders-profile.csv"
```

需要查看指定字段的非空数、空值数、空值比例、非空唯一值数和常见值出现次数时，可用 `column-profile`。每次都必须指定一个 `--table` 和一个 `--column`，仅分析单个表的单个字段；命令以只读方式精确统计该字段在表的全部行，不会抽样。下面先生成一份临时示例数据库，再查看 `orders` 表的 `region` 字段，并最多显示 10 个常见值：

```bash
demo_dir="$(mktemp -d "${TMPDIR:-/tmp}/sqlite-scout-column-profile.XXXXXX")"
trap 'rm -rf "$demo_dir"' EXIT
database="$demo_dir/orders.sqlite"
python3 examples/data_profile/create_demo.py --output "$database"
sqlite-scout column-profile "$database" --table orders --column region --top 10
```

示例表有 8 行；`region` 字段会显示 7 个非空值、1 个 `NULL`、12.50% 的空值比例和 3 个非空唯一值。常见值同时显示出现次数：华东 4 次、华南 2 次、华北 1 次。`--top 10` 是最多显示 10 种常见值；示例中只有 3 种非空值，因此会全部显示。

空值只指 SQL `NULL`，空值比例为该列的 `NULL` 数除以表总行数；空表的空值比例显示为 `0.00%`。空字符串 `''` 和数值 `0` 都计入非空数，不会与 `NULL` 合并。常见值排除 `NULL`，并区分 SQLite 存储类型，因此整数 `0`、实数 `0.0` 和文本 `'0'` 分别统计；文本按 `BINARY` 比较，`A` 与 `a` 也分别统计。

`--top N` 必须是正整数，默认显示 10 个常见值，按出现次数降序排列；次数相同时先按 SQLite 存储类型名、再按值升序排列，文本使用 `BINARY` 排序规则。它只限制展示数量，不会限制参与统计的行数，也不会减少完整分组的计算范围。大表扫描与分组可能耗时较长；每次选择一个 `--column`，可避免额外统计不需要的字段。

如果想单独查看某字段各个值的出现行数及其占整张表的比例，可使用 `value-counts`。命令语法为 `sqlite-scout value-counts DATABASE --table TABLE --column COLUMN --top N`；下面生成独立的合成示例数据库，并统计其中的商品类别：

```bash
demo_dir="$(mktemp -d "${TMPDIR:-/tmp}/sqlite-scout-value-counts.XXXXXX")"
trap 'rm -rf "$demo_dir"' EXIT
database="$demo_dir/value counts.sqlite"
python3 examples/value_counts/create_demo.py --output "$database"
sqlite-scout value-counts "$database" --table '商品 销售' --column '商品 类别' --top 5
```

每个值显示出现行数及其占表总行数的比例，分母始终是整张表的行数，而不是已展示行数。SQL `NULL`、空字符串 `''` 和其他文本值分别统计；例如示例会把 `NULL` 显示为“SQL NULL”，把空字符串显示为 `''`。`--top N` 限制展示的值组数，未展示组中的行数会汇总为“剩余未展示行数”；示例展示 5 个值组，合计覆盖 10 条记录，并报告剩余 1 条记录。空表会显示 0 行，并将比例按 `0.00%` 展示。命令在本机以只读方式统计，不修改源数据库，也不需要创建索引或上传数据。

先在已激活的 Python 环境中安装项目和 Playwright。冒烟脚本会运行 `column-profile` CLI、启动本地 HTTP 服务，并用真实 Chromium 检查网页交互、统计结果和源数据库只读保护；同时覆盖混合类型、排序截断、空表及参数错误。没有可用的 Playwright Chromium 时，先安装浏览器：

```bash
python -m pip install . playwright
# 仅当当前环境没有可用的 Playwright Chromium 时执行：
python -m playwright install chromium
python scripts/smoke_column_profile.py
```

如果当前环境已有 Playwright Chromium，可跳过带注释的浏览器安装命令。默认的脱敏日志和截图保存在 `docs/column-profile-smoke/`：包括 `summary.json`、`cli-output.txt`，以及混合值、排序和空表场景的三张 PNG 截图。可用 `--artifacts` 指定其他证据目录，例如 `python scripts/smoke_column_profile.py --artifacts "${TMPDIR:-/tmp}/column-profile-evidence"`。脚本会清理其自行创建的临时数据库和应用数据；证据文件会保留在所选目录，重复运行时会替换脚本生成的同名证据文件。

也可以在网页中查看字段概览：

```bash
sqlite-scout open examples/data_profile/orders.sqlite
```

打开 `orders` 表详情后选择“字段分析”，选定字段并运行分析，可查看统计；常见值数量默认显示 10 项。CSV 导出沿用 `profile` 的整张表字段概览，不受所选字段或常见值数量影响。安装项目后，仓库提供的真实命令冒烟脚本会运行 CLI、启动本地网页，并核对字段统计、CSV 导出和源数据库未被修改：

```bash
python examples/data_profile/smoke.py
```

### 检查重复值

网页中的“字段分析”用于查看字段总体统计；要检查指定字段的重复值并查看对应记录样例，请使用 CLI 的 `duplicate-values` 命令：

命令行示例：

```bash
sqlite-scout duplicate-values examples/data_profile/orders.sqlite --table orders --column region
sqlite-scout duplicate-values examples/data_profile/orders.sqlite --table orders --column region \
  --sample-limit 10 --csv "${TMPDIR:-/tmp}/duplicate-regions.csv"
```

结果会列出每个重复值的出现次数和记录样例；默认每组最多显示 5 条样例，可用 `--sample-limit` 调整。`--field` 是 `--column` 的兼容别名。空表会显示“表为空，没有重复值。”，非空但没有重复值时会显示“没有重复值。”。CSV 包含重复值、出现次数及 JSON 格式的记录样例。命令使用只读连接，不会修改源数据库，也不会允许 CSV 覆盖源数据库。

比较遵循 SQLite `BINARY` 文本比较规则，所以 `A` 与 `a` 分开计数；重复的 `NULL` 也作为一个重复值组返回。空字符串作为普通值参与比较。

### 使用 `duplicates` 检查重复记录

`duplicates` 按一个或多个字段组成的键分组，输出重复键、出现次数和每个重复组的全部原始行。文本分组遵循各字段声明的 SQLite collation，默认的 `BINARY` 区分大小写，声明 `COLLATE NOCASE` 的字段按 SQLite `NOCASE` 规则比较。多个 `NULL` 归入同一组，空字符串作为普通文本值参与比较。

仓库提供可重复生成的六行中文订单示例。完成上文的 `uv` 安装并保持虚拟环境激活后，在仓库根目录复制执行下面的命令。

```bash
demo_dir="$(mktemp -d "${TMPDIR:-/tmp}/sqlite-scout-duplicate-orders.XXXXXX")"
trap 'rm -rf "$demo_dir"' EXIT
database="$demo_dir/orders.sqlite"
python3 examples/duplicate_rows/create_demo.py --output "$database"

sqlite-scout duplicates "$database" \
  --table orders \
  --field '客户 姓名' \
  --field '收货 地址' \
  --field '商品 名称' \
  --csv "$demo_dir/duplicate-orders.csv"
printf 'CSV 保存位置：%s\n' "$demo_dir/duplicate-orders.csv"
```

示例会找到两个重复组。林晓的无线耳机订单有 3 条，订单编号为 1001、1002、1003。周宁的家用咖啡机订单有 2 条，订单编号为 1004、1005。订单 1006 是独立记录。两个重复组共涉及 5 条原始记录，每组结果都包含完整行和主键“订单 编号”，可据此回到原表复核。

`--field` 可以重复指定，`--column` 是兼容别名，两个选项可以混用。命令使用只读连接，CSV 写入单独的文件，源数据库保持原样。生成脚本和字段带空格的示例数据库说明见 [examples/duplicate_rows/README.md](examples/duplicate_rows/README.md)。

### 使用 `duplicate-records` 检查重复记录

`duplicate-records` 保留原有的 `BINARY` 分组规则，按一个或多个字段组成的键分组，输出重复键、出现次数和每个重复组的全部原始行。下面的示例假设已经按上文安装项目并激活虚拟环境，复制整段命令即可在临时目录创建联系人数据库、运行命令并导出 CSV。

```bash
demo_dir="$(mktemp -d "${TMPDIR:-/tmp}/sqlite-scout-duplicate-records.XXXXXX")"
database="$demo_dir/contacts.sqlite"
python3 - "$database" <<'PY'
import sqlite3
import sys

with sqlite3.connect(sys.argv[1]) as connection:
    connection.execute(
        "CREATE TABLE contacts (id INTEGER PRIMARY KEY, name TEXT, email TEXT, region TEXT)"
    )
    connection.executemany(
        "INSERT INTO contacts VALUES (?, ?, ?, ?)",
        [
            (1, "林晓", "lin@example.test", "上海"),
            (2, "林明", "lin@example.test", "上海"),
            (3, "林华", "LIN@example.test", "上海"),
            (4, "周宁", None, "杭州"),
            (5, "周平", None, "杭州"),
        ],
    )
PY

sqlite-scout duplicate-records "$database" \
  --table contacts \
  --field email \
  --field region \
  --csv "$demo_dir/duplicate-records.csv"
printf 'CSV 保存位置：%s\n' "$demo_dir/duplicate-records.csv"
```

这个样例会找到两组重复记录：`lin@example.test` 与 `上海` 的组合，以及 `NULL` 与 `杭州` 的组合，共 4 条原始记录。`--field` 可重复指定分组字段；`--column` 是兼容别名，也可重复使用，两个选项可以混用。

文本分组显式使用 SQLite `BINARY` 规则，即使字段声明了 `COLLATE NOCASE`，大小写不同的文本仍分属不同组。因此 `LIN@example.test` 不会并入 `lin@example.test` 组。分组键中的多个 `NULL` 会归入同一组，CSV 的 JSON 键值中写为 `null`；空字符串 `''` 则作为普通文本值与 `NULL` 分开比较。

命令会返回重复组内的全部原始行。表声明了主键时，每行会附带非空主键列和值，复合主键会附带所有主键列；样例中的 `id` 可用于回到原表定位记录。没有显式主键，或声明的主键值中有 `NULL` 时，结果会提供定位说明，不会用 SQLite 隐式 `rowid` 伪造行 ID。CSV 的列为表名、重复键、出现次数和 JSON 格式的完整组内原始行。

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

SQLite Scout 使用数据库中声明的外键展示关联入口。浏览表格时，点击外键单元格即可打开对应记录；单列和复合外键都受支持。记录详情会分别列出本记录引用的目标记录，以及引用本记录的表和匹配记录数。点击任一关系入口可打开按外键映射筛选的关联记录表，再打开其中一行即可继续浏览。返回后，原表格的筛选条件、排序、页码和位置会恢复。

外键中任一字段为空时，表格中的该单元格不提供关联入口，记录详情中的相应关系显示 0 条记录。外键值非空但目标记录不存在时，仍可打开关联列表，页面显示“没有匹配的关联记录”。没有其他记录引用当前记录时，反向关系也会显示 0 条记录。关联列表可以分页，并可展开查看实际查询条件。整个浏览过程使用只读数据库连接；只有另外进入记录编辑并确认，才会写入数据库。

数据库没有声明外键时，记录详情会明确提示没有已发现的关联关系；不会根据相同或相似的字段名自动推测。需要浏览未声明的关系时，可在“手动配置关联”中选择另一张表，再逐组指定当前记录字段与关联表字段的对应关系；复合字段映射也可以保存。页面会标记关系来自“数据库外键”还是“本机手动配置”。手动配置保存在数据库旁的独立 `<数据库文件名>.sqlite-scout.json` 文件中，源数据库仍以只读方式打开。

### 从命令行查看关联记录

`related` 命令按记录主键或 `rowid` 定位记录，并在终端查看本记录引用的记录及引用它的记录。命令只读取数据库中声明的外键，不会仅凭字段名相同或相似推测关系，也不会读取网页的本机手动关联配置。每个关系默认最多显示 20 条记录，超过时仍显示完整总数并标明截断。查询通过只读连接执行。

下面用生成器创建一份纯合成、无真实客户信息的 SQLite 示例库，然后查看订单 5001：

```bash
related_demo_dir="$(mktemp -d "${TMPDIR:-/tmp}/sqlite-scout-related-records.XXXXXX")"
python3 examples/related_records/create_demo.py --output "$related_demo_dir/related.sqlite"
sqlite-scout related "$related_demo_dir/related.sqlite" orders --key '{"order_id":5001}'
```

`--key` 必须是 JSON 对象，并且必须提供完整主键。首次查询会列出可发现的关系 ID；本例中 `orders` 的 `out:0` 指向客户，`in:order_items:0` 表示明细反向引用订单。可将关系 ID 传给 `--relation`，再用 `--page` 和 `--page-size` 选择页码与每页行数。以下是查看正向客户关系和第 2 页反向明细的完整命令：

```bash
sqlite-scout related "$related_demo_dir/related.sqlite" orders \
  --key '{"order_id":5001}' --relation out:0 --page 1 --page-size 20
sqlite-scout related "$related_demo_dir/related.sqlite" orders \
  --key '{"order_id":5001}' --relation in:order_items:0 --page 2 --page-size 1
```

复合主键需要提供全部字段；例如查看示例库中的客户 101。该表的反向订单关系 ID 为 `in:orders:0`：

```bash
sqlite-scout related "$related_demo_dir/related.sqlite" customers \
  --key '{"customer_id":101,"region":"华东"}'
```

示例订单 5001 通过复合外键引用客户 101（华东），并被两条 `order_items` 记录引用。输出会列出记录字段、关联方向、关系 ID、字段映射、关联总数和结果行。从 `customers` 查看反向订单关系也可以使用以下命令：

```bash
sqlite-scout related "$related_demo_dir/related.sqlite" customers \
  --key '{"customer_id":101,"region":"华东"}' --relation in:orders:0 --page 1 --page-size 50
```

`--page` 和 `--page-size` 只能与 `--relation` 一起使用；每页行数范围为 1 到 100，默认 20。没有主键的普通 rowid 表可用 `--key '{"__rowid__":1}'` 定位；`WITHOUT ROWID` 表必须有主键。外键任一字段为 `NULL` 或没有匹配目标时，对应关系会显示 0 条记录；选择无匹配记录的关系时，会明确提示没有匹配的关联记录。若表没有数据库外键，CLI 会显示“没有已声明的数据库外键关联”。

可运行专用 smoke 脚本验证单列和复合外键、正反向关联、空外键、悬空外键、无外键表以及只读行为：

```bash
python scripts/smoke_sqlite_related_records.py
```

在仓库根目录生成临时的客户、订单和订单明细示例数据库，再打开网页；需先按前文安装项目：

```bash
demo_root="$(mktemp -d "${TMPDIR:-/tmp}/sqlite-scout-related-demo.XXXXXX")"
python3 examples/related_rows/create_demo.py --output "$demo_root/shop.db"
sqlite-scout open "$demo_root/shop.db"
```

示例库包含客户、订单、订单明细和未声明外键的旧系统订单。`orders` 使用指向 `customers` 复合主键的复合外键。订单 5001 关联客户林晓（客户编号 101、上海）和 2 条明细；该客户共有 2 条订单，分别是 5001 和 5002。完整往返流程如下：

1. 在表列表选择 `orders`，找到订单 5001，点击该行的“查看”打开订单详情。可先设置表格筛选与排序，随后检查返回时是否恢复。
2. 在“关联记录”中打开“当前记录引用”的 `customers` 关系，关联列表中会定位到客户 101、林晓（上海）。点击该行“查看”进入客户详情；映射会显示 `customer_id → customer_id` 和 `customer_region → region`。
3. 在客户详情中打开“引用当前记录”的 `orders` 关系，确认列表包含订单 5001 和 5002。也可以点其中一行的“查看”进入订单详情，再点“返回关联记录列表”回到这份订单列表。
4. 从这份订单列表点击“返回记录详情”回到客户详情，再点“返回关联记录列表”回到客户列表，最后点“返回记录详情”回到最初的订单 5001。
5. 打开订单 5001 中“引用当前记录”的 `order_items` 关系，确认两条明细为轻量帆布包和木纹保温杯。逐层返回订单详情，再点“返回表数据”，检查原表格的筛选、排序和页码仍然保留。

订单 5998 用于检查空外键；订单 5999 用于检查外键值没有对应客户时的空关联。成都客户用于检查没有引用记录时数量为 0。`legacy_orders` 用于检查无声明外键时的提示；即使它的字段名与客户表相似，也不会自动出现猜测出来的关系。

生成器帮助使用简体中文。退出服务后，可在同一终端重新生成临时演示库；注意 `--output` 会覆盖指定路径的已有数据库，请勿指向自己的数据库：

```bash
python3 examples/related_rows/create_demo.py --help
python3 examples/related_rows/create_demo.py --output "$demo_root/shop.db"
```

手动指定旧系统订单关系后，关闭并重新启动网页，配置仍会保留；使用上述临时路径时，手动配置文件也位于同一临时目录。历史页面操作与浏览器验收记录见 [外键及手动关联浏览验收](docs/related-rows-browser-acceptance.md)。关联记录导航的自动检查入口见[从源码验证](#从源码验证)。

## 检查外键引用

网页导航用于查看关联记录；要批量检查数据库中已声明外键是否存在悬空引用，可运行正式 CLI 命令 `foreign-key-check`。下面的命令会在临时目录生成一份合成数据库，其中有有效关联、缺失的父记录、复合外键、部分为 `NULL` 的复合外键以及中文表名，然后执行只读检查：

```bash
demo_dir="$(mktemp -d "${TMPDIR:-/tmp}/sqlite-scout-foreign-key-check.XXXXXX")"
database="$demo_dir/orders.sqlite"
python3 examples/foreign_key_check/create_demo.py --output "$database"
sqlite-scout foreign-key-check "$database"
```

示例输出（路径会因临时目录而异；展示顺序可能随表名排序略有不同）：

```text
数据库：/tmp/sqlite-scout-foreign-key-check.ABC123/orders.sqlite
发现 2 条外键引用错误。
子表：orders；外键约束：1；引用错误：1
  外键编号：0；目标表：customers
    字段映射：子字段：customer_id → 父字段：customer_id
    子行 rowid：5002
    子行字段：{"order_id":5002,"customer_id":999,"order_note":"客户记录不存在"}
子表：人员分配；外键约束：1；引用错误：1
  外键编号：0；目标表：departments
    字段映射：子字段：region_code → 父字段：region_code；子字段：department_id → 父字段：department_id
    子行 rowid：9002
    子行字段：{"assignment_id":9002,"employee_name":"李宁","region_code":"east","department_id":99}
```

复合外键按整组字段检查；只有子表中整组外键值都非 `NULL`、且目标表找不到匹配组合时，才算悬空引用。任一组成字段为 `NULL` 时，SQLite 不要求该组引用目标记录，因此示例中的 `人员分配` 第 3 行不会报错。普通 rowid 表会显示 SQLite 提供的子行 `rowid` 和完整字段值；`WITHOUT ROWID` 表优先显示主键值。若表同时占用了 `rowid`、`_rowid_` 和 `oid` 名称，或无法可靠还原 `WITHOUT ROWID` 的违规行，命令会明确说明定位限制，不会猜测记录。

空数据库或没有声明外键时，命令会说明没有可检查的外键；已声明外键但表为空，或所有引用都有效时，会报告没有发现错误。检查仅读取数据库，不会修复、删除或写入记录；若需修复悬空引用，请先备份数据库，再自行决定修改方式。

## 在记录详情中直接编辑单条记录

打开数据库后，在表格中选择一条记录并进入“记录详情”。具备唯一定位字段的记录会提供编辑入口。进入编辑模式后，可修改文本、整数、小数、空值及布尔值；提交前页面会按字段列出原值和新值，便于逐项核对。确认后，SQLite Scout 会对当前数据库执行 `UPDATE`，提示实际受影响的记录数，并重新读取和显示已更新的真实记录。没有可唯一定位字段的记录不会显示此编辑入口。

可用内置订单示例试用：

```bash
sqlite-scout demo
```

在网页中打开 `customers` 表并进入一条客户记录的详情，选择编辑，将 `city` 改为“南京”，检查变更预览后确认。详情页会显示更新后的城市，并提示受影响记录数。修改会直接写入 `examples/shop.sqlite`，再次打开数据库仍可查到该值。

## 生成可复制的数据修改 SQL

记录详情提供字段修改预览。编辑字段后，页面会并排显示原值和预览值，并根据记录的真实主键生成 `UPDATE`；没有主键的表会使用 SQLite `rowid` 定位当前记录。预览新增记录时，可以从表结构生成 `INSERT` 模板；查看现有记录时，也可以生成对应的 `DELETE`。每种语句都可一键复制。

这些操作只在网页中生成 SQL，不会执行写入，也不会改变当前打开的数据库文件。复制语句后，请自行检查内容，再粘贴到你选择的 SQLite 工具中执行。下面用订单示例查看一条客户记录并预览城市字段修改：

```bash
sqlite-scout demo
```

在网页左侧打开 `customers` 表，点击一条记录进入“记录详情”，将 `city` 字段改为 `TEXT:南京` 并检查前后值与生成的 `UPDATE`。文本值使用 `TEXT:` 前缀；整数、小数可直接输入，或分别写成 `INTEGER:12`、`REAL:1.25`；输入 `NULL` 表示空值，二进制值可写成 `BLOB:` 加 Base64 内容。新增记录模板会以 `NULL` 填充可写字段，若字段有 `NOT NULL` 约束或其他必填要求，请先在模板中补上合适的值。

如果要手动执行，可在另一个终端中打开示例数据库：

```bash
sqlite3 examples/shop.sqlite
```

将复制的语句粘贴到 `sqlite3` 提示符中执行。新增记录时，在表详情中生成并复制 `INSERT` 模板；删除语句则从相应的记录详情生成。生成的语句以当前表结构和记录定位值为依据，执行前仍应核对目标数据库、主键条件和字段值。

## 一键查看数据库结构图

打开数据库后，点击网页导航中的“结构图”，即可浏览全部用户表、字段、主键、索引和数据库声明的外键关系。结构图保留没有显式外键的表，并标明独立表；不会根据字段名称猜测关系。即使整个数据库没有外键，也能通过结构图了解各表的字段和索引。

用内置的多表订单示例试用：

```bash
python examples/related_rows/create_demo.py
sqlite-scout open examples/related_rows/shop.db
```

在浏览器中打开 `http://127.0.0.1:8765/schema-diagram/`。搜索框按表名查找，缩放按钮可调整图的大小；点击表节点可查看字段详情和索引。选择 `orders` 后，点击“打开表数据”浏览订单，或点击 SQL 编辑器入口打开预填查询。示例中的 `legacy_orders` 没有声明外键，因此显示为独立表。网址追加 `?table=orders` 可在打开时直接选中订单表。

也可以用专用命令启动网页并直接打开结构图：

```bash
sqlite-scout schema-diagram examples/related_rows/shop.db --table orders
```

终端提示服务地址和退出方式；添加 `--no-browser` 可只启动服务，添加 `--port 8766` 可更换端口。

页面支持下载 SVG 和 HTML。也可以从 CLI 导出：

```bash
# 导出可缩放、搜索和查看字段的离线网页，并预先选中 orders。
sqlite-scout schema-diagram examples/related_rows/shop.db --html /tmp/shop-结构图.html --table orders

# 导出可嵌入文档的 SVG 矢量图。
sqlite-scout schema-diagram examples/related_rows/shop.db --svg /tmp/shop-结构图.svg

sqlite-scout schema-diagram --help
```

HTML 文件直接用浏览器打开即可离线搜索、缩放、查看字段和索引，并再次下载 SVG。导出的 HTML、SVG 中，表数据和 SQL 编辑器链接指向 `http://127.0.0.1:8765`，需要该端口正在运行同一数据库的网页服务；服务使用其他端口时，在 CLI 导出命令中添加相同的 `--port`，例如 `--port 8766`。导出使用只读连接，不会更改源数据库。原有 `diagram`、`关系图` 命令以及 `/relationship-diagram/` 地址继续可用。

本轮结构图的真实数据库和浏览器核对记录见[结构图浏览验收记录](docs/schema-diagram-acceptance.md)。早期关系图记录见[关系图浏览验收记录](docs/relationship-diagram-acceptance.md)。

## 生成可搜索的 SQLite 数据字典

`data-dictionary` 从现有 SQLite 文件读取数据结构，集中列出表、字段声明类型、主键、非空约束、默认值、索引和外键关系。命令行可以搜索表名或字段名并导出 Markdown；本地网页提供相同的搜索和 Markdown 下载功能，每个字段旁也可复制字段信息。数据库以只读方式打开。

用仓库中的多表示例生成字典：

```bash
python examples/related_rows/create_demo.py

# 在终端查看完整数据字典，或按表名、字段名筛选
sqlite-scout data-dictionary examples/related_rows/shop.db
sqlite-scout data-dictionary examples/related_rows/shop.db --search customer

# 导出完整 Markdown 字典；也可把 --markdown 的值设为 - 写入标准输出
sqlite-scout data-dictionary examples/related_rows/shop.db --markdown docs/database-schema.md
```

指定文件路径时，命令会打印 `已导出 SQLite 数据字典：<绝对路径>`，便于在脚本中确认生成位置。Markdown 按表分节，字段表包含名称、声明类型、主键/非空约束和默认值；其后列出索引名称、唯一性及字段，并在文末汇总表间外键关系。`--search` 可按表名或字段名过滤输出，和 `--markdown` 一起使用时会导出筛选后的字典；`--markdown -` 会把同样的内容写到标准输出。旧命令 `catalog` 和 `schema-catalog` 仍可使用，例如：

```bash
sqlite-scout catalog examples/related_rows/shop.db --search customer
sqlite-scout schema-catalog examples/related_rows/shop.db --markdown docs/database-schema.md
```

下面的示例可直接复制，使用临时目录创建一个真实数据库并导出结构说明：

```bash
schema_demo_dir="$(mktemp -d "${TMPDIR:-/tmp}/sqlite-scout-schema-reference.XXXXXX")"
python - "$schema_demo_dir/example.sqlite" <<'PY'
import sqlite3
import sys

with sqlite3.connect(sys.argv[1]) as connection:
    connection.executescript("""
        CREATE TABLE customers (customer_id INTEGER PRIMARY KEY, email TEXT NOT NULL);
        CREATE TABLE orders (
            order_id INTEGER PRIMARY KEY,
            customer_id INTEGER NOT NULL REFERENCES customers(customer_id),
            total NUMERIC NOT NULL DEFAULT 0
        );
        CREATE INDEX idx_orders_customer ON orders(customer_id);
    """)
PY
sqlite-scout data-dictionary "$schema_demo_dir/example.sqlite" \
  --markdown "$schema_demo_dir/schema-reference.md"
cat "$schema_demo_dir/schema-reference.md"
```

仓库还提供一条精简的真实端到端冒烟命令，会在 `$TMPDIR` 中创建临时数据库，调用正式 CLI，并核对表、字段类型、主键、外键、索引、输出路径及源库未被修改：

```bash
python scripts/smoke_schema_reference_export.py
```

需要在网页中搜索或复制字段信息时，打开数据库后从顶部导航选择“结构说明”（`/schema-catalog/`）。搜索框会按表名或字段名过滤；点击字段旁的复制按钮可复制该字段的名称、类型、主键、非空约束和默认值。点击“下载 Markdown”可保存完整字典，下载地址为 `/schema-catalog/markdown`。也可以启动本地网页浏览同一个示例：

```bash
sqlite-scout open examples/related_rows/shop.db
```

## 查看表结构并生成 Mermaid 关系图

`schema-map` 从已有 SQLite 文件列出全部用户表、字段名、声明类型、可空性、主键（PK）顺序、默认值、索引及外键映射，并生成 Mermaid 关系图。索引包含名称、唯一性和字段；外键包含来源字段、目标表与字段，以及删除、更新动作。命令只读取数据库声明的关系，不会根据字段名猜测外键，也不会读取或导出表内记录。旧命令 `schema-report` 仍可用，与 `schema-map` 完全兼容。

先按[安装与第一次运行](#安装与第一次运行)执行 `python -m pip install .`。下面整段命令可直接复制：它在 `$TMPDIR`（未设置时使用 `/tmp`）中新建独立目录，创建一个包含两张表、索引和外键的真实 SQLite 演示库，再通过正式 CLI 生成报告。创建演示库是示例准备步骤；之后的报告命令只读源库，不会插入记录或修改结构。

```bash
schema_map_dir="$(mktemp -d "${TMPDIR:-/tmp}/sqlite-scout-schema-map.XXXXXX")"
python - "$schema_map_dir/shop.sqlite" <<'PY'
import sqlite3
import sys

with sqlite3.connect(sys.argv[1]) as connection:
    connection.executescript("""
        CREATE TABLE customers (
            customer_id INTEGER NOT NULL PRIMARY KEY,
            email TEXT NOT NULL
        );
        CREATE UNIQUE INDEX idx_customers_email ON customers(email);
        CREATE TABLE orders (
            order_id INTEGER NOT NULL PRIMARY KEY,
            customer_id INTEGER NOT NULL REFERENCES customers(customer_id)
                ON DELETE RESTRICT ON UPDATE CASCADE,
            total NUMERIC NOT NULL DEFAULT 0,
            note TEXT
        );
        CREATE INDEX idx_orders_customer ON orders(customer_id);
    """)
PY

# 默认将包含 Mermaid 代码块的 Markdown 报告写到标准输出。
sqlite-scout schema-map "$schema_map_dir/shop.sqlite"

# 在终端预览独立的 Mermaid 源码。
sqlite-scout schema-map "$schema_map_dir/shop.sqlite" --format mermaid -o -

# 保存完整 Markdown 报告和独立 Mermaid 文件。
sqlite-scout schema-map "$schema_map_dir/shop.sqlite" \
  --format markdown -o "$schema_map_dir/schema-map.md"
sqlite-scout schema-map "$schema_map_dir/shop.sqlite" \
  --format mermaid -o "$schema_map_dir/schema-map.mmd"
```

完整命令格式如下；`DATABASE` 替换为已有数据库路径，`PATH` 替换为报告文件路径：

```text
sqlite-scout schema-map DATABASE [--format markdown|mermaid] [-o PATH|-]
```

省略 `--format` 时使用 `markdown`；省略 `-o` 或指定 `-o -` 时输出正文到标准输出，方便管道或重定向。指定 `-o PATH` 时写入 UTF-8 文件，并提示报告的绝对路径。文件扩展名不会自动选择格式，生成 `.mmd` 时请显式指定 `--format mermaid`。

Markdown 报告中 `orders` 的字段信息如下（节选）：

```markdown
## 表：orders

### 字段

| 名称 | 类型 | 约束 | 默认值 |
| --- | --- | --- | --- |
| order_id | INTEGER | 主键（第 1 列）、非空 | — |
| customer_id | INTEGER | 非空 | — |
| total | NUMERIC | 非空 | 0 |
| note | TEXT | 可空 | — |
```

后续索引节会列出 `idx_orders_customer`，外键节会列出 `orders.customer_id → customers.customer_id`。完整 Markdown 报告还包含 `mermaid` 围栏代码块；独立 `.mmd` 文件则是以 `erDiagram` 开头的纯 Mermaid 文本，不带 Markdown 围栏。没有用户表的有效空库会明确提示空库；没有显式外键时仍列出所有表、字段和索引，并提示无外键关系，不会猜测或补建关系。

字段名和声明类型使用 Mermaid 兼容的 ASCII 标识。发生转换时，图中显示 `原字段名（原类型）` 形式的属性注释。以 `%%` 开头的 JSON 注释精确保留原始表名、字段名、声明类型和复合外键的列映射。外键连线只表示 SQLite 声明的引用关系，记录数量和关系基数以实际数据及约束为准。已在 Mermaid 11.12.2 和 11.17.2 中验证渲染。

### 在本地网页查看和下载

网页启动沿用现有的 `open` 命令。保持上面的终端变量后执行：

```bash
sqlite-scout open "$schema_map_dir/shop.sqlite" \
  --host 127.0.0.1 --port 8765 --no-browser
```

浏览器打开 `http://127.0.0.1:8765/schema-catalog/`，或从顶部导航进入“结构说明”，即可查看报告、搜索表名或字段名、复制字段信息与 Mermaid 源码。点击“下载 Markdown”从 `/schema-catalog/markdown` 下载 `.md` 报告；点击“下载 Mermaid”从 `/schema-catalog/mermaid` 下载 `.mmd` 文件。网页展示和复制 Mermaid 源码，不提供在线渲染，也不需要外部渲染服务。`--no-browser` 表示不自动打开浏览器，省略后会自动打开；端口被占用时改为 `--port 8766`，并把访问地址中的端口同步改为 `8766`。按 `Ctrl+C` 停止服务。

### 异常处理与验证

- **找不到数据库文件**：核对路径与文件名，路径含空格时使用引号，再指定真实存在的 SQLite 文件重新执行；报告命令不会为错误路径创建空数据库。
- **文件损坏或不是 SQLite 数据库**：根据只读打开失败提示检查所选文件，换用有效数据库或从备份恢复后重试；报告命令不会修复、重建或改写损坏文件。
- **拒绝覆盖源数据库**：`-o` 不能指向源库本身，也不能指向源库的符号链接或硬链接。将输出改为另一个 `.md` 或 `.mmd` 路径后重试，不要删除源数据库来绕过保护。

从源码验证真实 CLI、网页下载和源库只读保护：

```bash
python scripts/smoke_sqlite_schema_mermaid.py
python scripts/smoke_schema_report.py
python -m pytest
```

## 比较两个 SQLite 数据库的表结构

`schema-compare` 并排比较两个 SQLite 文件中的表、字段、声明类型和索引，明确列出新增、删除及定义变化。字段差异会显示声明类型、非空约束、默认值、主键属性、生成列表达式和字段顺序；显式索引差异会显示唯一性、字段、排序规则及索引定义。命令默认比较全部表，也可重复使用 `--table 表名` 只核对指定表（表只存在于一侧时仍会显示新增或删除）。命令默认在终端显示报告，也可以将同一份比较结果导出为 CSV、Markdown 或可离线打开的 HTML 报告。比较只读取结构元数据，不读取业务行，也不会修改源数据库；它不推测字段重命名，不生成未经验证的迁移 SQL。结构相同时会显示“两个数据库的表结构一致。”。

先用示例脚本生成两份真实 SQLite 文件。`customers` 表包含字段和索引变更，`retired_notes` 表会被删除，`invoices` 表会被新增：

```bash
demo_dir="${TMPDIR:-/tmp}/sqlite-scout-schema-compare"
python examples/schema_compare/create_demo.py "$demo_dir"
```

CLI 可直接查看差异并导出报告：

```bash
sqlite-scout schema-compare "$demo_dir/before.sqlite" "$demo_dir/after.sqlite"
sqlite-scout schema-compare "$demo_dir/before.sqlite" "$demo_dir/after.sqlite" \
  --csv "$demo_dir/schema-diff.csv" --html "$demo_dir/schema-diff.html" \
  --markdown "$demo_dir/schema-diff.md"
sqlite-scout schema-compare "$demo_dir/before.sqlite" "$demo_dir/after.sqlite" \
  --table customers --table invoices --markdown "$demo_dir/selected-schema-diff.md"
cat "$demo_dir/schema-diff.md"
```

第一条比较命令会在终端列出全部差异；第二条把报告写入文件，第三条只核对 `customers` 和 `invoices` 两张表。最后一条将 Markdown 报告打印到终端，也可以用常见 Markdown 阅读器打开该文件。

第一条命令的终端输出示例（为便于阅读，数据库路径缩写为 `...`）：

```text
SQLite 表结构对比
对比前：.../before.sqlite
对比后：.../after.sqlite
表：新增 1，删除 1，结构变化 1，无变化 1

【字段和索引变化】customers
  新增字段：email：— → email，TEXT
  删除字段：legacy_code：legacy_code，CHAR(8) → —
  字段属性变化：name：name，TEXT，非空 → name，VARCHAR(80)，非空
  字段顺序变化：id, name, active → id, active, name
  新增索引：idx_customers_email：— → 唯一，email COLLATE BINARY
  删除索引：idx_customers_name：普通，name COLLATE BINARY → —

【新增表】invoices
  新增字段：amount_cents：— → amount_cents，INTEGER，非空
  新增字段：customer_id：— → customer_id，INTEGER，非空
  新增字段：id：— → id，INTEGER，主键(1)
  新增字段：issued_at：— → issued_at，TEXT，非空

【删除表】retired_notes
  删除字段：id：id，INTEGER，主键(1) → —
  删除字段：note：note，TEXT，非空 → —
```

`--markdown`（也可写作 `--md`）会生成包含表、字段、索引及前后定义的 Markdown 差异报告；`--csv`、`--html` 和 `--markdown` 可同时指定，但每种报告需要使用不同的输出路径。如需导出单个数据库的 Markdown 结构说明，可使用 `sqlite-scout data-dictionary DATABASE --markdown PATH` 或 `sqlite-scout schema-map DATABASE --format markdown -o PATH`；这两种报告描述单个数据库，不是迁移前后的差异报告。

可运行真实 CLI 冒烟脚本，验证差异内容、Markdown 报告、纯数据变化不误报以及两个输入文件保持不变：

```bash
python3 scripts/smoke_database_schema_diff.py
```

## 只比较指定表的结构变化

如果只需核对升级前后某一张同名表，可使用正式命令 `schema-diff`。第一个数据库是变化前，第二个数据库是变化后；输出中的“新增”表示只出现在变化后，“删除”表示只出现在变化前。命令会列出字段新增、删除及声明类型、是否声明 `NOT NULL`、默认值表达式和复合主键顺序变化，也会列出索引新增、删除、唯一性和索引列顺序变化。表达式索引和部分索引会明确标识，不会当作普通索引展示。

```bash
python examples/schema_diff/create_demo.py
sqlite-scout schema-diff examples/schema_diff/before.db examples/schema_diff/after.db --table orders
```

样例仅含合成结构、不含业务记录。`orders` 展示字段新增 `created_at`、删除 `legacy_note`、`customer_id` 可空声明变化、`amount` 类型及默认值变化、复合主键顺序变化，以及 `idx_orders_lookup` 唯一性和列顺序变化；同时展示索引删除、表达式索引和部分索引。`stable_records` 结构相同，`old_archive` 和 `new_archive` 分别只存在于变化前、变化后。生成的 `.db` 文件已忽略，不纳入版本管理。

此命令只读取 SQLite 声明结构元数据，不读取业务行、不生成迁移 SQL，也不修改数据库。它比较 SQLite 可读取到的声明结构，不判定不同写法的 SQL 是否语义等价，也不推测字段或索引重命名；如需检查全库结构或导出报告，请使用上面的 `schema-compare`。

安装项目后，可从源码目录外通过正式 CLI 实跑并检查输入文件未改变：

```bash
python scripts/smoke_sqlite_schema_diff.py
```

网页比较可使用任意两份本地 SQLite 文件。启动本地服务后，从顶部导航进入“结构比较”，分别选择迁移前和迁移后的文件，再点击“比较结构”。页面按表展示差异，可通过“变化类型”筛选有变化的表、字段变化、索引变化、新增表、删除表、无变化表或全部表。展开表后可逐项查看字段和索引定义的前后值，表字段顺序变化也会单独列出。字段和索引差异行的前后值分别链接到对应上传文件的只读结构说明目录，表级也提供前后两份结构入口；目录定位到相应的表、字段或索引，供核对具体定义。页面始终使用本次选择的两份文件作为比较和详情来源，不依赖启动服务时打开的数据库。结果还可以下载 CSV 或 HTML 报告。

```bash
sqlite-scout open "$demo_dir/before.sqlite"
```

打开网页顶部的“结构比较”后，以上传文件选择框分别载入 `before.sqlite` 和 `after.sqlite`。本机服务只在比较期间临时保存上传文件，完成后立即清理；结构说明使用独立的内存结构快照，不保存表内数据。每个服务进程最多保留最近 16 次比较、30 分钟内的快照，服务重启或快照过期后请重新比较。比较以只读方式访问原文件。

可以运行结构比较的 CLI/HTTP 冒烟和真实浏览器冒烟：

```bash
python -m pip install .
python scripts/smoke_schema_diff.py
python scripts/smoke_schema_compare.py
PYTHONPATH=src python -m unittest discover -s tests -p 'test_schema_compare.py'
python -m pip install playwright
python scripts/smoke_schema_compare_browser.py
```

`smoke_schema_diff.py` 会创建带中文和空格标识符的临时 SQLite 文件，通过安装后的 `sqlite-scout schema-compare` 控制台命令检查表、字段属性和索引新增/删除/定义变化、指定表筛选、结构一致提示、Markdown 报告及错误提示，并验证输入文件字节内容未改变。CLI/HTTP 脚本还会检查 CSV/HTML 报告和源文件哈希。单元测试覆盖网页上传比较及报告导出。Chromium 脚本会操作上传控件、切换变化类型筛选、核对字段前后值，并验证差异详情跳转和源文件只读保护。

## 比较数据库结构和表数据

`schema-compare` 只比较数据库结构。`database-compare` 同时汇总结构和可匹配表的数据差异，适合核对备份、迁移结果和应用升级。它会列出新增、删除及字段定义或顺序变化的表，并比较同名表中的新增行、删除行和字段值变化。省略 `--table` 时会检查所有表。同名表具有共同主键时会自动比较记录，没有可用主键的表仍会显示结构和行数，也可以用 `--key` 指定唯一匹配字段。输入数据库以只读模式打开。

仓库提供可重复生成的真实 SQLite 示例，`orders.order_id` 是主键。以下命令安装当前项目、生成变化前后两份数据库、比较结构和行数据，并分别导出订单数据差异 CSV 与结构差异 Markdown：

```bash
python -m pip install .
python examples/snapshot_diff/create_demo.py
sqlite-scout database-compare examples/snapshot_diff/before.db examples/snapshot_diff/after.db
sqlite-scout database-compare examples/snapshot_diff/before.db examples/snapshot_diff/after.db \
  --table orders --csv /tmp/orders-diff.csv
sqlite-scout database-compare examples/snapshot_diff/before.db examples/snapshot_diff/after.db \
  --table orders --key orders=order_id --html /tmp/orders-diff.html
sqlite-scout schema-compare examples/snapshot_diff/before.db examples/snapshot_diff/after.db \
  --markdown /tmp/orders-schema-diff.md
```

`--table` 可重复使用来限制比较范围。`--key 表=字段` 可为没有可用主键的表指定唯一匹配字段，复合键用逗号分隔。若匹配键包含重复值，命令会报告问题并跳过该表的行匹配。CSV 使用 UTF-8 编码，每个变化字段各占一行，包含变化类型、匹配键、字段名和前后值。

同名表存在共同主键时，`database-compare` 会自动用它匹配记录；示例命令中的 `--key orders=order_id` 显式指定同一匹配字段。`schema-compare --markdown` 将字段、索引等结构变化写入 Markdown 文件；`database-compare` 的行数据差异可在终端查看，或导出为 CSV、HTML。

`diff` 是 `database-compare` 的兼容命令，参数和结果相同，已有脚本可以继续使用：

```bash
sqlite-scout diff examples/snapshot_diff/before.db examples/snapshot_diff/after.db --table orders --csv /tmp/orders-diff.csv
```

运行 `sqlite-scout open` 后，可从顶部导航进入“数据库比较”（`/database-compare/`）。选择两份 SQLite 文件后，页面会显示新增、删除及字段变化的表；选择同名表后，可按共同主键或手动指定两侧共有的字段查看行差异，并下载当前筛选结果的 CSV。页面在本机临时读取上传文件，比较完成后清理临时文件，原数据库保持不变。

## 按键比较两份快照中的表数据

正式命令 `diff-data` 只读比较两份 SQLite 数据库中的同名表，`table-data-diff` 是兼容别名。命令不执行数据同步或迁移。两个位置参数有明确方向：第一个 `before` 是变化前的旧数据库，第二个 `after` 是变化后的新数据库。只在新库存在的键记为“新增”，只在旧库存在的键记为“删除”，两侧同键记录的参与比较字段发生变化时记为“修改”。终端摘要显示两侧总行数、实际使用的比较键，以及新增、删除和修改记录数；同一条记录即使多个字段变化，也只计为一条修改，再逐字段列出前后值。没有差异时明确显示“数据一致”。

省略 `--key` 时，程序自动使用两侧字段及顺序一致的完整声明主键；没有主键或两侧主键声明不一致时，需要显式指定比较键。`--key 字段` 可选择任意单字段，`--key 字段一,字段二` 可选择组合字段，也可重复传入 `--key`。这些字段不必声明为主键或具有唯一约束，无主键表也可以比较，但程序会验证它们在每一侧实际数据中都非 SQL `NULL`，且单字段值或组合值唯一。空字符串可以作为键值，只要满足唯一性。

先在临时目录生成合成订单快照。样例包含中文、复合主键、SQL `NULL`、空字符串和整数库存零值，以及各一条新增和删除记录、两条修改记录；`门店` 和 `单号` 单独都不能唯一定位记录，因此默认使用两侧声明的组合主键。下面的命令安装项目、生成样例并执行一次可复制的比较：

```bash
python -m pip install .
demo_dir="$(mktemp -d "${TMPDIR:-/tmp}/sqlite-scout-table-data-diff.XXXXXX")"
python3 examples/table_diff/create_demo.py --output-dir "$demo_dir"
sqlite-scout diff-data "$demo_dir/before.db" "$demo_dir/after.db" \
  --table 订单

# reordered.db 仅改变插入顺序，预期新增 0 条、删除 0 条、修改 0 条
sqlite-scout diff-data "$demo_dir/before.db" "$demo_dir/reordered.db" \
  --table 订单
```

`diff-data` 的完整导出命令如下，`table-data-diff` 可以替换命令名继续使用：

```bash
sqlite-scout diff-data "$demo_dir/before.db" "$demo_dir/after.db" \
  --table 订单 --key 门店,单号 \
  --csv "$demo_dir/订单差异.csv" \
  --markdown "$demo_dir/订单差异.md" \
  --html "$demo_dir/订单差异.html"

# 改用两侧均非空且唯一的普通字段，不要求该字段声明为主键
sqlite-scout diff-data "$demo_dir/before.db" "$demo_dir/after.db" \
  --table 订单 --key 客户姓名 --markdown "$demo_dir/按客户姓名比较.md"
```

`--limit 数量` 最多保留指定数量的差异记录明细，适用于终端、CSV、Markdown 和 HTML。两侧行数和新增、删除、修改汇总始终按完整比较结果统计。`0` 表示只显示摘要。下面的命令只查看前两条差异记录。

```bash
sqlite-scout diff-data "$demo_dir/before.db" "$demo_dir/after.db" \
  --table 订单 --key 门店,单号 --limit 2
```

默认比较的结果应为旧库 4 行、新库 4 行，新增 1 条、删除 1 条、修改 2 条：新增“华东 / 104”，删除“华东 / 102”；“华东 / 101”的备注从 SQL `NULL` 变为“已补录发票”、库存从数值 `0` 变为 `1`，“华北 / 103”的状态从“待处理”变为“已处理”。被删除的“华东 / 102”原备注为空字符串，报告会将其标为“（空字符串）”，与 SQL `NULL` 区分。交换两个输入文件会反转新增、删除和字段前后值的方向。

`--table 订单` 会在旧库和新库中选择同名的 `订单` 表；旧式 `--before-table` 与 `--after-table` 参数仍可使用，但两侧表名仍须相同。CSV 为 UTF-8 格式，含“差异类型、比较键、字段、变化前、变化后”表头；每个变化字段占一行，`比较键` 列以 JSON 对象记录单字段或组合键。Markdown 报告可用 `--markdown` 或 `--md` 导出；HTML 是可直接离线打开、按变化类别筛选和搜索比较键的单文件报告，无需启动服务。

新增或删除记录的缺失侧标记为“（该行不存在）”；SQL `NULL` 标记为“（SQL NULL）”，与空字符串及文本值 `NULL` 区分。终端、Markdown 和 HTML 将空字符串明确标为“（空字符串）”，CSV 则保留空单元格。普通字段两侧都是 SQL `NULL` 不算变化；SQL `NULL` 变为空字符串，或从空字符串变为 SQL `NULL`，均算修改。

也可沿用前文生成的 `demo_dir`，只比较指定字段、按差异类型筛选后导出：

```bash
sqlite-scout diff-data "$demo_dir/before.db" "$demo_dir/after.db" \
  --table 订单 --key 门店,单号 --column 状态 --column 备注 \
  --type 修改 --csv "$demo_dir/订单修改.csv" \
  --markdown "$demo_dir/订单修改.md"
```

`--column` 可重复指定参与比较的公共字段，默认比较除比较键之外的全部字段。`--type 新增`、`--type 删除` 或 `--type 修改` 会限制终端、CSV 和 Markdown 的明细。HTML 以该类型作为初始筛选，仍可离线切换查看其他类型。指定 `--limit` 时，HTML 中可切换查看的范围为保留下来的明细。摘要中的两侧行数和各类差异总数不受类型筛选影响。

若任一比较键字段在某侧不存在，或任一侧键值包含 SQL `NULL`、出现重复单键或重复组合键，程序会明确报错并拒绝比较，不会按行号、读取顺序或隐藏的 `rowid` 猜测配对。键只需在各自一侧唯一，不要求所有键值同时存在于两侧，否则无法识别新增和删除。当前仍要求两侧表具有相同字段名集合和兼容的 SQLite 类型亲和性，不推测字段重命名；结构不兼容时请先用 `schema-compare` 核对结构。

输入数据库均以只读方式打开，比较不会修改源库，也不会生成或执行数据迁移 SQL。报告输出路径不能覆盖任一输入数据库。示例数据由生成器创建，均为虚构内容。**注意：对真实数据库运行时，报告会包含实际业务记录及字段的前后值，HTML 文件本身不加密。**分享前请确认数据获准分享，并先排除敏感记录或字段、做好脱敏。

从源码安装后可运行兼容命令与报告导出的专项冒烟检查，覆盖默认复合主键、显式复合键、无主键与不兼容结构提示、行数与增删改、相同数据、CSV/Markdown 内容及输入库只读保护。

```bash
python scripts/smoke_sqlite_table_data_diff.py
```

要验证已安装命令在仓库外运行，并检查 `diff-data`、`--limit`、重复键和含 SQL `NULL` 的键值，可运行以下脚本。

```bash
uv run python scripts/smoke_sqlite_table_diff.py
```

该脚本在系统临时目录创建输入数据库，通过 PATH 中的 `sqlite-scout` 子进程执行比较，结束时校验源数据库的 SHA-256 未改变。

网页可从导航中的“表数据差异”打开，也可直接访问 `/table-data-diff/`。

完成项目安装和浏览器依赖准备后，可用真实 Chromium 冒烟验证正式 CLI、离线打开、筛选、组合键搜索和只读保护。安装 Playwright Python 包；若当前环境没有预装 Chromium，再按 Playwright 指引安装浏览器。未指定证据目录时，脚本会在 `${TMPDIR:-/tmp}/sqlite-scout-offline-data-diff/` 保留验收截图；指定 `--artifacts-dir` 时，会将报告、合成数据库和截图保存在该目录：

```bash
python -m pip install . playwright
python scripts/smoke_offline_data_diff_report.py --artifacts-dir "$demo_dir/验收证据"
```

若本机尚未安装 Chromium，先运行 `python -m playwright install chromium`；已预装浏览器的环境无需重复下载。

本仓库的真实浏览器验收日志、截图、对应 HTML 报告和 CI 环境失败根因审计见[表数据差异离线报告验收记录](docs/table-data-diff-offline-acceptance.md)。

### 兼容的单表比较命令

原有 `compare`/`table-compare` 命令继续可用。`compare` 按唯一键比较两份 SQLite 文件中的一张表，也支持两侧表名不同。选择两侧都存在、非空且在各自一侧唯一的字段作为行键后，可查看新增、删除和修改记录；展开差异可逐字段核对前后值。若字段只在一侧存在或字段定义变化，命令和页面会单独提示表结构差异；只有同名共有字段参与修改判断。比较过程以只读方式打开输入文件，不会生成或执行修改数据库的 SQL。CSV 使用 UTF-8 编码；SQL `NULL` 显示并导出为 `（SQL NULL）`，与文本值 `NULL`、空字符串及不存在的整行区分。

仓库附带联系人前后快照：`examples/before.db` 中 `id=2` 会被删除，`id=4` 会被新增，`id=1` 的 `status` 和 `note` 会修改。可运行以下命令重新生成样例并逐项查看差异：

```bash
python3 examples/create_contacts_demo.py
PYTHONPATH=src python3 -m sqlite_scout compare examples/before.db examples/after.db \
  --table contacts --key id --csv /tmp/contacts-diff.csv
```

`--type 新增`、`--type 删除` 或 `--type 修改` 可只查看一种差异；键字段必须在两侧表中都存在，每侧键值均须非空且唯一。若键为空或重复，命令和页面会说明无法可靠对应记录的原因。`--table` 指定变化前的表，变化后的表默认同名；名称不同则额外指定 `--after-table`。

要在网页中比较这两份样例，先运行 `sqlite-scout open examples/before.db`，再打开“表数据比较”页面（`/table-compare/`），分别选择 `examples/before.db` 和 `examples/after.db`、两边的 `contacts` 表及 `id` 匹配字段。页面按新增、删除和修改分类展示差异，高亮字段前后值，并可下载 CSV。旧命令 `table-compare` 仍可用，与 `compare` 参数相同。

也可用含独有字段的订单快照查看结构差异提示：

```bash
python3 examples/table_compare/create_demo.py
PYTHONPATH=src python3 -m sqlite_scout compare examples/table_compare/before.db \
  examples/table_compare/after.db --table orders --key id --type 修改
```

## 命令行查询与导出

不启动网页也可以在终端执行查询。可直接输入 SQL，也可以根据表和字段生成基础查询：

```bash
sqlite-scout query examples/shop.sqlite "SELECT name FROM customers ORDER BY id"
sqlite-scout query examples/query_notebook/orders.sqlite \
  --table orders --columns order_id,customer_id,order_date,total_amount \
  --page 2 --page-size 2
```

结果以分页表格显示，并报告执行耗时。网页的 SQL 编辑器提供相同的只读查询能力，支持翻页、查看历史记录、重新打开历史查询（含参数并立即重新执行），以及从当前表或字段生成查询。历史查询及其参数值保存在本机历史数据库中，请勿将敏感信息作为查询参数。

### 查询失败后的定位与恢复

查询失败时，网页会显示 SQLite 返回的错误信息；若错误包含位置，还会标出行、列，并提供“定位到错误”按钮，将编辑器光标移到对应位置。CLI 查询会在错误信息下方显示对应 SQL 行和插入符号。根据提示检查并修正 SQL 或参数后，再次运行查询；程序不会自动改写 SQL 或重试。失败的查询不会加入查询历史，修正并成功执行后才会记录，便于之后查看或重跑。

### 在网页中保存并运行具名参数查询

打开数据库网页后，点击顶部“查询计划”可定位到“执行查询并导出结果”区域；其中的“已保存查询”支持保存带命名参数的 SQL。也可从顶部“查询笔记”进入专用查询页面。下面用订单样例演示在 SQL 编辑器中创建、重开并运行查询：

```bash
demo_dir="$(mktemp -d "${TMPDIR:-/tmp}/sqlite-scout-saved-query.XXXXXX")"
python examples/query_notebook/create_demo.py --output "$demo_dir/orders.sqlite"
sqlite-scout open "$demo_dir/orders.sqlite"
```

在“执行查询并导出结果”区域的 SQL 编辑器中粘贴以下查询，然后在“已保存查询”处点“新建查询”，名称填写“客户日期范围内的订单”，并为各参数填写中文说明，最后点“保存查询”：

```sql
SELECT order_id, customer_id, customer_name, order_date, status, total_amount
FROM orders
JOIN customers USING (customer_id)
WHERE customers.customer_name LIKE '%' || :customer_keyword || '%'
  AND order_date >= :start_date
  AND order_date <= :end_date
ORDER BY order_date, order_id;
```

保存后，在生成的参数输入项中填写 `customer_keyword` 为 `林`、`start_date` 为 `2025-03-01`、`end_date` 为 `2025-04-30`，点“运行查询”会返回林晓的 3 笔订单。按 `Ctrl+C` 关闭服务，再次运行 `sqlite-scout open "$demo_dir/orders.sqlite"`；在“已保存查询”列表选择“客户日期范围内的订单”，点“打开查询”。重新打开查询不会恢复参数值，需重新填写关键词 `周`、起始日期 `2025-03-01` 和截止日期 `2025-04-30`，再点“运行查询”，会返回周宁的 2 笔订单。查询定义保存在 SQLite Scout 的本机数据目录，不写入样例数据库；参数值通过 SQLite 绑定传入。要在另一数据库运行时，先打开该数据库，再从列表打开查询并填写参数。修改名称或 SQL 后可保存更改，也可删除查询。

### 下载 SQL 查询结果 CSV

1. 运行 `sqlite-scout open 数据库路径` 打开网页，从顶部“查询计划”进入“执行查询并导出结果”区域。
2. 在 SQL 编辑器输入只读查询，点击“运行查询”；成功后点击“下载 CSV”。
3. 核对预览中的 SQL、参数和完整结果行数，再点击“确认下载”。

下载会重新执行最近一次成功的查询，导出完整结果而非当前页；SQL 自带的 `WHERE`、`LIMIT` 仍然生效。CSV 首行是结果列名，即使结果为空也会保留表头。

### 导出并分享离线数据页

1. 在“SQL 查询”中运行查询，点击“导出离线 HTML”。核对最近一次成功运行的 SQL、参数和**完整结果行数**，填写数据页标题，勾选要分享的列，再点击“确认下载”。分页不限制导出行数，SQL 自带的 `WHERE`、`LIMIT` 仍然生效。
2. 只需分享下载的 `query.html`，不必发送数据库。接收者双击文件即可用浏览器查看标题、查询时间和数据，无需安装 SQLite Scout、启动服务或联网。页面不加载外部脚本或字体。
3. 输入关键词可在全部导出列中搜索，页面同时显示匹配数和总记录数。点击列名切换升序和降序。每页显示 100 行，搜索和排序作用于全部记录。中文和多行文本原样显示，斜体 `NULL` 表示空值，空字符串显示为空白。

**分享前请检查内容。** 文件只写入选中的列，不会自动附加 SQL、参数、数据库路径或连接凭据。标题和导出的数据均为明文，在离线页搜索不会删除未匹配的记录。请在导出前排除敏感列或用 SQL 筛除不应分享的行。浏览器打开文件时会读取全部数据，大结果建议先缩小查询范围。

也可点击“下载 CSV”“下载 JSON”或“下载 Markdown”。四种格式都在下载前显示完整行数、导出列、文件名和下载位置。预览和下载会分别以只读方式执行最近一次成功运行的查询，未运行的编辑器草稿不会改变导出内容。这里保留的是 SQL 和参数，不是冻结的数据库快照；如果数据库发生变化，下载的行数和内容可能与预览不同。

导出时逐行写入，不会把全部结果留在内存中。CSV 使用带 UTF-8 BOM 的文件，便于电子表格识别中文；逗号、双引号和换行会按 CSV 规则正确引用或转义，BLOB 写为十六进制文本。SQL `NULL` 和空字符串都写为空单元格，无法仅凭 CSV 区分。JSON 包含 `columns`、`rows` 和 `metadata`：SQL `NULL` 写为 `null`，`metadata.row_count` 记录实际导出的数据行数，`metadata.generated_at` 记录生成时间。即使查询没有匹配行，CSV 仍保留列名表头，JSON 仍保留列名并输出空数组 `"rows": []`，元信息中的行数为 `0`。Markdown 生成表格，SQL `NULL` 显示为 `NULL`，同时转义单元格中的管道符、换行和 HTML 特殊字符。

### 从命令行导出查询结果

下面的示例不依赖仓库中的示例数据库：它在临时目录创建 SQLite 文件，通过 `:max_id` 绑定参数执行只读查询，并将 CSV、JSON 写入明确的文件路径。先确保已按“安装与第一次运行”安装项目，然后整段复制到终端运行：

```bash
set -eu
demo_dir="$(mktemp -d)"
database="$demo_dir/contacts.sqlite"

python3 - "$database" <<'PY'
import sqlite3
import sys

with sqlite3.connect(sys.argv[1]) as connection:
    connection.execute("CREATE TABLE contacts (id INTEGER PRIMARY KEY, name TEXT NOT NULL, city TEXT)")
    connection.executemany(
        "INSERT INTO contacts (name, city) VALUES (?, ?)",
        [("林小雨", "上海"), ("周宁", "南京"), ("陈可", "杭州")],
    )
PY

sql='SELECT id, name, city FROM contacts WHERE id <= :max_id ORDER BY id'
sqlite-scout query "$database" "$sql" --param max_id=2 \
  --output "$demo_dir/contacts.csv" --format csv --header
sqlite-scout query "$database" "$sql" --param max_id=2 \
  --output "$demo_dir/contacts-no-header.csv" --format csv --no-header
sqlite-scout query "$database" "$sql" --param max_id=2 \
  --export "$demo_dir/contacts.json" --format json

printf 'CSV（含表头）：%s\nCSV（无表头）：%s\nJSON：%s\n' \
  "$demo_dir/contacts.csv" "$demo_dir/contacts-no-header.csv" "$demo_dir/contacts.json"
```

`--param max_id=2` 将整数值绑定到 SQL 中的 `:max_id`，而不是拼接进 SQL 文本。导出的文件在打印出的临时目录中；`contacts.csv` 含列名表头和两行数据，`contacts-no-header.csv` 只有两行数据，JSON 形如：

```json
{
  "columns": ["id", "name", "city"],
  "rows": [[1, "林小雨", "上海"], [2, "周宁", "南京"]],
  "metadata": {
    "row_count": 2,
    "generated_at": "生成时的 UTC 时间"
  }
}
```

将参数改为 `--param max_id=0` 时，查询仍有三列，但结果为空：含表头的 CSV 只有 `id,name,city` 表头；JSON 的 `columns` 仍列出三列、`rows` 为 `[]`，且 `metadata.row_count` 为 `0`。`generated_at` 是运行时生成的 UTC 时间，因此每次执行的值会不同。

CSV 默认包含列名表头，`--header` 可显式保留表头，`--no-header` 只写数据行；空结果配合 `--no-header` 时不写列名或数据行。两个开关互斥，且仅适用于 CSV 文件导出，不能用于终端查询结果或其他导出格式。

回读上述 CSV 时，用 `encoding="utf-8-sig"` 去除 BOM，并以 `newline=""` 打开文件交给 `csv.reader`，保留中文、引号和多行字段；不要直接按逗号或物理行拆分：

```bash
python3 - "$demo_dir/contacts.csv" <<'PY'
import csv
import sys

with open(sys.argv[1], encoding="utf-8-sig", newline="") as handle:
    rows = list(csv.reader(handle))
print(rows)
PY
```

使用 `--export 文件` 导出完整结果。以下示例先生成订单库，再导出离线数据页和其他三种格式：

```bash
python examples/query_notebook/create_demo.py
sqlite-scout query examples/query_notebook/orders.sqlite \
  "SELECT order_id AS 订单号, customer_name AS 客户, status AS 状态, total_amount AS 金额 FROM orders JOIN customers USING (customer_id) ORDER BY order_id" \
  --export 客户订单.html --title "客户订单核对" --export-columns 订单号,状态,金额
sqlite-scout query examples/query_notebook/orders.sqlite \
  "SELECT order_id, customer_name, status, total_amount FROM orders JOIN customers USING (customer_id) ORDER BY order_id" \
  --export /tmp/客户订单.csv --format csv
sqlite-scout query examples/query_notebook/orders.sqlite \
  "SELECT order_id, customer_name, status, total_amount FROM orders JOIN customers USING (customer_id) ORDER BY order_id" \
  --export /tmp/客户订单.json --format json
sqlite-scout query examples/query_notebook/orders.sqlite \
  "SELECT order_id, customer_name, status, total_amount FROM orders JOIN customers USING (customer_id) ORDER BY order_id" \
  --export /tmp/客户订单.md --format markdown
```

HTML 专用的 `--title` 设置数据页标题，`--export-columns` 按列名指定导出顺序，用英文逗号分隔，省略时导出全部列。上例的查询返回四列，但文件中没有“客户”列。遇到重名列时，请先用 SQL `AS` 指定不同的别名。

导出前，CLI 会显示当前 SQL、参数（如有）、完整结果行数、文件名和输出位置，导出 HTML 时还会列出要分享的列。随后 CLI 会重新执行查询，完成后报告实际导出的行数与格式。可显式指定 `--format html`、`csv`、`json` 或 `markdown`（也接受 `md`）。未指定时按扩展名推断 `.html`、`.htm`、`.json`、`.md` 或 `.markdown`，其他扩展名默认 CSV。现有 `--csv 文件` 和 `--output 文件` 参数继续可用，也可配合 `--format` 导出其他格式。CLI 和网页都可以查看历史查询并通过编号重新打开。SQL 仅允许只读语句（例如 `SELECT`、`WITH`、`EXPLAIN`），写入语句会被拒绝。更多数据说明见[客户订单参数查询示例](examples/query_notebook/README.md)。

CSV 查询即使没有匹配行，也会保留列名表头；SQL 无效时，CLI 会以非零状态码输出“错误：”中文提示，并且不会生成 CSV 文件。

CLI 导出先在目标目录写入临时文件，全部写入成功后才替换目标文件，导出失败不会用半截结果覆盖已有目标文件。网页先生成服务器临时文件，再分块发送下载内容；大结果需要足够的服务器临时磁盘空间。两者都分批读取查询结果，但离线 HTML 在浏览器中仍需加载全部数据，大结果优先使用 CSV、JSON 或缩小 SQL 查询范围。

不依赖仓库示例数据库时，可运行下面的端到端冒烟脚本。脚本在临时目录创建 SQLite 数据库，通过真实 CLI 导出并回读 CSV、JSON，再启动本地网页并用 Chromium 下载、回读两种格式；同时覆盖中文列名、Unicode、空值和空结果，并确认源数据库结构与业务数据未改变。需要已安装 Playwright 和 Chromium：

```bash
python3 scripts/smoke_query_result_export.py
```

### 导出单表 JSON

无需编写 SQL，可直接把数据库中的一张表导出为 JSON 文件。命令格式为：

```bash
sqlite-scout export-table-json 数据库 表名 输出文件
```

例如，在仓库根目录生成订单示例数据库，并导出其中的 `orders` 表：

```bash
python3 examples/query_notebook/create_demo.py
sqlite-scout export-table-json examples/query_notebook/orders.sqlite orders orders.json
```

输出是 UTF-8 JSON 数组，每行记录对应一个对象，字段名保留为对象键。整数、浮点数和文本保留原值及类型，SQL `NULL` 写为 `null`；BLOB 与查询 JSON 导出一致，写为 `{"$type":"blob","base64":"..."}`，其中 `base64` 是二进制内容的 Base64 编码。

表为空时输出 `[]`，终端会以中文提示“表为空，已导出空数组”并显示输出位置。表不存在或输出路径无法写入时，终端显示中文错误信息，并以非零状态码退出。

### 跨表搜索文本数据

`search-data` 可在数据库的普通用户表中搜索实际存储为文本的值。默认搜索范围为所有普通用户表；可重复指定 `--table` 限定到一个或多个表，`--limit` 限制返回的匹配条数。关键字按字面子串匹配，单引号、双引号、`%` 和 `_` 都作为普通字符搜索，不会被解释为 SQL 引号或通配符。匹配结果包含文本预览及行定位信息：非空声明主键会显示完整主键值，复合主键包含完整键值组合；没有非空主键值时会使用可用的 `rowid` 临时定位，并明确标注它不是稳定的业务标识。达到结果上限时会提示结果已截断。该命令以只读方式访问数据库。

```bash
sqlite-scout search-data DATABASE KEYWORD [--table TABLE]... [--limit LIMIT]
```

示例数据库构造脚本见 [`examples/cross_table_search/create_demo.py`](examples/cross_table_search/create_demo.py)。运行功能冒烟检查：

```bash
python scripts/smoke_sqlite_cross_table_search.py
```

## 查看 SQL 查询计划

查询计划来自当前数据库上的 SQLite `EXPLAIN QUERY PLAN`。在“SQL 查询”中运行只读查询后，结果页会自动显示该 SQL 在当前连接和参数下的计划；也可以只填写 SQL 与参数，点击“查看查询计划”单独分析。计划按 SQLite 返回的父子关系显示，并保留每一步的原始文本。页面只解释实际出现的操作：例如 `SCAN`（扫描目标）、`SEARCH ... USING INDEX`（通过索引检索）和 `USE TEMP B-TREE`（使用临时 B 树排序、分组或去重），并汇总扫描表与索引名称。点击“复制计划说明”可复制包含 SQL、概要和步骤原文的文本，便于保存或分享。

冷机器无需单独安装数据库分析服务：先按“安装与第一次运行”准备 Python 3.10 或更新版本的虚拟环境并执行 `python -m pip install .`，即可使用正式 CLI 的 `query-plan` 子命令。此命令通过当前 Python 的 `sqlite3` 模块调用 SQLite；可运行 `python -c 'import sqlite3; print(sqlite3.sqlite_version)'` 查看实际 SQLite 版本。不同 SQLite 版本可能改变计划节点编号或原始详情文字，因此应以本机输出为准；计划描述的是 SQLite 对访问方式的选择，不是实际执行耗时，也不能单独证明查询一定快或慢。

CLI 也可以直接读取 SQL 文件进行计划分析。下面的命令会在系统临时目录创建 2000 行测试表，其中 `code` 没有索引，`category` 有一个由建库脚本显式创建的索引；随后分别检查无索引扫描、索引查找和临时排序：

```bash
demo_dir="$(mktemp -d "${TMPDIR:-/tmp}/sqlite-scout-query-plan-reader.XXXXXX")"
demo_db="$demo_dir/products.sqlite"

python3 - "$demo_db" <<'PY'
import sqlite3
import sys

with sqlite3.connect(sys.argv[1]) as connection:
    connection.execute(
        "CREATE TABLE products "
        "(id INTEGER PRIMARY KEY, code TEXT NOT NULL, category INTEGER NOT NULL, score INTEGER NOT NULL)"
    )
    connection.executemany(
        "INSERT INTO products (id, code, category, score) VALUES (?, ?, ?, ?)",
        (
            (row_id, f"product-{row_id:04d}", row_id % 100, (row_id * 37) % 997)
            for row_id in range(1, 2001)
        ),
    )
    connection.execute("CREATE INDEX idx_products_category ON products(category)")
PY

cat > "$demo_dir/scan.sql" <<'SQL'
SELECT id, code FROM products WHERE code = 'product-0042';
SQL
cat > "$demo_dir/indexed.sql" <<'SQL'
SELECT id, code FROM products WHERE category = 42;
SQL
cat > "$demo_dir/sort.sql" <<'SQL'
SELECT code, score FROM products ORDER BY score DESC, code;
SQL

sqlite-scout query-plan "$demo_db" "$demo_dir/scan.sql"
sqlite-scout query-plan "$demo_db" "$demo_dir/indexed.sql"
sqlite-scout query-plan "$demo_db" "$demo_dir/sort.sql" \
  --markdown "$demo_dir/sort-plan.md"
cat "$demo_dir/sort-plan.md"
```

`SCAN products` 表示 SQLite 选择扫描该表，这不自动代表错误或性能问题；对于小表或需要读取大部分行的查询，扫描可能是合理计划。`SEARCH products USING INDEX idx_products_category` 表示索引查找，`USE TEMP B-TREE FOR ORDER BY` 表示排序需要临时 B 树。查询计划命令只读取 SQL 文件并生成 SQLite 的计划，不会创建或删除索引；示例索引只由上面的建库脚本明确创建。Markdown 文件由 `--markdown` 指定路径，可用于保存和分享计划说明。

下面从带命名参数的 SQL 文件开始，先查看未建索引时的计划，再由你明确选择创建示例索引、重看计划并定位该表的索引定义。请在仓库根目录运行；示例数据库放在新建的临时目录中：

```bash
demo_dir="$(mktemp -d "${TMPDIR:-/tmp}/sqlite-scout-query-plan-file.XXXXXX")"
demo_db="$demo_dir/orders.sqlite"

python3 examples/query_plan/create_demo.py --output "$demo_db"
sqlite-scout query-plan "$demo_db" examples/query_plan/without_index.sql \
  --param customer_id=37

python3 examples/query_plan/create_index.py --database "$demo_db"
sqlite-scout query-plan "$demo_db" examples/query_plan/with_index.sql \
  --param customer_id=37 --markdown "$demo_dir/query-plan.md"
sqlite-scout data-dictionary "$demo_db" --search orders
cat "$demo_dir/query-plan.md"
```

未建索引的计划会显示 `SCAN orders`；显式创建索引后，计划会显示 `SEARCH orders USING INDEX idx_orders_customer_id (customer_id=?)`。终端和 Markdown 报告中的“相关索引”会列出计划涉及表的现有索引，方便直接核对索引名、字段顺序、唯一索引和部分索引；表达式索引会保留原始定义 SQL，避免把表达式误读成普通字段。也可以用最后的 `data-dictionary --search orders` 查看该表的完整结构与索引定义。解读会区分全表扫描、索引扫描和索引查找：例如 `SCAN orders USING INDEX ...` 是索引扫描，不会仅因出现 `SCAN` 就标为全表扫描；`USING COVERING INDEX` 表示使用覆盖索引。

`query-plan` 以只读方式生成计划，不执行 SQL 文件中的查询，也不会自动创建或删除索引；“相关索引”仅展示已有定义，不是自动建索引建议。`create_index.py` 是单独的示例准备步骤，只有明确运行它才会修改临时示例库。命令始终在终端显示 SQLite 原始计划和中文解读；`--markdown` 另外导出包含 SQL、原始计划、解读与相关索引的 Markdown 文件。示例结束后可运行 `rm -r -- "$demo_dir"` 清理临时目录。

网页入口：运行 `sqlite-scout open <数据库路径>`，在主编辑器“SQL 查询”区域输入带命名参数的只读查询并填写参数。点击“运行查询”后，结果和计划会一同显示；若只想分析计划而不查看结果，可点旁边的“查看查询计划”。CLI 的 `--explain` 会先显示计划，再执行只读查询；`--explain-only` 则只分析计划，不运行原 SQL、不显示结果，也不记录查询历史，因此可用于查看 `UPDATE` 等写入语句的执行计划，而不会执行写入。CLI 入口示例：`sqlite-scout query <数据库路径> '<SQL>' --param customer_id=37 --explain-only`。例如在查询计划示例数据库中，可用下面的 SQL，并将 `customer_id` 设为 `37`：

```sql
SELECT order_id, customer_name, total_amount
FROM orders
WHERE customer_id = :customer_id;
```

### CLI 入口用法与异常处理

CLI 的基本格式是 `sqlite-scout query <数据库路径> '<SQL>' [选项]`。例如，使用 `customer_id` 参数查看计划并执行只读查询：

```bash
sqlite-scout query examples/query_plan/orders.sqlite \
  "SELECT order_id, customer_name, total_amount FROM orders WHERE customer_id = :customer_id" \
  --param customer_id=37 --explain
```

`--param 名称=JSON值` 可重复，用于绑定 SQL 中的命名参数；数字、浮点数和 `null` 按 JSON 解析，字符串可直接作为值传入。`--explain` 会先输出计划，再执行查询并显示结果；`--explain-only` 只生成计划，不执行原 SQL、不显示结果，也不记录查询历史。例如，分析写入语句时使用：

```bash
sqlite-scout query examples/query_plan/orders.sqlite \
  "UPDATE orders SET total_amount = 0 WHERE customer_id = :customer_id" \
  --param customer_id=37 --explain-only
```

SQL 有效但没有匹配行时，`--explain` 仍会显示查询计划，结果区显示 `（无数据）`，命令以成功状态结束；这表示查询结果为空，不是计划生成失败。`--explain-only` 本来就不会执行查询，因此不会显示结果。若 SQL 语法错误、表或字段不存在，或命名参数绑定不正确，CLI 会输出 `错误：...` 并以非零状态退出，不会返回可用的查询结果；请根据错误信息修正 SQL 或 `--param` 后重新运行。例如 `SELECTE ...` 会提示 `错误：near "SELECTE": syntax error`。

结果树中可以展开步骤查看 SQLite 原始文本；`SCAN` 会标出扫描目标，`SEARCH` 会显示 SQLite 实际使用的索引名称。修改参数后再次运行查询或查看计划，会按新参数重新分析。计划反映 SQLite 为当前 SQL 选择的步骤，不是实际耗时或性能测量，也不会自动改写查询。SQLite 的计划选择会受版本、表结构和统计信息影响，因此应以页面展示的原始计划为准。

也可以在 CLI 查询后添加 `--explain` 查看计划，并用重复的 `--param 名称=JSON值` 绑定命名参数。下面使用同一张订单表和同一条参数查询，对比创建 `customer_id` 索引前后的结果。命令会在系统临时目录中创建独立数据库，不会覆盖仓库内的示例文件：

```bash
demo_dir="$(mktemp -d "${TMPDIR:-/tmp}/sqlite-scout-query-plan.XXXXXX")"
demo_db="$demo_dir/orders.sqlite"

python examples/query_plan/create_demo.py --output "$demo_db"
sqlite-scout query "$demo_db" \
  "SELECT order_id, customer_name, total_amount FROM orders WHERE customer_id = :customer_id" \
  --param customer_id=37 --explain

python examples/query_plan/create_index.py --database "$demo_db"
sqlite-scout query "$demo_db" \
  "SELECT order_id, customer_name, total_amount FROM orders WHERE customer_id = :customer_id" \
  --param customer_id=37 --explain
```

首次查询的计划会显示扫描 `orders`（`SCAN orders`）；建索引后，同一 SQL 和参数会显示通过 `idx_orders_customer_id` 检索（`SEARCH orders USING INDEX idx_orders_customer_id (customer_id=?)`）。两次 CLI 命令都会先输出计划，再输出同一组 50 行结果（包含 `客户037`）；`tests/test_query_plan_cli_smoke.py` 会自动断言结果行在建索引前后完全一致。创建索引需要由用户明确执行，SQLite Scout 不会替用户建索引。若要查看网页主编辑器，可另开终端运行 `sqlite-scout open "$demo_db"`，再在“SQL 查询”区域点“查看查询计划”。演示结束后可运行 `rm -r -- "$demo_dir"` 清理临时数据库。

若要只看计划而不执行原 SQL，将上面的 `--explain` 换成 `--explain-only`。例如查看写入语句的计划：

```bash
sqlite-scout query "$demo_db" \
  "UPDATE orders SET total_amount = 0 WHERE customer_id = :customer_id" \
  --param customer_id=37 --explain-only
```

该命令只让 SQLite 生成计划，不会执行 `UPDATE`、输出查询结果或记录查询历史。运行 `python scripts/smoke_query_plan_view.py` 可在临时数据库中验证全表扫描、索引检索和该只读保证；运行 `python scripts/smoke_plan_index_navigation.py` 可验证索引导航诊断、覆盖索引及相关索引字段顺序；运行 `python scripts/smoke_query_plan_guide.py` 可通过正式 CLI 端到端检查计划线索及分析前后的数据库只读状态。

示例 SQL 保存在[无索引查询](examples/query_plan/without_index.sql)和[有索引查询](examples/query_plan/with_index.sql)中；`create_index.py` 是需要用户主动运行的建索引脚本，运行 `python examples/query_plan/create_demo.py --help` 可查看数据库生成脚本用法。网页和 CLI 会将 SQLite 的连接顺序、嵌套循环步骤及左连接标注为易读说明，同时保留逐步原始计划文本。

## 把查询结果绘成图表

查询结果表上方提供图表预览。运行 SQL 后选择横轴字段、纵轴字段和图表类型，可在柱状图、折线图和散点图之间切换；柱状图和折线图还可选择计数、求和或平均值聚合。图表直接使用当前 SQL 查询结果，切换字段或统计方式会立即更新预览。选择“返回结果表”可继续查看原始查询行，选择“下载 PNG”可保存图片用于报告或分享。

例如，使用订单示例数据库运行每日订单金额查询：

```sql
SELECT order_date, total_amount
FROM orders
ORDER BY order_date
```

将 `order_date` 设为横轴、`total_amount` 设为纵轴，选择折线图和求和，即可查看每日金额趋势。将横轴改为 `status` 并选择柱状图，可按订单状态汇总；计数统计每个类别的行数，平均值计算每组数值的平均值。散点图按查询结果中的数值字段逐行绘制，可用于查看两个数值列之间的分布关系。

图表预览使用当前页中的查询结果行，翻页后会按新的一页重新绘制；如果 SQL 已经进行了聚合，图表会继续以查询返回的行绘制。生成订单查询示例库并打开网页：

```bash
python examples/query_notebook/create_demo.py
sqlite-scout open examples/query_notebook/orders.sqlite
```

网页顶部导航选择“SQL 查询”，粘贴查询并运行。图表区域提供字段、图表类型和聚合方式选择，下载的 PNG 与当前预览相同。

CLI 也可以用只读查询导出独立 SVG 文件。先运行 `sqlite-scout demo` 创建并打开订单示例数据库；服务启动后，在另一个终端运行下面的命令：

```bash
sqlite-scout chart examples/shop.sqlite \
  "SELECT order_date, total_amount FROM orders ORDER BY order_date" \
  --category order_date --value total_amount --type line \
  --output orders-trend.svg
```

`--category` 和 `--value` 指定查询结果中的列名。`--type` 可设为 `bar`（柱状图）、`line`（折线图）或 `scatter`（散点图）；`--aggregation` 可设为 `count`（计数）、`sum`（求和）或 `average`（平均值），计数时可以省略 `--value`。CLI 默认读取前 1000 行，可通过 `--max-rows` 调整；结果超过上限时会提示截断。CLI 导出 SVG，网页可下载 PNG。

## 收藏并再次运行常用 SQL

在网页顶部导航打开“SQL 查询”，运行只读 SQL 后，在编辑器下方点“新建收藏”，填写中文名称和备注，再点“保存收藏”。已有收藏可从列表选择，随后编辑 SQL、名称或备注并点“保存更新”；点“选择并运行”会在当前数据库重新执行所选 SQL，结果仍显示在 SQL 查询结果表中，可继续分页查看或导出。收藏支持删除。CLI 也能列出和维护收藏，并在指定数据库上运行收藏中的 SQL。

启动示例数据库并打开网页：

```bash
sqlite-scout demo
```

在“SQL 查询”中运行下面的查询，将其保存为“客户名单”，备注填写“查看客户名称及编号”。关闭并重新打开 SQLite Scout 后，收藏仍保留；打开同一个或另一个数据库，再从收藏列表重新运行查询。收藏不绑定数据库，执行收藏时会使用当前打开数据库的只读连接。

```sql
SELECT id, name
FROM customers
ORDER BY id
```

CLI 可在查询成功后同时保存收藏，也可单独列出、编辑、删除和重新运行。重新运行时指定要查询的数据库；收藏不绑定数据库，执行仍通过只读查询入口，结果支持分页和 CSV、JSON 导出。

```bash
sqlite-scout query examples/shop.sqlite \
  "SELECT id, name FROM customers ORDER BY id" \
  --save-as "客户名单" --note "查看客户名称及编号"

sqlite-scout query-bookmark list
sqlite-scout query examples/shop.sqlite --bookmark "客户名单"
sqlite-scout query examples/shop.sqlite --bookmark "客户名单" --csv /tmp/customers.csv
sqlite-scout query examples/shop.sqlite --bookmark "客户名单" --csv /tmp/customers.json --format json
sqlite-scout query-bookmark edit "客户名单" --name "客户列表" --note "客户编号和名称"
sqlite-scout query-bookmark delete "客户列表"
```

可运行下面的真实 CLI 冒烟检查，使用临时数据库验证保存、重启加载、编辑、执行和删除：

```bash
python scripts/smoke_saved_queries.py
```

收藏保存在 SQLite Scout 的本机应用数据目录，不会写入正在查看的数据库。默认目录为 `$XDG_DATA_HOME/sqlite-scout`，未设置 `XDG_DATA_HOME` 时使用 `~/.local/share/sqlite-scout`；设置 `SQLITE_SCOUT_DATA_DIR` 可指定其他存储目录。

## 保存常用参数查询

主编辑器和独立的“查询笔记”页面都可以保存重复运行的只读参数查询，并共用查询定义。主编辑器适合在当前打开的数据库中填写参数、分页查看结果并导出；“查询笔记”还可集中创建、编辑、复制、删除及用 CLI 运行查询。参数使用 SQLite 的 `:参数名` 写法，网页会为每个参数生成输入项，缺值时按名称提示，并将输入值作为绑定参数传给 SQLite；参数值不会拼接进 SQL 文本。例如可用 `:customer_keyword` 按中文客户名称关键词筛选，再用 `:start_date` 和 `:end_date` 限定日期范围。

创建并打开临时客户订单示例数据库。生成脚本会覆盖输出路径上的文件，因此这里使用独立的临时目录：

```bash
demo_dir="$(mktemp -d "${TMPDIR:-/tmp}/sqlite-scout-query-notebook.XXXXXX")"
python examples/query_notebook/create_demo.py --output "$demo_dir/orders.sqlite"
sqlite-scout open "$demo_dir/orders.sqlite"
```

在网页顶部导航选择“查询计划”，定位到“执行查询并导出结果”区域，点击“新建查询”，将 [客户订单 SQL 示例](examples/query_notebook/customer_orders.sql) 粘贴到编辑器。编辑器下方会按 `:customer_keyword`、`:start_date`、`:end_date` 生成参数输入和参数说明；填写“客户名称关键词”“起始日期”“截止日期”，输入名称“客户日期范围内的订单”，点击“保存查询”。下次使用时，从“已保存查询”选择该名称并点击“打开查询”，填写参数后点击“运行查询”。设置关键词 `林`、起止日期 `2025-03-01` 和 `2025-04-30`，会返回林晓的订单 `5001`、`5002`、`5003`；改为 `周` 会返回周宁的订单 `5004`、`5005`。运行成功后可翻页，或下载完整查询结果为 CSV、JSON、Markdown、离线 HTML；导出不受当前结果分页影响。关闭并重新运行 `sqlite-scout open` 后，已保存的查询仍可再次打开。

以下回归测试可复制执行，验证主编辑器参数绑定、分页及 CSV/JSON 导出接口：

```bash
PYTHONPATH=src python -m unittest discover -s tests -p 'test_parameter_query_api.py'
```

也可运行真实浏览器冒烟：脚本会创建临时 SQLite 数据库，按 `sqlite-scout open` 的真实入口启动网页服务，通过主编辑器保存 SQL 和参数说明，重启服务后重新打开查询，检查恢复的定义及参数输入，再填写绑定值、执行查询并下载 CSV，最后逐格核对预期结果。它还核对保存/读取请求、绑定参数、SQLite 完整性、结构和业务数据前后快照。需要已安装 Playwright 和 Chromium；在已安装这些依赖的 Python 环境中运行：

```bash
python scripts/smoke_saved_parameters_ci_recovery.py
```

CI 和本地复现都以 `scripts/smoke_saved_parameters_ci_recovery.py` 为入口；该恢复入口将原有真实 Chromium 流程交给 `scripts/smoke_saved_parameter_query.py` 执行，不绕过页面交互，也不改用 API-only 测试。参数值是在打开已保存定义后填写，历史重放另行验证参数值恢复。冒烟通过时会报告保存/重载请求、参数绑定、预期行、缺参提示、历史重放、CSV 逐格结果及输入库结构和业务数据未变。要保留截图、CSV 和机器可读 JSON，可指定 `--artifacts-dir /tmp/sqlite-scout-saved-parameter-query`。

本次主编辑器真实 Chromium 浏览器验收、重启恢复断言和 CSV 逐格结果见[保存参数查询验收记录](docs/parameter-query-acceptance.md)。

打开网页导航中的“查询笔记”（`/query-notebook/`），新建“客户日期范围内的订单”，粘贴 [客户订单 SQL 示例](examples/query_notebook/customer_orders.sql)，并为 `customer_keyword`、`start_date`、`end_date` 分别填写客户名称关键词、起始日期和截止日期的中文说明。将日期设为 `2025-03-01` 至 `2025-04-30`，关键词 `林` 会返回林晓的 3 笔订单（5001、5002、5003）；改为 `周` 会返回周宁的 2 笔订单（5004、5005）。日期使用统一的 `YYYY-MM-DD` 格式，按 SQLite 文本顺序比较。关闭网页服务并重新运行 `sqlite-scout open` 后，这条查询仍会保留；网页结果支持分页、复制 SQL 和下载完整 CSV。

查询笔记保存在 SQLite Scout 自己的本地数据中，不会写入示例数据库或正在查看的数据库。默认位置为用户数据目录；也可通过 `SQLITE_SCOUT_DATA_DIR` 指定存储目录。CLI 与网页共享查询定义和只读参数化执行实现。CLI 支持创建、编辑、复制、删除、列出和运行已保存查询；创建和编辑时可以重复使用 `--description 参数名=中文说明` 保存参数说明：

```bash
sqlite-scout query-notebook create --name "客户订单" \
  --sql "SELECT order_id, customer_id, customer_name, order_date, status, total_amount
FROM orders JOIN customers USING (customer_id)
WHERE customers.customer_name LIKE '%' || :customer_keyword || '%'
  AND order_date >= :start_date
  AND order_date <= :end_date
ORDER BY order_date, order_id" \
  --description customer_keyword=客户名称关键词 \
  --description start_date=起始日期 \
  --description end_date=截止日期
sqlite-scout query-notebook list
sqlite-scout query-notebook run "$demo_dir/orders.sqlite" "客户订单" \
  --param customer_keyword=周 \
  --param start_date=2025-03-01 \
  --param end_date=2025-04-30 \
  --csv "$demo_dir/zhou-orders.csv"

# 查询名称或编号均可用于后续管理操作。
sqlite-scout query-notebook edit "客户订单" --name "客户订单（已调整）" \
  --sql "SELECT order_id FROM orders JOIN customers USING (customer_id) WHERE customer_name LIKE '%' || :customer_keyword || '%' ORDER BY order_id" \
  --description customer_keyword=客户名称关键词
sqlite-scout query-notebook copy QUERY_ID
sqlite-scout query-notebook delete QUERY_ID
```

将 `QUERY_ID` 替换为列表中显示的查询 ID。查询笔记保存在本机应用数据目录，可通过 `SQLITE_SCOUT_DATA_DIR` 指定该目录。参数绑定与网页使用同一只读查询实现；不指定 `--csv` 时终端最多显示 1000 行，指定后会导出全部结果。

查看所有参数：

```bash
sqlite-scout --help
sqlite-scout open --help
sqlite-scout query --help
sqlite-scout query-plan --help
sqlite-scout query-notebook --help
sqlite-scout profile --help
sqlite-scout column-profile --help
sqlite-scout diff --help
sqlite-scout table-compare --help
sqlite-scout table-data-diff --help
sqlite-scout schema-compare --help
sqlite-scout schema-diagram --help
sqlite-scout schema-map --help
sqlite-scout schema-report --help  # 兼容旧命令
sqlite-scout chart --help
sqlite-scout catalog --help
```

## 从源码验证

持续集成在目标分支为 `main` 的 PR（创建、更新、重新打开）、推送到 `main` 及手动运行时生效。完整 `unittest`、完整 `pytest`、结构报告与脱敏、真实 CLI/HTTP 端到端冒烟，以及保存参数查询和结构图的 Chromium 冒烟并行执行，每组限时 6 分钟。最终 `smoke` 检查仅在所有分组均为 `success` 时通过，失败、超时或取消均不会被视为通过。本地复现请使用 Python 3.12，并逐条执行 `.github/workflows/ci.yml` 中对应分组的命令。

仓库带有精简的真实冒烟脚本。安装项目后，可运行以下命令检查核心网页功能、CLI、字段分析和查询笔记的重启持久化：

```bash
python3 scripts/smoke_row_editor.py
python3 scripts/smoke_change_sql_preview.py
python3 scripts/smoke_sqlite_scout.py
python3 examples/data_profile/smoke.py
python3 scripts/smoke_query_notebook.py
python3 scripts/smoke_query_charts.py
python3 scripts/smoke_query_plan.py
python3 scripts/smoke_query_plan_browser.py
python3 scripts/smoke_query_export_browser.py
python3 scripts/smoke_query_csv_export.py
python3 scripts/smoke_installed_sqlite_query_export.py
python3 scripts/smoke_schema_reference_export.py
python scripts/smoke_schema_report.py
python3 scripts/smoke_schema_diagram_browser.py
python3 scripts/smoke_table_compare.py
python3 scripts/smoke_database_compare.py
python scripts/smoke_table_data_comparison.py
PYTHONPATH=src python3 -m unittest discover -s tests -p 'test_schema_diagram.py'
PYTHONPATH=src python3 -m unittest discover -s tests -p 'test_relationship_diagram.py'
PYTHONPATH=src python3 -m unittest discover -s tests -p 'test_schema_catalog.py'
python -m pytest
```

`smoke_installed_sqlite_query_export.py` 会在临时虚拟环境中构建并安装 wheel，从源码目录外核对中文和空格路径、CSV 内容及空值约定，并检查源数据库未改变。隔离安装会获取构建依赖和项目依赖，需有可用包源（离线时可用 `PIP_FIND_LINKS` 指定 wheelhouse），且 `TMPDIR` 须位于仓库之外。

### 一键检查关联记录导航

如需复制即跑地检查本轮关联浏览流程，可使用 `uv` 直接运行专用 smoke。它会在临时目录创建 SQLite fixture，在临时端口通过正式 `sqlite-scout open` CLI 启动本机服务，再用 HTTP 检查页面入口、复合外键、双向关联、关联列表分页、订单明细回看、部分或全部为空的外键、悬空外键、错误响应，以及浏览前后数据库哈希和只读完整性。该脚本不需要 Playwright 或 Chromium；脚本生成的数据库和服务日志会随临时目录清理。

为避免把 uv 缓存、项目环境和 smoke fixture 写入仓库，可将它们统一放到 `TMPDIR`：

```bash
smoke_root="$(mktemp -d "${TMPDIR:-/tmp}/sqlite-scout-related-navigation.XXXXXX")"
export TMPDIR="$smoke_root"
export UV_CACHE_DIR="$TMPDIR/uv-cache"
export UV_PROJECT_ENVIRONMENT="$TMPDIR/project-env"
uv run python scripts/smoke_related_record_navigation.py
```

首次运行需要 `uv` 能够解析并安装 `pyproject.toml` 中声明的项目依赖；如果依赖下载失败，先检查网络或 uv 缓存，再重试。成功时终端会报告正式 CLI、复合/单列外键、双向导航、分页、空值和悬空外键检查通过，并打印临时数据库的 SHA-256。该 smoke 使用 HTTP 接口验证服务端导航状态，不等同于真实 Chromium 点击验收。

结构图浏览器冒烟会创建真实 SQLite 文件，实际操作结构图、搜索、缩放、字段详情、表数据与 SQL 编辑器跳转及文件导出，并检查没有外键的独立表。安装 Playwright 和 Chromium 后运行：

```bash
python3 -m pip install playwright
python3 -m playwright install chromium
python3 scripts/smoke_schema_diagram_browser.py
```

记录编辑冒烟脚本会复制真实 SQLite 示例库，在独立副本上启动网页服务，通过 HTTP 读取记录、预览字段变更并确认 `UPDATE`，随后使用 Python `sqlite3` 模块重新查询，核对修改值、详情响应和受影响行数。该脚本不会写入仓库中的示例库。

数据修改 SQL 冒烟脚本会创建真实 SQLite 示例库、启动本地只读网页服务，通过网页接口读取记录并生成 `UPDATE`、`INSERT`、`DELETE`，再把语句应用到数据库副本中核对结果，同时确认源库哈希未变化。安装 Playwright 和 Chromium 后，添加 `--require-browser` 可进一步真实操作网页、检查字段差异与复制按钮：

```bash
python3 -m pip install playwright
python3 -m playwright install chromium
python3 scripts/smoke_change_sql_preview.py --require-browser
```

保存表格视图的浏览器脚本会用真实 SQLite 示例库创建筛选和列布局视图、切换到其他表，再重启网页服务并确认视图可恢复。运行前需安装 Playwright 和 Chromium；该流程也会在 CI 中执行：

```bash
python3 -m pip install playwright
python3 -m playwright install chromium
python3 scripts/smoke_saved_table_views_browser.py --require-browser
```

字段分析脚本会运行已安装的 `sqlite-scout profile` 命令、启动本地网页，并核对 API、网页 CSV、CLI CSV 与示例数据库；查询笔记脚本会检查已保存查询的网页与命令行结果；图表脚本会以示例数据库执行真实查询并检查 SVG 导出及网页图表结果；兼容的表数据比较脚本会创建临时 SQLite 快照，检查 CLI、网页 API、CSV、重复键提示及输入文件只读保护；`smoke_table_data_comparison.py` 专门检查正式 `table-data-diff` 命令的默认主键、自定义单字段和组合键、无主键表、两侧行数、增删改前后值、CSV/Markdown/HTML 导出、缺失字段/空值/重复键拒绝和源库哈希不变；数据库比较脚本会创建两份有真实结构和数据差异的 SQLite 文件，核对 CLI、网页结构总览、行差异、CSV 内容及源文件哈希。结构图测试会创建包含多表、索引和外键的真实 SQLite 文件，检查结构读取、CLI SVG/HTML 导出、网页图、表浏览跳转及源库只读保护；还会创建没有外键的数据库，确认其独立表可正常展示。关系图测试覆盖旧入口；结构说明书测试会启动真实 CLI 导出 Markdown，并检查名称搜索结果和只读连接。

查询计划冒烟脚本会在临时 SQLite 库上通过正式 CLI 和网页接口检查无索引全表扫描、有索引查找、命名参数与语法错误，并比较计划分析前后的表结构和数据快照。`smoke_sqlite_query_plan.py` 会打印实际执行的正式 CLI 命令、完整输出和退出码，将 CLI 保留的计划节点与同一 SQLite 连接库直接返回的 `EXPLAIN QUERY PLAN` 逐行核对，并检查数据库 SHA-256、表结构、表数据及 SQLite sidecar 在分析前后保持一致。真实浏览器脚本会从查询结果页和 SQL 编辑器操作入口，核对表扫描、索引查找、左连接顺序和语法错误，逐字检查复制文本，并保存有索引计划的实际页面截图。`--require-browser` 会在 Playwright 或 Chromium 缺失时失败，不会静默跳过；截图默认保存在 `$TMPDIR/sqlite-scout-query-plan.png`，也可用 `--screenshot` 指定路径：

```bash
python3 -m pip install playwright
python3 -m playwright install chromium
python3 scripts/smoke_query_plan.py
python3 scripts/smoke_sqlite_query_plan.py
python3 scripts/smoke_query_plan_browser.py --require-browser
```

浏览器冒烟通过时会打印截图的完整路径。查询计划是 SQLite 对当前 SQL、参数和数据库结构的执行策略说明，不代表实际运行耗时或性能测量；分析及语法错误场景均使用只读连接，不会更改源库。演示索引仅在单独运行 `examples/query_plan/create_index.py` 时由用户明确创建。

如需同时核对字段统计与查询计划并保留 CSV、JSON 和截图，请在仓库根目录执行以下命令。

```bash
bash scripts/smoke_stats_plan_recovery.sh
```

脚本使用当前 `python3` 环境中的项目依赖、Playwright 和 Chromium，缺少依赖时会失败且不会自动安装。默认将 `profile.csv`、`profile.json`、`field-stats.png`、`query-plan.png`、`result.json`、`field-statistics-cli.log` 和 `server.log` 保存在 `${TMPDIR:-/tmp}/sqlite-scout-stats-plan-recovery/`，目录会保留供检查。失败时额外写入含失败阶段、异常堆栈和可读日志内容的 `failure.log`；截图写入失败时还会尝试保存备用截图。临时数据库和应用数据会自动清理。网页服务仅监听本机 `127.0.0.1`。这是字段统计与查询计划的诊断脚本，不负责恢复或续传查询导出。

查询笔记还提供真实 Chromium 操作网页并下载 CSV 的验收脚本，需要安装 Playwright 及 Chromium 后运行：

```bash
python -m pip install playwright
python -m playwright install chromium
python scripts/smoke_query_notebook_browser.py
```

本轮查询笔记的 CLI、网页与浏览器实测结果见 [查询笔记验收记录](docs/query-notebook-acceptance.md)。

真实浏览器展开修改记录、切换差异筛选并下载 CSV 的验收记录见 [快照差异浏览器验收记录](docs/snapshot-diff-browser-acceptance.md)。

表数据比较的 CLI、网页与真实浏览器筛选及 CSV 验收结果见 [表数据比较验收记录](docs/table-compare-acceptance.md)。

## 常见问题排查

- **找不到 `sqlite-scout` 命令：** 确认已激活安装项目时使用的虚拟环境；需要时在仓库目录重新运行 `python -m pip install .`。
- **网页无法打开或端口已占用：** 确认终端中的服务仍在运行，并检查启动时显示的本机地址；查看 `sqlite-scout open --help` 获取主机和端口选项，换用空闲端口后重试。
- **数据库无法读取或提示锁定：** 确认文件路径存在且当前用户有读取权限；关闭其他正在写入该文件的程序。需要编辑数据时，先备份数据库并使用网页中的明确编辑流程。
- **查询导出失败或下载中断：** 检查 CLI 输出目录或服务器临时目录的写入权限与剩余磁盘空间，并查看终端错误或服务日志。修复原因后重新执行导出命令，或在网页重新预览并确认下载；不支持断点续传，重试会重新执行查询。浏览器未完成的下载文件不应直接分享。
- **真实浏览器冒烟无法启动：** 安装 Playwright 和 Chromium 后，运行对应脚本；例如 `python -m pip install playwright`、`python -m playwright install chromium`，再执行 `python scripts/smoke_change_sql_preview.py --require-browser`。`--require-browser` 会在浏览器缺失时使测试失败，不会静默跳过。
- **关联记录导航 smoke 无法启动：** 确认 `uv` 在 `PATH` 中且 Python 满足项目的 `>=3.10` 要求；首次运行需要下载或读取 `Flask` 等项目依赖。按上面的命令设置 `UV_CACHE_DIR` 和 `UV_PROJECT_ENVIRONMENT` 后重试，检查 `${TMPDIR}/uv-cache` 与服务日志；该脚本本身不需要 Playwright 或 Chromium。
- **关联列表显示 0 条记录：** 先区分空外键、部分为空的复合外键和非空但找不到目标的悬空外键；前两者都不会得到匹配目标，悬空外键仍可打开关联列表并显示“没有匹配的关联记录”。反向关系显示 0 条时，检查是否确实没有其他行引用当前记录。
- **无外键关系入口：** SQLite Scout 只读取数据库声明的外键，不会按同名字段猜测关系；为旧系统表使用“手动配置关联”后，检查数据库旁的 `<数据库文件名>.sqlite-scout.json` 是否可读，并重新打开数据库。

## 开发约定

运行时只需要 Python 标准库和项目声明的轻量网页依赖。示例数据库与临时文件均可删除后重新生成；源码仓库不提交虚拟环境、构建产物或用户数据库。提交说明使用简体中文，清楚写明改动目的与内容，并注明运行过的验证命令及结果；未验证时说明原因。避免使用“更新”等无法说明具体改动的含糊标题。
