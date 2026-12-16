# 客户订单参数查询示例

本目录中的生成脚本会创建 `orders.sqlite`，包含 3 位客户和 6 笔订单，适合演示表格查询、分页、导出和历史记录。数据库由脚本重新生成，不需要下载额外文件。

安装本项目后，可在 CLI 中从表和字段生成查询，并查看第二页结果：

```bash
python examples/query_notebook/create_demo.py
sqlite-scout query examples/query_notebook/orders.sqlite \
  --table orders --columns order_id,customer_id,order_date,total_amount \
  --page 2 --page-size 2
```

将同一结果导出为 CSV 或 JSON：

```bash
sqlite-scout query examples/query_notebook/orders.sqlite \
  "SELECT order_id, customer_id, order_date, total_amount FROM orders ORDER BY order_id" \
  --format csv --output /tmp/orders.csv
sqlite-scout query examples/query_notebook/orders.sqlite \
  "SELECT order_id, customer_id, order_date, total_amount FROM orders ORDER BY order_id" \
  --format json --output /tmp/orders.json
```

查询历史保存在 SQLite Scout 的本地用户数据目录，不会写入 `orders.sqlite`。查看历史列表后，可以用列表中的编号重新执行 SQL：

```bash
sqlite-scout query examples/query_notebook/orders.sqlite --history
sqlite-scout query examples/query_notebook/orders.sqlite --open 查询编号
```

重开历史会重新执行该 SQL，并从第一页显示最新结果。

先生成示例数据库并在本机网页中打开：

```bash
python examples/query_notebook/create_demo.py
sqlite-scout open examples/query_notebook/orders.sqlite
```

在网页导航的“查询笔记”（`/query-notebook/`）中新建“客户日期范围内的订单”，粘贴 [customer_orders.sql](customer_orders.sql)，并填写参数说明：

| 参数 | 说明 |
| --- | --- |
| `customer_keyword` | 客户名称关键词，例如 `林` 或 `周` |
| `start_date` | 起始日期，格式为 `YYYY-MM-DD` |
| `end_date` | 截止日期，格式为 `YYYY-MM-DD` |

保存后将日期范围设为 `2025-03-01` 至 `2025-04-30`。关键词 `林` 返回林晓的 3 笔订单（5001、5002、5003），改为 `周` 返回周宁的 3 笔订单（5004、5005、5006）。关键词和日期都作为 SQLite 绑定参数传入；日期按 SQLite 文本顺序比较，因此示例统一使用 `YYYY-MM-DD` 格式。结果支持分页、复制 SQL 和下载完整 CSV。

按 `Ctrl+C` 关闭网页服务，再次运行 `sqlite-scout open examples/query_notebook/orders.sqlite`，已保存的查询仍会出现在查询笔记列表中。查询定义保存在 SQLite Scout 的本地数据目录，不会写入 `orders.sqlite`。CLI 也能列出并运行同一条查询。先从列表中复制查询 ID，再用另一个客户编号运行并导出 CSV：

```bash
sqlite-scout query-notebook list
sqlite-scout query-notebook run examples/query_notebook/orders.sqlite QUERY_ID \
  --param customer_keyword=周 \
  --param start_date=2025-03-01 \
  --param end_date=2025-04-30 \
  --csv /tmp/zhou-orders.csv
```

`QUERY_ID` 是 `list` 输出中的查询编号。CLI 与网页复用同一只读参数绑定执行逻辑；`--csv` 会导出完整结果，不受终端显示行数限制。

已安装当前项目后，可运行真实网页与 CLI 冒烟检查。脚本会在临时目录生成数据库和查询笔记，启动并重启网页服务，使用客户 `101`、`102` 检查参数结果，并比较网页与 CLI 导出的 CSV，同时确认示例数据库没有改变：

```bash
python scripts/smoke_query_notebook.py
```
