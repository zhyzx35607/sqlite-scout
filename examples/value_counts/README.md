# 字段值频次示例

生成器会创建一张带中文和空格名称的合成表，其中包含常见类别、一个错别字（`电子产口`）、SQL `NULL` 和空字符串；数据不含个人信息。输出路径必须显式指定，已有文件不会被覆盖。

```bash
demo_dir="$(mktemp -d "${TMPDIR:-/tmp}/sqlite-scout-value-counts.XXXXXX")"
database="$demo_dir/value counts.sqlite"
python examples/value_counts/create_demo.py --output "$database"
sqlite-scout value-counts "$database" --table '商品 销售' --column '商品 类别' --top 10
```
