# SQLite 字段分析示例

本目录提供 `orders.sqlite` 示例数据库。`orders` 表含整数、实数和文本字段，也包含空值、重复值与空字符串，可用于查看声明类型、SQLite 亲和类型、实际存储类型、空值比例、唯一值、数值范围及文本常见值。唯一值统计不计 `NULL`，空字符串仍作为文本值参与统计。

查看字段统计并导出 CSV：

```bash
sqlite-scout profile examples/data_profile/orders.sqlite --table orders
sqlite-scout profile examples/data_profile/orders.sqlite --table orders --csv /tmp/orders-profile.csv
```

也可以在本地网页中打开数据库，在 `orders` 表详情页选择“字段分析”。网页支持按字段名搜索，并可下载字段统计 CSV。

运行以下命令可重新生成示例数据库，或验证已安装命令行程序、网页分析接口、网页 CSV 与数据库只读性：

```bash
python examples/data_profile/create_demo.py
python examples/data_profile/smoke.py
```

冒烟脚本要求当前环境已安装本项目，并且 `sqlite-scout` 命令位于 `PATH` 中。
