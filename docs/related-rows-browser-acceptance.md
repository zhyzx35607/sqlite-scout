# 外键及手动关联浏览验收

本文记录可重复的真实网页验收步骤。使用随仓库提供的客户、订单和订单明细数据库，启动项目自己的网页，在浏览器中操作页面；查询数量和字段映射均可在示例数据中核对。哈希值应在每次验收时现场比较，不沿用其他运行的固定值。

## 本轮浏览器实测记录（2026-12-08）

使用 Chrome for Testing 159.0.8154.6（Playwright 1.65.2 驱动的无头浏览器）打开 `http://127.0.0.1:48261`，实际操作项目网页中的表格行和关联入口，完成以下查阅：

1. 打开 `orders` 中的订单 5001，在记录详情进入 `customers` 关联列表，列表有 1 条记录；打开客户后核对姓名为林晓、地区为上海。
2. 从林晓的客户详情进入反向 `orders` 关联列表，列表有 2 条记录，分别是订单 5001 和 5002。
3. 从该列表重新打开订单 5001，进入反向 `order_items` 关联列表，列表有 2 条明细，分别为轻量帆布包和木纹保温杯。

页面语言标记为 `zh-CN`，浏览过程未出现 JavaScript 错误。示例数据库在浏览器操作前后的 SHA-256 校验结果一致。

## 准备并启动网页

在项目根目录执行：

```bash
python examples/related_rows/create_demo.py
sqlite-scout open examples/related_rows/shop.db --host 127.0.0.1 --port 48261 --no-browser
```

在浏览器打开终端显示的本机地址。另开一个终端，在启动网页前和退出网页后分别记录示例数据库哈希：

```bash
sha256sum examples/related_rows/shop.db
```

两次结果应一致。页面操作不应修改示例数据库文件；手动关系保存在本机配置中。

## 关联浏览与结果核对

1. 在 `customers` 表打开林晓（`customer_id=101`、`region=上海`）。记录详情应显示数据库声明的复合外键关系。打开反向引用的 `orders`，应看到 2 条记录：订单 5001 和 5002。字段映射应同时包含 `customer_id → customer_id` 和 `region → customer_region`。
2. 打开订单 5001 的详情，再打开其客户关联，应返回林晓（上海）。同一订单的反向引用 `order_items` 应有 2 条：轻量帆布包、木纹保温杯。订单 5002 对应 1 条明细，订单 5003 对应 1 条明细。
3. 打开客户 102（周宁，杭州）的详情，其订单关联应有 1 条，即订单 5003。打开客户 104（无订单客户），订单列表应为空并显示 0 条记录。
4. 打开订单 5998 和 5999。5998 的关联字段为 `NULL`；5999 的复合键没有对应客户。两者的客户关联均应返回 0 条记录，不应报错或显示不匹配的客户。
5. 打开客户 101 的详情，在“手动配置关联”中选择 `legacy_orders`，添加两组字段对应：`customer_id → legacy_customer_id`、`region → legacy_customer_region`，然后保存。该关系应标记为“用户指定”，并返回旧系统订单 8001 和 8002。客户 102 应返回订单 8003。手动关系的方向、目标表和字段映射应与保存内容一致。
6. 退出网页服务后，使用相同数据库重新启动服务并再次打开客户 101。刚才保存的手动关系应仍显示为“用户指定”，无需重配；再打开关联列表，仍应看到 8001 和 8002。
7. 在关联列表中打开“查看实际查询条件”，检查条件字段和值与当前记录相符。用“返回记录详情”回到来源记录；翻页后也应能返回同一来源记录。

## 分页检查

示例数据保持精简。若需在网页中实际翻页，可在工作区内另建临时副本并给客户 101 增加订单，然后对副本启动网页：

```bash
cp examples/related_rows/shop.db examples/related_rows/shop-pagination.db
python - <<'PY'
import sqlite3

path = "examples/related_rows/shop-pagination.db"
with sqlite3.connect(path) as connection:
    connection.executemany(
        "INSERT INTO orders(order_id, customer_id, customer_region, order_date, status, total_amount) "
        "VALUES (?, 101, '上海', '2025-04-01', '已完成', 1)",
        [(order_id,) for order_id in range(6000, 6030)],
    )
PY
sqlite-scout open examples/related_rows/shop-pagination.db --host 127.0.0.1 --port 48262 --no-browser
```

客户 101 的订单关联应共 32 条，分页控件应显示 2 页。打开第 2 页确认仍可查看订单，再返回来源客户。检查结束后删除 `shop-pagination.db`，勿将临时数据库提交到仓库。

## 数据库结构说明

`orders` 声明了指向 `customers(customer_id, region)` 的复合外键；`order_items` 声明了指向 `orders(order_id)` 的单列外键。`legacy_orders` 刻意没有外键，但包含匹配客户复合键的字段，用来演示手动指定关联。样例还包含无订单客户、空关联字段和目标记录不存在的订单，便于核对空结果处理。
