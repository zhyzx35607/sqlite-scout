# 客户订单参数查询示例

先生成示例数据库并在本机网页中打开：

```bash
python examples/query_notebook/create_demo.py
sqlite-scout open examples/query_notebook/orders.sqlite
```

在网页导航的“查询笔记”（`/query-notebook/`）中新建“客户日期范围内的订单”，粘贴 [customer_orders.sql](customer_orders.sql)，并填写参数说明：

| 参数 | 说明 |
| --- | --- |
| `customer_id` | 客户编号，例如 `101` 或 `102` |
| `start_date` | 起始日期，格式为 `YYYY-MM-DD` |
| `end_date` | 截止日期，格式为 `YYYY-MM-DD` |

保存后将日期范围设为 `2025-03-01` 至 `2025-04-30`。客户编号 `101` 返回林晓的 3 笔订单（5001、5002、5003），改为 `102` 返回周宁的 2 笔订单（5004、5005）。日期按 SQLite 文本顺序比较，因此示例统一使用 `YYYY-MM-DD` 格式。结果支持分页、复制 SQL 和下载完整 CSV。

按 `Ctrl+C` 关闭网页服务，再次运行 `sqlite-scout open examples/query_notebook/orders.sqlite`，已保存的查询仍会出现在查询笔记列表中。查询定义保存在 SQLite Scout 的本地数据目录，不会写入 `orders.sqlite`。CLI 也能列出并运行同一条查询。先从列表中复制查询 ID，再用另一个客户编号运行并导出 CSV：

```bash
sqlite-scout query-notebook list
sqlite-scout query-notebook run examples/query_notebook/orders.sqlite QUERY_ID \
  --param customer_id=102 \
  --param start_date=2025-03-01 \
  --param end_date=2025-04-30 \
  --csv /tmp/zhou-orders.csv
```

`QUERY_ID` 是 `list` 输出中的查询编号。CLI 与网页复用同一只读参数绑定执行逻辑；`--csv` 会导出完整结果，不受终端显示行数限制。CSV 中应有标题行及订单 5005、5004。网页与 CLI 使用同一 SQLite Scout 本地数据目录；需要隔离示例数据时，可在启动网页和 CLI 前将 `SQLITE_SCOUT_DATA_DIR` 指向同一个临时目录。

可用仓库自带的真实网页与已安装 CLI 冒烟脚本核对重启持久化、参数结果、CSV 一致性和源数据库未改动：

```bash
python scripts/smoke_query_notebook.py
```
