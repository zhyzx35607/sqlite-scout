# SQLite 字段分析示例

本目录提供 `orders.sqlite` 示例数据库。`orders` 表含整数、实数和文本字段，也包含空值、重复值与空字符串，可用于查看声明类型、SQLite 亲和类型、实际存储类型、空值比例、唯一值、数值范围及文本常见值。唯一值统计不计 `NULL`，空字符串仍作为文本值参与统计。

查看字段统计并导出 CSV：

```bash
sqlite-scout profile examples/data_profile/orders.sqlite --table orders
sqlite-scout profile examples/data_profile/orders.sqlite --table orders --csv "${TMPDIR:-/tmp}/orders-profile.csv"
```

示例表有 8 行。`amount` 有 2 个空值（25%）、5 个非空唯一值，数值范围为 88 到 310；`region` 有 1 个空值，最常见的值是“华东”（4 次）和“华南”（2 次）。`note` 中的空字符串会作为文本常见值统计，与 SQL `NULL` 区分。

也可以在本地网页中打开数据库，在 `orders` 表详情页选择“字段分析”。打开面板不会自动运行分析；先选择一个字段，设置“常见值数量”（默认 10），再点击“分析字段”。网页每次只分析所选字段，展示全表行数、`NULL` 与非空值计数、空值比例、唯一值数，以及带存储类型和出现次数的常见值，并保留该字段的声明类型、实际类型和数值范围。

更改字段或常见值数量后，需要再次点击“分析字段”。常见值数量只限制展示条数，不会抽样或改变全表计数。页面上的 CSV 下载仍导出整张表的原有字段统计，与单字段选择无关。

运行以下命令可重新生成示例数据库，或验证已安装命令行程序、网页分析接口、网页 CSV 与数据库只读性：

```bash
python examples/data_profile/create_demo.py
python examples/data_profile/smoke.py
```

冒烟脚本要求当前环境已安装本项目，并且 `sqlite-scout` 命令位于 `PATH` 中。
