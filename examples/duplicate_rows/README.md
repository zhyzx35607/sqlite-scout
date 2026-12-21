# 重复订单复核示例

`create_demo.py` 会在本机即时生成一份六行的合成订单数据库，不读取网络数据，也不包含真实个人信息。`orders` 表的字段名带空格并包含中文内容，业务重复键由“客户 姓名”“收货 地址”和“商品 名称”组成。

从仓库根目录生成临时数据库：

```bash
demo_dir="$(mktemp -d "${TMPDIR:-/tmp}/sqlite-scout-duplicate-orders.XXXXXX")"
database="$demo_dir/orders.sqlite"
python3 examples/duplicate_rows/create_demo.py --output "$database"
```

使用正式 `duplicates` 命令查看重复记录并导出完整重复组：

```bash
sqlite-scout duplicates "$database" \
  --table orders \
  --field '客户 姓名' \
  --field '收货 地址' \
  --field '商品 名称' \
  --csv "$demo_dir/duplicate-orders.csv"
```

命令会找到两个重复组。林晓的无线耳机有 3 条记录，周宁的家用咖啡机有 2 条记录，共 5 条待核对记录。订单编号 1006 是一条独立记录，不属于任何重复组。去掉命令中的 `--field '商品 名称'` 也会得到相同的两组结果，因为每组的客户和收货地址已经唯一确定商品。

不指定 `--output` 时，脚本会重新生成本目录下的 `orders.sqlite`：

```bash
python3 examples/duplicate_rows/create_demo.py
```

生成的数据库可用 `sqlite-scout open` 在本地查看：

```bash
sqlite-scout open "$database"
```
