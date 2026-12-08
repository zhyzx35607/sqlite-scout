# 客户订单参数查询示例

生成示例数据库并在本机网页中打开：

```bash
python examples/query_notebook/create_demo.py
sqlite-scout open examples/query_notebook/orders.sqlite
```

在网页导航的“查询笔记”（`/query-notebook/`）中创建名为“客户日期范围内的订单”的查询，粘贴 [customer_orders.sql](customer_orders.sql)，并为参数添加说明：

| 参数 | 说明 |
| --- | --- |
| `customer_id` | 客户编号，例如 `101` 或 `102` |
| `start_date` | 起始日期，格式为 `YYYY-MM-DD` |
| `end_date` | 截止日期，格式为 `YYYY-MM-DD` |

保存后运行查询，并将日期范围设为 `2025-03-01` 至 `2025-04-30`。输入客户编号 `101` 会返回林晓在这段完整示例日期范围内的 3 笔订单，改为 `102` 会返回周宁的 2 笔订单。日期条件使用 SQLite 文本比较，因此示例采用统一的 `YYYY-MM-DD` 格式。结果可分页查看、复制 SQL 并下载 CSV。

查询笔记保存在 SQLite Scout 的本地数据中。它不会写入 `orders.sqlite`，示例数据库本身以只读方式打开。也可以在网页保存后，从 CLI 列出查询并运行（把 `QUERY_ID` 换成实际 ID）：

```bash
sqlite-scout query-notebook list
sqlite-scout query-notebook run examples/query_notebook/orders.sqlite QUERY_ID \
  --param customer_id=102 \
  --param start_date=2025-03-01 \
  --param end_date=2025-04-30 \
  --csv /tmp/zhou-orders.csv
```
