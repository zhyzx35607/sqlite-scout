# 外键关联浏览真实浏览器验收

验收日期：2026-12-12

## 执行命令与产物

使用独立虚拟环境启动 SQLite Scout CLI，并通过缓存的 Chromium 运行真实网页流程；未下载浏览器。实际执行命令：

```bash
"$TMPDIR/venv/bin/python" scripts/smoke_related_rows_browser.py \
  --require-browser \
  --browser-executable /root/.cache/ms-playwright/chromium-1255/chrome-linux64/chrome \
  --output "$TMPDIR/related-rows-browser-operations.jsonl" \
  --screenshot "$TMPDIR/related-rows-browser.png"
```

脚本实际启动的 CLI 命令：

```bash
/data/factory-tmp/auto-20280204-sqlite-related-records/venv/bin/python -m sqlite_scout open /data/factory-tmp/auto-20280204-sqlite-related-records/related-rows-browser.sqlite3 --host 127.0.0.1 --port 48925 --no-browser
```

实际输出为“真实浏览器冒烟通过，共记录 6 项操作”；页面未产生 `console.error`、`pageerror` 或 HTTP 5xx。浏览截图保存在 `$TMPDIR/related-rows-browser.png`，逐项操作记录保存在 `$TMPDIR/related-rows-browser-operations.jsonl`。本次环境中 `$TMPDIR` 为 `/data/factory-tmp/auto-20280204-sqlite-related-records`。

## 浏览流程

- 从订单 5001 的复合外键打开客户林晓（客户编号 C101、上海），再查看其 27 条订单；第 2 页仍显示 2 条记录。
- 从订单列表打开第 2 页中的订单 5027，再沿返回路径回到关联列表第 2 页、客户详情和订单列表。
- 从订单 5001 打开中文表名“订单明细”，确认看到帆布包和保温杯两条明细，并可沿返回路径回到订单列表。
- 空外键订单 5998 显示 `NULL` 且不提供关联入口；悬空外键订单 5999 可打开客户关联列表，并明确显示 0 条记录和空结果提示。

## 只读检查

冒烟库在 `$TMPDIR/related-rows-browser.sqlite3` 中创建，包含客户复合主键、订单复合外键、中文表名订单明细、空外键及目标缺失的外键。整个浏览操作前后的 SHA-256 均为 `da353e216a11a051d01d084f09490db82672c51ed1f583769bae290cb202f5bf`；脚本同时核对 SQLite 完整性及记录数，确认源数据库未被写入。
