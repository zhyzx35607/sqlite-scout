# SQLite 查询计划示例

本目录用一张含 5,000 条虚构订单的表演示带参数查询在索引创建前后的 SQLite 查询计划。先按仓库根目录的安装说明安装 `sqlite-scout`，再从仓库根目录运行以下命令，创建独立数据库并只查看计划：

```bash
demo_dir="$(mktemp -d "${TMPDIR:-/tmp}/sqlite-scout-query-plan.XXXXXX")"
demo_db="$demo_dir/orders.sqlite"

python examples/query_plan/create_demo.py --output "$demo_db"
sqlite-scout query-plan "$demo_db" \
  "SELECT order_id, customer_name, total_amount FROM orders WHERE customer_id = :customer_id" \
  --param customer_id=37

python examples/query_plan/create_index.py --database "$demo_db"
sqlite-scout query-plan "$demo_db" \
  "SELECT order_id, customer_name, total_amount FROM orders WHERE customer_id = :customer_id" \
  --param customer_id=37

rm -r -- "$demo_dir"
```

建索引前通常会看到 `SCAN orders`，建索引后通常会看到 `SEARCH orders USING INDEX idx_orders_customer_id (customer_id=?)`。SQLite 可能因版本、数据和统计信息而选择不同计划；索引出现不等于查询一定更快。创建索引由示例命令显式完成，SQLite Scout 不会自动修改数据库。

`query-plan` 只请求 SQLite 返回查询计划，不执行原查询来读取结果。相比之下，`sqlite-scout query <数据库> '<SQL>' --param customer_id=37 --explain` 会先打印计划，再执行只读查询并显示结果。网页的“查看执行计划”只查看计划；点击“运行查询”才读取原查询的结果行。计划不是实际耗时测量，不应仅凭索引是否出现判断性能。

为避免默认覆盖仓库里的 `orders.sqlite`，两个脚本省略 `--output` 或 `--database` 时使用用户缓存目录下的 `sqlite-scout/query-plan/orders.sqlite`（优先使用 `XDG_CACHE_HOME`，否则使用 `~/.cache`）。`create_demo.py` 会覆盖所选输出路径下的已有文件；建议像上例一样显式指定新建临时目录中的路径。SQL 分别保存在 [`without_index.sql`](without_index.sql) 和 [`with_index.sql`](with_index.sql)；两条 SQL 相同，区别是数据库是否已创建索引。
