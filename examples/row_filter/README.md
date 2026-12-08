# 订单筛选示例

运行生成脚本即可创建本目录下的 `orders.db`，也可以指定输出路径：

```bash
python examples/row_filter/create_demo.py
python examples/row_filter/create_demo.py --output /tmp/orders.db
```

数据库包含 240 笔原创订单，字段包括客户名称、日期文本、金额、状态和可为空的备注。可在 `orders` 表中组合“客户名称包含 `林`”“金额范围 `200` 到 `600`”及“备注为空”体验条件交集，并按每页 25 条浏览和导出完整结果。示例数据包含多页匹配记录。

日期以 `YYYY-MM-DD` 文本保存，日期范围按文本字典序比较。该口径适用于这种统一格式，不会把任意格式文本自动转换为日期。
