# 外键关联浏览真实浏览器验收记录

日期 2026-12-06

## 执行环境与入口

- 通过项目虚拟环境安装后，从独立完整克隆根目录运行 `./venv/bin/sqlite-scout open /tmp/sqlite-scout-r3-browser-a/shop.db --host 127.0.0.1 --port 48261 --no-browser`。
- 演示库由 `examples/related_rows/create_demo.py` 生成，网页入口为 `http://127.0.0.1:48261/`。
- 使用 Chromium 138.0.7204.0 打开页面，并通过页面按钮完成交互。为验收返回第二页位置，临时测试库额外插入了 30 个客户记录，生产示例库和仓库文件未改动。

## 页面验收结果

- 从客户林晓（101，上海）打开反向关联订单，页面显示 2 条记录，订单号为 5001、5002，复合外键映射显示 `customer_id → customer_id` 与 `region → customer_region`。
- 从订单 5001 打开正向关联客户，页面返回林晓（上海），映射显示 `customer_id → customer_id` 与 `customer_region → region`。
- 从订单 5001 查看反向引用明细，页面显示 2 条记录，包括轻量帆布包和木纹保温杯。
- 客户 104 没有订单，关联页面显示 0 条记录和空结果提示。
- 订单 5998 的 NULL 外键与订单 5999 指向不存在客户的外键均显示 0 条记录和空结果提示。
- 从客户记录经订单、客户和明细的多层浏览后返回，原 customers 列表恢复为第 1 / 2 页，`window.scrollY` 从 45 恢复为 45。单独在第 2 / 2 页打开回位客户 225 再返回后，仍为第 2 / 2 页且 `window.scrollY` 从 45 恢复为 45。

## 只读检查

网页显示只读状态。源代码中 `web.py` 的 `_connect()` 使用 SQLite `mode=ro` 并设置 `PRAGMA query_only=ON`，记录详情和关联记录路由均通过该连接查询。完整页面操作前后数据库 SHA-256 均为 `bbc7b551303c2439fd555e971e3c2afcebe78c5d220a8589e953058c06762f5a`。
