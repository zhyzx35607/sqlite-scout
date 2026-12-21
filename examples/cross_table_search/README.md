# SQLite 跨表文本搜索示例

本示例由脚本即时生成 SQLite 数据库，不需要提交或下载数据库文件。数据库包含多个含中文文本的表；表名和部分字段名带空格，其中“订单 明细”使用“订单编号”与“行号”组成的复合主键。数据也包含引号、百分号和下划线，可用于检查关键词按字面内容搜索。

如果尚未安装，在仓库根目录先运行 `python3 -m pip install .`，并确保安装后的 `sqlite-scout` 位于当前 `PATH` 中。然后从仓库根目录复制运行：

```bash
demo_dir="$(mktemp -d "${TMPDIR:-/tmp}/sqlite-scout-跨表搜索.XXXXXX")"
database="$demo_dir/跨表搜索.sqlite"
python3 examples/cross_table_search/create_demo.py --output "$database"

# 默认搜索全部用户表；“云杉”会命中客户、订单和服务记录中的文本。
sqlite-scout search-data "$database" '云杉'

# 关键词中的 %、_ 和双引号按普通文本搜索；表名含空格时用引号包住。
sqlite-scout search-data "$database" '100%_"安全"' --table '客户 档案' --limit 10

# 可用一个不存在的关键词查看无匹配结果路径。
sqlite-scout search-data "$database" '没有这段内容'
```

`--table` 可以重复指定多个表名；不指定时搜索全部用户表。`--limit` 限制最多显示的匹配数，默认值为 100。匹配结果会显示表名、字段名、值预览和定位信息；“订单 明细”中的定位信息包含复合主键的两个字段。没有非空主键值时，命令会使用可用的 SQLite `rowid`，并标明它不是稳定的业务标识。整个搜索只读数据库。

临时数据库保留在 `$demo_dir` 中，确认不再需要后可运行 `rm -rf "$demo_dir"` 删除。
