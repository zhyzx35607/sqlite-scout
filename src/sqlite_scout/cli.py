"""sqlite-scout 命令行入口。"""
from __future__ import annotations

import argparse
import csv
import html
import json
import os
import re
import sqlite3
import sys
import threading
import time
import webbrowser
from pathlib import Path
from typing import Any, Sequence
from urllib.parse import quote

from .db import DatabaseError, QueryResult, SQLiteReader, export_query_csv, format_table, result_to_csv
from .examples import create_demo_database
from .row_filter import build_select_query, export_csv, query_rows
from .group_summary import run_group_summary
from .query_notebook import QueryNotebookStore
from .query_bookmarks import QueryBookmarkStore
from .query_plan_reader import (
    format_query_plan_indexes,
    format_query_plan_interpretation,
    format_raw_query_plan,
    read_query_plan,
    read_sql_file,
    write_query_plan_markdown,
)
from .data_profile import count_column_values, profile_columns, profile_table
from .duplicate_values import find_duplicate_records, find_duplicate_values
from .related_records import record_payload, related_payload

DEFAULT_PORT = 8765


class ChineseArgumentParser(argparse.ArgumentParser):
    def __init__(self, *args: object, **kwargs: object):
        kwargs.setdefault("add_help", False)
        super().__init__(*args, **kwargs)
        self.add_argument("-h", "--help", action="help", help="显示此帮助信息并退出")

    def format_usage(self) -> str:
        return super().format_usage().replace("usage:", "用法：", 1)

    def format_help(self) -> str:
        return (
            super()
            .format_help()
            .replace("usage:", "用法：", 1)
            .replace("positional arguments:", "位置参数：")
            .replace("options:", "选项：")
        )

    def error(self, message: str) -> None:
        self.print_usage(sys.stderr)
        self.exit(2, f"{self.prog}: 错误：{message}\n")


def build_parser() -> argparse.ArgumentParser:
    parser = ChineseArgumentParser(
        prog="sqlite-scout",
        description="本地 SQLite 浏览与查询工具，可查看结构、分析字段、对比快照、导出 CSV、JSON、Markdown 或离线 HTML 数据页，并在网页中编辑单条记录",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    demo = subparsers.add_parser("demo", help="创建订单示例数据库并打开网页，体验表格常用视图")
    demo.add_argument("--database", "--path", dest="database", metavar="数据库", help="示例数据库路径（默认：examples/shop.sqlite）")
    demo.add_argument("--host", metavar="主机地址", default="127.0.0.1", help="网页监听地址（默认：127.0.0.1）")
    demo.add_argument("--port", metavar="端口", type=int, default=DEFAULT_PORT, help=f"网页端口（默认：{DEFAULT_PORT}）")
    demo.add_argument("--no-browser", action="store_true", help="不自动打开浏览器，适合脚本和服务器")

    open_cmd = subparsers.add_parser(
        "open",
        help="打开 SQLite 数据库网页并按已声明的外键浏览关联记录",
        description="打开数据库网页。记录详情可查看数据库已声明的向外引用和反向引用，并编辑具备唯一定位条件的记录。",
    )
    open_cmd.add_argument("database", metavar="数据库", help="SQLite 数据库路径")
    open_cmd.add_argument("--host", metavar="主机地址", default="127.0.0.1", help="网页监听地址（默认：127.0.0.1）")
    open_cmd.add_argument("--port", metavar="端口", type=int, default=DEFAULT_PORT, help=f"网页端口（默认：{DEFAULT_PORT}）")
    open_cmd.add_argument("--no-browser", action="store_true", help="不自动打开浏览器，适合脚本和服务器")

    related = subparsers.add_parser(
        "related",
        help="查看指定记录及其数据库声明的关联记录",
        description="按 JSON 主键或 rowid 定位记录，并查看数据库声明的外键关联记录；可选择一个关联并分页查看。",
    )
    related.add_argument("database", metavar="数据库", help="SQLite 数据库路径")
    related.add_argument("table", metavar="表名", help="记录所在表名")
    related.add_argument(
        "--key",
        required=True,
        metavar="JSON",
        help='记录定位值 JSON，例如 \'{"id": 1}\'；复合主键请提供全部字段',
    )
    related.add_argument(
        "--relation",
        metavar="关系ID",
        help="选择一个数据库外键关系查看关联记录，例如 out:0 或 in:orders:0",
    )
    related.add_argument("--page", type=int, metavar="页码", help="所选关联的页码（默认：1）")
    related.add_argument(
        "--page-size", type=int, metavar="每页行数", help="所选关联每页行数（默认：20；范围：1 到 100）"
    )

    query = subparsers.add_parser("query", help="在终端执行只读 SQL、查看计划、历史或导出结果")
    query.add_argument("database", metavar="数据库", help="SQLite 数据库路径")
    query.add_argument(
        "sql", metavar="SQL", nargs="*",
        help="SQL（默认仅允许只读语句；配合 --explain-only 可分析写入语句而不执行）",
    )
    query.add_argument("--page", metavar="页码", type=int, default=1, help="查看结果页码（默认：1）")
    query.add_argument("--page-size", metavar="每页行数", type=int, help="每页读取行数（默认：50）")
    query.add_argument("--max-rows", metavar="最大行数", type=int, help="兼容旧用法，设置每页行数")
    query.add_argument(
        "--param", action="append", default=[], metavar="名称=值",
        help="填写 SQL 命名参数 :名称 的值，可重复；整数、浮点数和 null 按 JSON 解析",
    )
    query.add_argument(
        "--export", "--csv", "--output", dest="output", metavar="文件",
        help="将完整查询结果导出到文件；CSV 中 SQL NULL 写为空单元格，与空字符串无法区分；--csv 和 --output 为兼容别名",
    )
    query.add_argument(
        "--format", choices=("csv", "json", "markdown", "md", "html"), default=None, metavar="格式",
        help="导出格式：csv、json、markdown 或 html；未指定时按文件扩展名判断，默认 csv",
    )
    header_options = query.add_mutually_exclusive_group()
    header_options.add_argument(
        "--header", dest="include_header", action="store_true", default=None,
        help="CSV 导出包含列名表头（默认）",
    )
    header_options.add_argument(
        "--no-header", dest="include_header", action="store_false", default=None,
        help="CSV 导出不包含列名表头",
    )
    query.add_argument("--title", metavar="标题", help="离线 HTML 数据页标题（默认：查询结果）")
    query.add_argument(
        "--export-columns", metavar="列名列表",
        help="离线 HTML 数据页要分享的列，按顺序用英文逗号分隔（默认：全部列）",
    )
    query.add_argument("--history", action="store_true", help="列出此数据库的历史查询")
    query.add_argument("--open", metavar="编号", type=int, help="重新执行一条历史查询")
    query.add_argument("--bookmark", metavar="名称或编号", help="在此数据库重新执行一条收藏查询")
    query.add_argument("--save-as", metavar="名称", help="执行成功后将 SQL 保存为收藏查询")
    query.add_argument("--note", metavar="备注", help="收藏查询备注，只能与 --save-as 一起使用")
    query.add_argument("--table", metavar="表名", help="从表名生成基础 SELECT 查询")
    query.add_argument("--columns", metavar="字段,字段", help="指定基础查询字段，默认选择全部字段")
    query.add_argument("--explain", action="store_true", help="执行查询前显示 SQLite 查询计划、全表扫描和索引使用情况")
    query.add_argument("--explain-only", action="store_true", help="只显示 SQLite 查询计划，不运行查询或记录历史")

    query_plan = subparsers.add_parser(
        "query-plan",
        help="只读分析 SQL 文件的查询计划，区分扫描类型并定位现有索引",
        description="只读取 SQL 文件并生成 SQLite 查询计划，不执行原查询。",
        epilog=(
            "示例（在仓库根目录运行）：\n"
            "  sqlite-scout query-plan examples/query_plan/orders.sqlite \\\n"
            "    examples/query_plan/without_index.sql --param customer_id=37"
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    query_plan.add_argument("database", metavar="数据库", help="SQLite 数据库路径")
    query_plan.add_argument("sql_file", metavar="SQL文件", help="UTF-8 编码的 SQL 文件")
    query_plan.add_argument("--markdown", metavar="输出", help="将 SQL、原始计划、中文解读和相关索引导出为 Markdown")
    query_plan.add_argument(
        "--param", action="append", default=[], metavar="名称=值",
        help="填写 SQL 命名参数 :名称 的值，可重复；整数、浮点数和 null 按 JSON 解析",
    )

    bookmarks = subparsers.add_parser("query-bookmark", help="列出、编辑或删除收藏查询")
    bookmark_commands = bookmarks.add_subparsers(dest="bookmark_command", required=True)
    bookmark_commands.add_parser("list", help="列出收藏查询")
    bookmark_edit = bookmark_commands.add_parser("edit", help="编辑收藏查询")
    bookmark_edit.add_argument("query", metavar="名称或编号", help="要编辑的收藏查询")
    bookmark_edit.add_argument("--name", metavar="名称", help="新的中文名称")
    bookmark_edit.add_argument("--sql", metavar="SQL", help="新的只读 SQL")
    bookmark_edit.add_argument("--note", metavar="备注", help="新的备注")
    bookmark_delete = bookmark_commands.add_parser("delete", help="删除收藏查询")
    bookmark_delete.add_argument("query", metavar="名称或编号", help="要删除的收藏查询")

    chart = subparsers.add_parser("chart", help="执行只读 SQL 并导出结果图表为 SVG")
    chart.add_argument("database", metavar="数据库", help="SQLite 数据库路径")
    chart.add_argument("sql", metavar="只读SQL", nargs="+", help="只读 SQL（SELECT、WITH、PRAGMA、EXPLAIN 或 VALUES）")
    chart.add_argument("--category", required=True, metavar="字段名", help="作为分类或横轴的字段")
    chart.add_argument("--value", metavar="字段名", help="作为数值的字段；计数时可以省略")
    chart.add_argument(
        "--type", choices=("bar", "line", "scatter"), default="bar", metavar="类型",
        help="图表类型：bar（柱状图）、line（折线图）或 scatter（散点图）",
    )
    chart.add_argument(
        "--aggregation", choices=("count", "sum", "average"), default="sum", metavar="方式",
        help="聚合方式：count（计数）、sum（求和，默认）或 average（平均值）",
    )
    chart.add_argument("--output", required=True, metavar="文件.svg", help="SVG 图表保存路径")
    chart.add_argument("--title", metavar="标题", help="图表标题")
    chart.add_argument("--max-rows", metavar="最大行数", type=int, default=1000, help="最多读取的结果行数（默认：1000）")

    profile = subparsers.add_parser(
        "profile",
        help="查看 SQLite 表的字段分布和数据质量",
        description="统计表行数，以及每个字段的类型、空值、唯一值、数值范围和文本常见值。",
    )
    profile.add_argument("database", metavar="数据库", help="SQLite 数据库路径")
    profile.add_argument("--table", required=True, metavar="表", help="要分析的表名")
    profile.add_argument(
        "--csv",
        metavar="文件",
        help="导出每字段一行的 UTF-8 CSV，包含空值、唯一值、范围和常见值统计",
    )

    column_profile = subparsers.add_parser(
        "column-profile",
        help="查看 SQLite 表指定字段的空值概览和常见值",
        description="精确统计指定表和字段的总行数、非空数、空值数、空值比例、非空唯一值数及常见值；不抽样、不修改数据库。",
    )
    column_profile.add_argument("database", metavar="数据库", help="SQLite 数据库路径")
    column_profile.add_argument("--table", required=True, metavar="表", help="要分析的表名")
    column_profile.add_argument(
        "--column", required=True, metavar="字段",
        help="要分析的字段名",
    )
    column_profile.add_argument(
        "--top", type=int, default=10, metavar="数量",
        help="显示的常见值数量（默认：10；只限制展示，不限制统计范围）",
    )

    value_counts = subparsers.add_parser(
        "value-counts",
        help="统计 SQLite 表指定字段的值及出现次数",
        description="统计指定字段各个值的出现次数；显示比例以整张表的总行数为分母，SQL NULL 与空文本分别展示。",
    )
    value_counts.add_argument("database", metavar="数据库", help="SQLite 数据库路径")
    value_counts.add_argument("--table", required=True, metavar="表", help="要统计的表名")
    value_counts.add_argument("--column", required=True, metavar="字段", help="要统计的字段名")
    value_counts.add_argument(
        "--top", type=_positive_search_limit, default=10, metavar="数量",
        help="最多显示的字段值数量（默认：10）；剩余行数会单独列出",
    )

    duplicate_values = subparsers.add_parser(
        "duplicate-values",
        aliases=["duplicate_values", "duplicate", "重复值"],
        help="查找 SQLite 表指定字段的重复值及记录样例",
        description="按指定表和字段统计重复值，并展示每个重复值的出现次数及记录样例。数据库以只读方式打开。",
    )
    duplicate_values.add_argument("database", metavar="数据库", help="SQLite 数据库路径")
    duplicate_values.add_argument("--table", required=True, metavar="表", help="要检查的表名")
    duplicate_values.add_argument(
        "--column", "--field", dest="column", required=True, metavar="字段",
        help="要检查的字段名（--field 为兼容别名）",
    )
    duplicate_values.add_argument(
        "--sample-limit", "--max-samples", "--samples", "--limit",
        dest="sample_limit", type=int, default=5, metavar="数量",
        help="每个重复值最多显示的记录样例数（默认：5）",
    )
    duplicate_values.add_argument(
        "--csv", "--output", dest="csv", metavar="文件",
        help="导出重复值、出现次数和记录样例的 UTF-8 CSV",
    )

    search_data = subparsers.add_parser(
        "search-data",
        help="只读搜索 SQLite 数据库中的文本内容",
        description="跨表搜索文本字段，显示匹配表、字段、值预览和可用定位信息；rowid 定位不是稳定业务标识。数据库以只读方式打开。",
    )
    search_data.add_argument("database", metavar="数据库", help="SQLite 数据库路径")
    search_data.add_argument("keyword", metavar="关键词", help="要搜索的文本")
    search_data.add_argument(
        "--table", action="append", metavar="表名",
        help="只搜索指定表；可重复指定，默认搜索全部用户表",
    )
    search_data.add_argument(
        "--limit", type=_positive_search_limit, default=100, metavar="数量",
        help="最多显示的匹配数（默认：100；达到上限时会提示结果可能不完整）",
    )

    duplicate_records = subparsers.add_parser(
        "duplicate-records",
        aliases=["duplicate-record", "重复记录"],
        help="按字段组合查找重复记录并展示完整组内原始行",
        description=(
            "按一个或多个字段分组，展示重复键、出现次数和完整组内原始行。"
            "多个 NULL 值会归为同一组；文本按 BINARY 规则区分大小写，A 与 a 分属不同组。"
            "原始行优先用非空声明主键定位；没有可靠显式主键时会明确说明，且不会伪造 ID。"
            "数据库以只读方式打开。"
        ),
    )
    duplicate_records.add_argument("database", metavar="数据库", help="SQLite 数据库路径")
    duplicate_records.add_argument("--table", required=True, metavar="表", help="要检查的表名")
    duplicate_records.add_argument(
        "--field", "--column", dest="fields", action="append", required=True, metavar="字段",
        help="分组字段；可重复指定，--field 与 --column 可混用",
    )
    duplicate_records.add_argument(
        "--csv", "--output", dest="csv", metavar="文件",
        help="导出重复键、次数和完整组内原始行的 UTF-8 CSV",
    )

    duplicates = subparsers.add_parser(
        "duplicates",
        help="按一个或多个字段查找重复记录并展示完整组内原始行",
        description=(
            "按一个或多个字段分组，展示重复键、出现次数和完整组内原始行。"
            "多个 NULL 值会归为同一组；文本比较遵循字段声明的 SQLite 排序规则。"
            "原始行优先使用非空声明主键，其次使用可访问的 SQLite rowid。"
            "rowid 不是稳定业务标识；数据库以只读方式打开。"
        ),
    )
    duplicates.add_argument("database", metavar="数据库", help="SQLite 数据库路径")
    duplicates.add_argument("--table", required=True, metavar="表", help="要检查的表名")
    duplicates.add_argument(
        "--field", "--column", dest="fields", action="append", required=True, metavar="字段",
        help="分组字段；可重复指定，--field 与 --column 可混用",
    )
    duplicates.add_argument(
        "--csv", "--output", dest="csv", metavar="文件",
        help="导出重复键、次数和完整组内原始行的 UTF-8 CSV",
    )
    duplicates.add_argument(
        "--sample-limit", "--max-samples", "--samples", "--limit",
        dest="sample_limit", type=int, default=None, metavar="数量",
        help=argparse.SUPPRESS,
    )

    catalog = subparsers.add_parser(
        "data-dictionary",
        aliases=["catalog", "schema-catalog", "dictionary"],
        help="生成并搜索 SQLite 数据字典，或导出为 Markdown",
        description="列出表、字段类型、主键、默认值、索引和外键；可按表名或字段名搜索。数据库以只读方式打开。",
    )
    catalog.add_argument("database", metavar="数据库", help="SQLite 数据库路径")
    catalog.add_argument("--search", metavar="名称", help="按表名或字段名搜索，只显示匹配的表和字段")
    catalog.add_argument("--markdown", metavar="文件", help="将说明书导出为 Markdown；使用 - 可写入标准输出")

    schema_report = subparsers.add_parser(
        "schema-map",
        aliases=["schema-report"],
        help="查看 SQLite 表结构并导出 Mermaid 关系图",
        description="只读提取 SQLite 表、字段、主键、索引和外键，生成包含 Mermaid 关系图的 Markdown 报告或独立 Mermaid 文本。",
    )
    schema_report.add_argument("database", metavar="数据库", help="SQLite 数据库路径")
    schema_report.add_argument(
        "--format", choices=("markdown", "mermaid"), default="markdown",
        help="报告格式：markdown 或 mermaid（默认：markdown）",
    )
    schema_report.add_argument(
        "-o", "--output", metavar="文件",
        help="导出为 UTF-8 文件；省略或使用 - 时写入标准输出",
    )

    foreign_key_check = subparsers.add_parser(
        "foreign-key-check",
        help="只读检查数据库中的悬空外键引用",
        description="使用 SQLite 的 foreign_key_check 检查已声明外键是否存在悬空引用；数据库以只读方式打开，不会修改记录。",
    )
    foreign_key_check.add_argument("database", metavar="数据库", help="SQLite 数据库路径")

    notebook = subparsers.add_parser(
        "query-notebook",
        help="在本机保存、管理并运行只读命名参数查询",
        description=(
            "查询名称、只读 SQL 和参数说明保存在 SQLite Scout 的本机应用数据中，关闭终端后仍可使用；"
            "不会写入 run 指定的数据库。SQL 使用 :名称 表示命名参数，create/edit 用 "
            "--description 名称=中文说明 保存参数说明，run 用 --param 名称=值 绑定参数并执行。"
        ),
    )
    notebook_commands = notebook.add_subparsers(dest="notebook_command", required=True)
    notebook_commands.add_parser("list", help="列出已保存查询的名称、编号和参数说明")
    notebook_create = notebook_commands.add_parser("create", help="保存具名只读 SQL 查询及参数说明")
    notebook_create.add_argument("--name", required=True, metavar="名称", help="查询名称")
    notebook_create.add_argument(
        "--sql", required=True, metavar="SQL",
        help="只读 SQL 查询，命名参数写作 :名称；可用 --description 为参数补充中文说明",
    )
    notebook_create.add_argument(
        "--description", action="append", default=[], metavar="参数=说明",
        help="为 SQL 中的 :名称 填写中文说明，格式为 名称=说明；可重复使用",
    )
    notebook_edit = notebook_commands.add_parser("edit", help="修改已保存查询的名称、SQL 和参数说明")
    notebook_edit.add_argument("query", metavar="查询名称或编号", help="要编辑的查询")
    notebook_edit.add_argument("--name", required=True, metavar="名称", help="新的查询名称")
    notebook_edit.add_argument(
        "--sql", required=True, metavar="SQL",
        help="新的只读 SQL 查询，命名参数写作 :名称；可用 --description 补充说明",
    )
    notebook_edit.add_argument(
        "--description", action="append", default=[], metavar="参数=说明",
        help="为 SQL 中的 :名称 填写中文说明，格式为 名称=说明；可重复使用",
    )
    notebook_copy = notebook_commands.add_parser("copy", help="复制已保存的查询")
    notebook_copy.add_argument("query", metavar="查询名称或编号", help="要复制的查询")
    notebook_delete = notebook_commands.add_parser("delete", help="删除已保存的查询")
    notebook_delete.add_argument("query", metavar="查询名称或编号", help="要删除的查询")
    notebook_run = notebook_commands.add_parser(
        "run",
        help="绑定命名参数并在指定数据库运行已保存查询",
        description=(
            "将 --param 名称=值 绑定到已保存 SQL 中的 :名称 后执行只读查询。"
            "--csv 导出全部结果；查询定义保存在本机，不会写入指定数据库。"
        ),
    )
    notebook_run.add_argument("database", metavar="数据库", help="SQLite 数据库路径")
    notebook_run.add_argument("query", metavar="查询名称或编号", help="已保存查询的名称或编号")
    notebook_run.add_argument(
        "--param", action="append", default=[], metavar="名称=值",
        help="绑定 SQL 中 :名称 对应的值，格式为 名称=值；可重复，数值、true/false 和 null 按 JSON 解析",
    )
    notebook_run.add_argument("--csv", metavar="文件", help="将完整结果写入 CSV 文件（UTF-8）")
    notebook_run.add_argument("--max-rows", metavar="最大行数", type=int, default=1000, help="终端最多显示的结果行数（默认：1000）")

    row_filter = subparsers.add_parser("filter", help="按字段条件筛选表并导出 CSV")
    row_filter.add_argument("database", metavar="数据库", help="SQLite 数据库路径")
    row_filter.add_argument("table", metavar="表名", help="要筛选的表名")
    row_filter.add_argument("--equals", action="append", metavar="字段=值", help="添加等于条件；可重复")
    row_filter.add_argument("--contains", action="append", metavar="字段=文本", help="添加包含条件；可重复")
    row_filter.add_argument("--range", action="append", metavar="字段=下限,上限", help="添加数值范围条件，边界可留空")
    row_filter.add_argument("--date-range", action="append", metavar="字段=起始,结束", help="添加日期文本范围，按文本顺序比较，边界可留空")
    row_filter.add_argument("--null", action="append", metavar="字段", help="筛选空值；可重复")
    row_filter.add_argument("--not-null", action="append", metavar="字段", help="筛选非空值；可重复")
    row_filter.add_argument("--columns", metavar="字段,字段", help="选择展示字段，默认显示全部字段")
    row_filter.add_argument("--sort", metavar="字段", help="按字段排序，默认升序")
    row_filter.add_argument("--desc", action="store_true", help="排序时使用降序")
    row_filter.add_argument("--page", metavar="页码", type=int, default=1, help="显示页码（默认：1）")
    row_filter.add_argument("--page-size", metavar="每页行数", type=int, default=25, help="每页显示行数（默认：25）")
    row_filter.add_argument("--csv", metavar="文件", help="导出全部筛选结果为 UTF-8 CSV，不受分页限制")

    summarize = subparsers.add_parser("summarize", help="按字段分组统计表格并导出 CSV")
    summarize.add_argument("database", metavar="数据库", help="SQLite 数据库路径")
    summarize.add_argument("table", metavar="表名", help="要汇总的表名")
    summarize.add_argument(
        "--group-by", action="append", required=True, metavar="字段",
        help="分组字段，可重复一次以按两个字段分组",
    )
    summarize.add_argument("--count", action="store_true", help="统计每组记录数")
    summarize.add_argument(
        "--count-non-null", action="append", default=[], metavar="字段",
        help="统计字段非空数量，可重复使用",
    )
    summarize.add_argument(
        "--sum", dest="sum_fields", action="append", default=[], metavar="字段",
        help="计算字段合计，可重复使用",
    )
    summarize.add_argument(
        "--avg", dest="avg_fields", action="append", default=[], metavar="字段",
        help="计算字段平均值，可重复使用",
    )
    summarize.add_argument("--csv", metavar="文件", help="导出完整汇总结果为 CSV")
    summarize.add_argument("--show-sql", action="store_true", help="同时显示生成并执行的 SQL")

    diff = subparsers.add_parser(
        "diff",
        aliases=["database-compare", "数据库对比"],
        help="只读比较两个 SQLite 数据库的结构和记录差异",
    )
    diff.add_argument("before", metavar="变化前数据库", help="变化前的数据库文件")
    diff.add_argument("after", metavar="变化后数据库", help="变化后的数据库文件")
    diff.add_argument("--csv", metavar="文件", help="导出逐字段前后值 CSV（UTF-8）")
    diff.add_argument("--html", metavar="文件", help="导出离线 HTML 报告")
    diff.add_argument("--table", metavar="表", action="append", help="只比较指定表；可重复使用")
    diff.add_argument(
        "--key",
        action="append",
        metavar="表=字段[,字段...]",
        help="为表指定唯一关联字段（可为复合键）；可重复使用",
    )

    table_compare = subparsers.add_parser(
        "compare",
        aliases=["table-compare"],
        help="按唯一键比较两份 SQLite 快照中的表数据",
        description="列出指定表的新增、删除和修改记录。唯一键在两份快照中都必须非空且唯一。CSV 中的 SQL NULL 标记为“（SQL NULL）”。",
    )
    table_compare.add_argument("before", metavar="变化前数据库", help="变化前的 SQLite 文件")
    table_compare.add_argument("after", metavar="变化后数据库", help="变化后的 SQLite 文件")
    table_compare.add_argument("--table", required=True, metavar="表", help="变化前快照中要比较的表名")
    table_compare.add_argument(
        "--after-table", metavar="表", help="变化后快照中的对应表名，默认与 --table 相同",
    )
    table_compare.add_argument(
        "--key", required=True, metavar="字段[,字段...]",
        help="唯一键字段；复合键用逗号分隔，如 --key 地区,编号",
    )
    table_compare.add_argument(
        "--type", dest="change_type", choices=("新增", "删除", "修改"),
        metavar="类型", help="只显示并导出一种差异类型，默认显示全部",
    )
    table_compare.add_argument("--csv", metavar="文件", help="导出差异 CSV（UTF-8；SQL NULL 标记为“（SQL NULL）”）")

    table_data_diff = subparsers.add_parser(
        "diff-data",
        aliases=["table-data-diff"],
        help="比较两份 SQLite 数据库中指定表的数据差异",
        description="默认按两侧一致的声明主键比较同名表，也可用 --key 指定共有、非 NULL 且唯一的比较键。只读显示变化后相对变化前的新增、删除和修改，区分 NULL 与空字符串。",
    )
    table_data_diff.add_argument("before", metavar="变化前数据库", help="变化前的 SQLite 文件")
    table_data_diff.add_argument("after", metavar="变化后数据库", help="变化后的 SQLite 文件")
    table_data_diff.add_argument("--table", metavar="表名", help="两份数据库中同名的表；默认自动使用两侧一致的声明主键作为比较键")
    table_data_diff.add_argument("--before-table", metavar="表名", help="变化前数据库中的表名（兼容旧用法）")
    table_data_diff.add_argument("--after-table", metavar="表名", help="变化后数据库中的表名（兼容旧用法）")
    table_data_diff.add_argument(
        "--key", action="append", metavar="字段[,字段...]",
        help="显式指定任意共有字段作为比较键，可重复或用逗号指定组合键；各侧键值须非 NULL 且唯一，默认使用两侧一致的声明主键",
    )
    table_data_diff.add_argument(
        "--column", "--columns", action="append", dest="columns", metavar="字段",
        help="参与比较的公共字段，可重复或用逗号分隔；默认比较除比较键外的全部公共字段",
    )
    table_data_diff.add_argument(
        "--type", dest="change_type", choices=("新增", "删除", "修改"),
        metavar="类型", help="终端和 CSV/Markdown 仅显示该类型；HTML 以该类型作为初始筛选，默认显示全部",
    )
    table_data_diff.add_argument(
        "--limit", type=_non_negative_diff_limit, default=None, metavar="数量",
        help="最多显示和导出的差异记录数；默认显示全部；不影响两侧行数和差异汇总，0 表示不显示明细",
    )
    table_data_diff.add_argument("--csv", metavar="文件", help="导出逐字段前后值 CSV（UTF-8）")
    table_data_diff.add_argument("--markdown", "--md", metavar="文件", help="导出 Markdown 差异报告（UTF-8）")
    table_data_diff.add_argument("--html", metavar="文件", help="导出可离线浏览的 HTML 差异报告")

    schema_compare = subparsers.add_parser(
        "schema-compare",
        aliases=["结构对比"],
        help="只读比较两个 SQLite 数据库的表结构和索引",
        description="比较两份数据库的表、字段、声明类型和索引差异；可用 --table 限定同名表，并导出 CSV、Markdown 或离线 HTML 报告。",
    )
    schema_compare.add_argument("before", metavar="基准数据库", help="作为基准的 SQLite 文件")
    schema_compare.add_argument("after", metavar="对比数据库", help="用于比较的 SQLite 文件")
    schema_compare.add_argument(
        "--table", metavar="表名", action="append",
        help="只比较指定表；可重复使用，默认比较所有表",
    )
    schema_compare.add_argument("--csv", metavar="文件", help="导出结构差异 CSV（UTF-8）")
    schema_compare.add_argument("--html", metavar="文件", help="导出离线 HTML 审阅报告")
    schema_compare.add_argument("--markdown", "--md", metavar="文件", help="导出 Markdown 结构差异报告（UTF-8）")

    schema_diff = subparsers.add_parser(
        "schema-diff",
        help="只读比较两份 SQLite 中指定表的结构变化",
        description="按变化前到变化后的方向比较同名表声明的字段和索引结构；不读取业务行、不生成迁移 SQL，也不修改数据库。",
    )
    schema_diff.add_argument("before", metavar="变化前数据库", help="变化前的 SQLite 文件")
    schema_diff.add_argument("after", metavar="变化后数据库", help="变化后的 SQLite 文件")
    schema_diff.add_argument("--table", metavar="表名", required=True, help="两份数据库中要比较的同名表")

    diagram = subparsers.add_parser(
        "schema-diagram",
        aliases=["diagram", "关系图"],
        help="浏览或导出 SQLite 数据库结构图",
        description="查看包含表、字段、索引和外键关系的 SQLite 结构图；无外键的表也会独立显示。",
    )
    diagram.add_argument("database", metavar="数据库", help="SQLite 数据库路径")
    diagram_format = diagram.add_mutually_exclusive_group()
    diagram_format.add_argument("--html", metavar="文件", help="导出可离线浏览的 HTML 文件")
    diagram_format.add_argument("--svg", metavar="文件", help="导出 SVG 矢量图文件")
    diagram.add_argument(
        "--table",
        metavar="表名",
        help="打开网页或 HTML 时定位并展开指定表",
    )
    diagram.add_argument("--host", metavar="主机地址", default="127.0.0.1", help="网页监听地址（默认：127.0.0.1）")
    diagram.add_argument("--port", metavar="端口", type=int, default=DEFAULT_PORT, help=f"网页端口（默认：{DEFAULT_PORT}）")
    diagram.add_argument("--no-browser", action="store_true", help="不自动打开浏览器，适合脚本和服务器")

    table_json = subparsers.add_parser(
        "export-table-json",
        help="将 SQLite 指定表导出为 JSON 文件",
        description="将指定 SQLite 表的全部记录导出为 UTF-8 JSON 数组，保留字段名；空表导出为 []。",
    )
    table_json.add_argument("database", metavar="数据库", help="SQLite 数据库路径")
    table_json.add_argument("table", metavar="表名", help="要导出的表名")
    table_json.add_argument("output", metavar="输出文件", help="JSON 文件保存路径")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        if args.command == "query":
            return _query(args)
        if args.command == "related":
            return _related(args)
        if args.command == "query-plan":
            return _query_plan(args)
        if args.command == "chart":
            return _chart(args)
        if args.command == "profile":
            return _profile(args)
        if args.command == "column-profile":
            return _column_profile(args)
        if args.command == "value-counts":
            return _value_counts(args)
        if args.command in {"duplicate-values", "duplicate_values", "duplicate", "重复值"}:
            return _duplicate_values(args)
        if args.command == "duplicates":
            return _duplicates(args)
        if args.command == "search-data":
            return _search_data(args)
        if args.command in {"duplicate-records", "duplicate-record", "重复记录"}:
            return _duplicate_records(args)
        if args.command in {"catalog", "schema-catalog", "data-dictionary", "dictionary"}:
            return _schema_catalog(args)
        if args.command in {"schema-map", "schema-report"}:
            return _schema_report(args)
        if args.command == "foreign-key-check":
            return _foreign_key_check(args)
        if args.command == "query-notebook":
            return _query_notebook(args)
        if args.command == "query-bookmark":
            return _query_bookmark(args)
        if args.command == "filter":
            return _filter(args)
        if args.command == "summarize":
            return _summarize(args, parser)
        if args.command in {"diff", "database-compare", "数据库对比"}:
            from .database_compare import compare_databases, format_summary, write_csv, write_html
            result = compare_databases(args.before, args.after, tables=args.table, key_specs=args.key)
            print(format_summary(result))
            if args.csv:
                path = write_csv(result, args.csv)
                print(f"\n已导出差异 CSV：{path}")
            if args.html:
                path = write_html(result, args.html)
                print(f"\n已导出离线 HTML 报告：{path}")
            return 0
        if args.command in {"table-compare", "compare"}:
            return _table_compare(args)
        if args.command in {"diff-data", "table-data-diff"}:
            return _table_data_diff(args)
        if args.command in {"schema-compare", "结构对比"}:
            return _schema_compare(args)
        if args.command == "schema-diff":
            return _schema_diff(args)
        if args.command in {"关系图", "diagram", "schema-diagram"}:
            return _relationship_diagram(args)
        if args.command == "export-table-json":
            return _export_table_json(args)
        if args.command == "demo":
            database = Path(args.database) if args.database else Path("examples") / "shop.sqlite"
            path = create_demo_database(database)
            print(f"示例数据库已就绪：{path}")
            return _open(path, args.host, args.port, args.no_browser)
        if args.command == "open":
            return _open(Path(args.database), args.host, args.port, args.no_browser)
    except KeyError as exc:
        print(f"错误：{exc.args[0]}", file=sys.stderr)
        return 2
    except (DatabaseError, OSError, RuntimeError, ValueError, sqlite3.Error) as exc:
        print(f"错误：{exc}", file=sys.stderr)
        return 2
    return 0


def _related(args: argparse.Namespace) -> int:
    try:
        key = json.loads(args.key)
    except json.JSONDecodeError as exc:
        raise ValueError(f"--key 必须是有效的 JSON 对象（解析失败，位置 {exc.pos}）") from exc
    if not isinstance(key, dict):
        raise ValueError("--key 必须是 JSON 对象")
    if args.relation is None and (args.page is not None or args.page_size is not None):
        raise ValueError("--page 和 --page-size 只能与 --relation 一起使用")

    with SQLiteReader(args.database) as reader:
        payload = record_payload(
            reader.connection,
            args.table,
            key,
            db_path=args.database,
        )
        relationships = [
            relation
            for relation in payload["relationships"]
            if relation.get("source") == "database"
        ]
        if args.relation is not None:
            if args.page is None:
                page = 1
            else:
                page = args.page
            page_size = 20 if args.page_size is None else args.page_size
            selected = next(
                (relation for relation in relationships if relation["id"] == args.relation),
                None,
            )
            if selected is None:
                raise KeyError("找不到指定的数据库外键关系")
            relationships = [selected]
        else:
            page = 1
            page_size = 20

        print(f"表：{payload['table']}")
        print(f"记录定位：{json.dumps(payload['record_key'], ensure_ascii=False, sort_keys=True)}")
        print("记录字段：")
        record_result = QueryResult(
            ["字段", "值"],
            [[column, payload["values"].get(column)] for column in payload["columns"]],
        )
        print(format_table(record_result))

        if not relationships:
            print("\n没有已声明的数据库外键关联。")
            return 0

        print("\n数据库关联：")
        for relation in relationships:
            direction = (
                "当前记录引用"
                if relation.get("direction") == "outgoing"
                else "引用当前记录"
            )
            table = relation["table"]
            print(
                f"\n{direction}：{table}（{relation.get('count', 0)} 条记录；"
                f"关系ID：{relation['id']}）"
            )
            mappings = relation.get("columns") or []
            mapping_text = "；".join(
                f"{item.get('record_column', '')} → {item.get('related_column', '')}"
                for item in mappings
            )
            if mapping_text:
                print(f"字段映射：{mapping_text}")

            first_page = related_payload(
                reader.connection,
                args.table,
                payload["record_key"],
                relation["id"],
                page=page,
                page_size=page_size,
                db_path=args.database,
            )
            rows = list(first_page["rows"])
            total = int(first_page["total"])
            if args.relation is not None:
                if total == 0:
                    print("关联记录：没有匹配的关联记录")
                else:
                    print(
                        f"关联记录：共 {total} 条记录；第 {first_page['page']} 页 / "
                        f"共 {first_page['pages']} 页，每页 {first_page['page_size']} 条"
                    )
            elif total > len(rows):
                print(f"关联记录：共 {total} 条记录，已显示 {len(rows)} 条（已截断）")
            else:
                print(f"关联记录：共 {total} 条记录")
            related_result = QueryResult(
                list(first_page["columns"]),
                [[row.get(column) for column in first_page["columns"]] for row in rows],
            )
            print(format_table(related_result))
    return 0


def _schema_compare(args: argparse.Namespace) -> int:
    from .schema_compare import SchemaCompareError, compare_databases, format_report, write_csv, write_html
    from .schema_compare.markdown import write_markdown

    source_paths = {
        Path(args.before).expanduser().resolve(),
        Path(args.after).expanduser().resolve(),
    }
    output_paths = [
        Path(output).expanduser().resolve()
        for output in (args.csv, args.html, args.markdown)
        if output
    ]
    if len(set(output_paths)) != len(output_paths):
        raise ValueError("各格式报告必须使用不同的导出路径")
    for output_index, output_path in enumerate(output_paths):
        if output_path.exists() and any(
            previous_path.exists() and output_path.samefile(previous_path)
            for previous_path in output_paths[:output_index]
        ):
            raise ValueError("各格式报告必须使用不同的导出路径")
        if output_path in source_paths:
            raise ValueError("报告导出路径不能覆盖任一源数据库文件")

    try:
        result = compare_databases(args.before, args.after, tables=args.table)
    except SchemaCompareError as exc:
        print(f"结构比较失败：{exc}", file=sys.stderr)
        return 2
    print(format_report(result))
    if args.csv:
        path = write_csv(result, args.csv)
        print(f"\n已导出结构差异 CSV：{path}")
    if args.html:
        path = write_html(result, args.html)
        print(f"\n已导出离线结构对比报告：{path}")
    if args.markdown:
        path = write_markdown(result, args.markdown)
        print(f"\n已导出 Markdown 结构对比报告：{path}")
    return 0


def _schema_diff(args: argparse.Namespace) -> int:
    from .schema_compare import SchemaCompareError, compare_databases, format_report

    try:
        result = compare_databases(args.before, args.after, tables=[args.table])
    except SchemaCompareError as exc:
        print(f"结构比较失败：{exc}", file=sys.stderr)
        return 2
    print(format_report(result))
    return 0


def _table_compare(args: argparse.Namespace) -> int:
    from .row_compare import RowCompareError, compare_rows

    key_columns = [part.strip() for part in args.key.split(",") if part.strip()]
    if not key_columns:
        raise RowCompareError("请至少指定一个唯一键字段。")

    result = compare_rows(
        args.before, args.after, args.table, key_columns, after_table=args.after_table
    )
    records = [
        record for record in result["records"]
        if args.change_type is None or record["status"] == args.change_type
    ]
    counts = result["counts"]
    print("SQLite 表数据对比")
    print(f"变化前：{result['before']}")
    print(f"变化后：{result['after']}")
    print(f"表：{result['table']} → {result['after_table']}；唯一键：{', '.join(result['key_columns'])}")
    print(f"共同字段（比较范围）：{', '.join(result['common_columns']) or '（无）'}")
    print(f"仅变化前有：{', '.join(result['before_only_columns']) or '（无）'}")
    print(f"仅变化后有：{', '.join(result['after_only_columns']) or '（无）'}")
    if result["schema_warning"]:
        print(f"结构差异提示：{result['schema_warning']}")
        for change in result["schema_changes"]:
            before_definition = (
                "（无）"
                if change["before"] is None
                else json.dumps(change["before"], ensure_ascii=False)
            )
            after_definition = (
                "（无）"
                if change["after"] is None
                else json.dumps(change["after"], ensure_ascii=False)
            )
            print(
                f"  {change['kind']}：{change['column']}；"
                f"变化前 {before_definition} → 变化后 {after_definition}"
            )
    print(f"差异总数：新增 {counts['新增']}，删除 {counts['删除']}，修改 {counts['修改']}")
    if args.change_type:
        print(f"当前筛选：{args.change_type}（{len(records)} 条）")

    if not records:
        print("（没有符合条件的差异）")
    for record in records:
        key_text = json.dumps(record["key"], ensure_ascii=False, default=_table_compare_json_value)
        print(f"\n【{record['status']}】唯一键 {key_text}")
        for change in record["changes"]:
            if record["before"] is None:
                before_text = "（该行不存在）"
            else:
                before_text = _table_compare_display(change["before"])
            if record["after"] is None:
                after_text = "（该行不存在）"
            else:
                after_text = _table_compare_display(change["after"])
            print(f"  {change['column']}：{before_text} → {after_text}")

    if args.csv:
        destination = Path(args.csv).expanduser().resolve()
        input_paths = {
            Path(args.before).expanduser().resolve(),
            Path(args.after).expanduser().resolve(),
        }
        if destination in input_paths or (
            destination.exists() and any(destination.samefile(path) for path in input_paths)
        ):
            raise ValueError("CSV 路径不能覆盖变化前或变化后的数据库文件。")
        destination.parent.mkdir(parents=True, exist_ok=True)
        with destination.open("w", encoding="utf-8-sig", newline="") as handle:
            writer = csv.writer(handle)
            writer.writerow(["变化类型", "唯一键", "字段", "变化前", "变化后"])
            for record in records:
                key_text = json.dumps(record["key"], ensure_ascii=False, default=_table_compare_json_value)
                for change in record["changes"]:
                    before_value = "（该行不存在）" if record["before"] is None else _table_compare_csv_value(change["before"])
                    after_value = "（该行不存在）" if record["after"] is None else _table_compare_csv_value(change["after"])
                    writer.writerow(
                        [record["status"], key_text, change["column"], before_value, after_value]
                    )
        print(f"\n已导出差异 CSV：{destination}")
    return 0


def _table_data_diff(args: argparse.Namespace) -> int:
    from .table_data_diff import TableDataDiffError, compare_tables

    if args.table:
        if args.before_table or args.after_table:
            raise TableDataDiffError("--table 不能与 --before-table 或 --after-table 同时使用。")
        before_table = after_table = args.table
    elif args.before_table and args.after_table:
        before_table, after_table = args.before_table, args.after_table
    else:
        raise TableDataDiffError("请使用 --table 指定同名表，或同时指定 --before-table 和 --after-table。")

    key_columns = None
    if args.key:
        key_columns = [
            part.strip()
            for value in args.key
            for part in value.split(",")
            if part.strip()
        ]
        if not key_columns:
            raise TableDataDiffError("请至少指定一个比较键字段。")
    columns = None
    if args.columns:
        columns = [
            part.strip()
            for value in args.columns
            for part in value.split(",")
            if part.strip()
        ]
        if not columns:
            raise TableDataDiffError("请至少指定一个参与比较的字段。")

    result = compare_tables(
        args.before,
        args.after,
        before_table,
        after_table,
        key_columns,
        columns=columns,
    )
    filtered_records = [
        record for record in result["records"]
        if args.change_type is None or record["status"] == args.change_type
    ]
    limit = getattr(args, "limit", None)
    truncated = limit is not None and len(filtered_records) > limit
    records = filtered_records[:limit] if limit is not None else filtered_records
    print("SQLite 表数据差异")
    print(f"变化前：{result['before']}")
    print(f"变化后：{result['after']}")
    print(f"表：{result['before_table']} → {result['after_table']}；比较键：{', '.join(result['key_columns'])}")
    print(f"记录总数：变化前 {result['before_count']}，变化后 {result['after_count']}")
    compared_columns = result.get("compare_columns", result["common_columns"])
    print(f"参与比较的公共字段：{', '.join(compared_columns) or '（无）'}")
    counts = result["counts"]
    print(f"差异总数：新增 {counts['新增']}，删除 {counts['删除']}，修改 {counts['修改']}")
    if args.change_type:
        print(f"当前筛选：{args.change_type}（{len(filtered_records)} 条）")
    if truncated:
        print(f"明细已截断，仅显示前 {limit} 条，汇总仍按全部差异统计。")
    if not filtered_records:
        if not any(counts.values()):
            print("数据一致")
        else:
            print("（没有符合当前筛选条件的差异）")
    for record in records:
        key_text = json.dumps(record["key"], ensure_ascii=False, default=_table_compare_json_value)
        print(f"\n【{record['status']}】比较键 {key_text}")
        for change in record["changes"]:
            if record["before"] is None:
                before_text = "（该行不存在）"
            else:
                before_text = "（空字符串）" if change["before"] == "" else _table_compare_display(change["before"])
            if record["after"] is None:
                after_text = "（该行不存在）"
            else:
                after_text = "（空字符串）" if change["after"] == "" else _table_compare_display(change["after"])
            print(f"  {change['column']}：{before_text} → {after_text}")

    input_paths = [Path(args.before).expanduser().resolve(), Path(args.after).expanduser().resolve()]
    output_paths = [
        Path(output).expanduser().resolve()
        for output in (args.csv, args.markdown, args.html)
        if output
    ]
    if len(set(output_paths)) != len(output_paths):
        raise ValueError("CSV、Markdown 和 HTML 报告必须使用不同的导出路径。")
    for output_index, destination in enumerate(output_paths):
        if destination in input_paths or (
            destination.exists()
            and any(
                path.exists() and destination.samefile(path)
                for path in input_paths + output_paths[:output_index]
            )
        ):
            raise ValueError("报告路径不能覆盖变化前或变化后的数据库，也不能重复使用导出路径。")

    if args.csv:
        destination = Path(args.csv).expanduser().resolve()
        destination.parent.mkdir(parents=True, exist_ok=True)
        with destination.open("w", encoding="utf-8-sig", newline="") as handle:
            writer = csv.writer(handle)
            writer.writerow(["差异类型", "比较键", "字段", "变化前", "变化后"])
            for record in records:
                key_text = json.dumps(record["key"], ensure_ascii=False, default=_table_compare_json_value)
                if not record["changes"]:
                    writer.writerow([record["status"], key_text, "", "", ""])
                    continue
                for change in record["changes"]:
                    before_value = (
                        "（该行不存在）"
                        if record["before"] is None
                        else _table_compare_csv_value(change["before"])
                    )
                    after_value = (
                        "（该行不存在）"
                        if record["after"] is None
                        else _table_compare_csv_value(change["after"])
                    )
                    writer.writerow([record["status"], key_text, change["column"], before_value, after_value])
        print(f"\n已导出差异 CSV：{destination}")
    if args.markdown:
        destination = Path(args.markdown).expanduser().resolve()
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_text(
            _table_data_diff_markdown(
                result,
                records,
                args.change_type,
                limit if truncated else None,
            ),
            encoding="utf-8",
        )
        print(f"\n已导出 Markdown 差异报告：{destination}")
    if args.html:
        from .table_data_diff.offline import write_html

        html_records = result["records"][:limit] if limit is not None else result["records"]
        html_truncated = limit is not None and len(result["records"]) > limit
        destination = write_html(
            result,
            html_records,
            args.html,
            args.change_type,
            truncation_limit=limit if html_truncated else None,
        )
        print(f"\n已导出离线 HTML 差异报告：{destination}")
    return 0


def _table_data_diff_markdown(
    result: dict[str, Any],
    records: list[dict[str, Any]],
    change_type: str | None,
    truncation_limit: int | None = None,
) -> str:
    counts = result["counts"]
    lines = [
        "# SQLite 表数据差异报告",
        "",
        f"- 变化前：{_table_data_diff_markdown_text(result['before'])}",
        f"- 变化后：{_table_data_diff_markdown_text(result['after'])}",
        f"- 表：{_table_data_diff_markdown_text(result['before_table'])} → "
        f"{_table_data_diff_markdown_text(result['after_table'])}",
        f"- 比较键：{_table_data_diff_markdown_text(', '.join(result['key_columns']))}",
        f"- 记录总数：变化前 {result['before_count']}，变化后 {result['after_count']}",
        f"- 参与比较的公共字段：{_table_data_diff_markdown_text(', '.join(result.get('compare_columns', result['common_columns'])) or '（无）')}",
        f"- 差异总数：新增 {counts['新增']}，删除 {counts['删除']}，修改 {counts['修改']}",
    ]
    if change_type:
        lines.append(f"- 当前筛选：{_table_data_diff_markdown_text(change_type)}")
    if truncation_limit is not None:
        lines.append(
            f"- 明细：已截断，仅显示前 {truncation_limit} 条，汇总仍按全部差异统计"
        )
    if not records:
        if truncation_limit is None:
            lines.extend(["", "数据一致。" if not any(counts.values()) else "当前筛选下没有符合条件的差异。"])
        return "\n".join(lines) + "\n"

    lines.extend(
        [
            "",
            "| 差异类型 | 比较键值 | 字段 | 变化前 | 变化后 |",
            "| --- | --- | --- | --- | --- |",
        ]
    )
    for record in records:
        key_value = json.dumps(
            record["key"], ensure_ascii=False, default=_table_compare_json_value
        )
        changes = record["changes"] or [{"column": "（无非键字段）"}]
        for change in changes:
            if not record["changes"]:
                before_value = "**（该行不存在）**" if record["before"] is None else "**（该行存在）**"
                after_value = "**（该行不存在）**" if record["after"] is None else "**（该行存在）**"
            else:
                before_value = (
                    "**（该行不存在）**"
                    if record["before"] is None
                    else _table_data_diff_markdown_value(change["before"])
                )
                after_value = (
                    "**（该行不存在）**"
                    if record["after"] is None
                    else _table_data_diff_markdown_value(change["after"])
                )
            row = [
                _table_data_diff_markdown_text(record["status"]),
                _table_data_diff_markdown_text(key_value),
                _table_data_diff_markdown_text(change["column"]),
                before_value,
                after_value,
            ]
            lines.append("| " + " | ".join(row) + " |")
    return "\n".join(lines) + "\n"


def _table_data_diff_markdown_value(value: object) -> str:
    if value is None:
        return "**（SQL NULL）**"
    if value == "":
        return "**（空字符串）**"
    if isinstance(value, bytes):
        value = f"0x{value.hex()}"
    return _table_data_diff_markdown_text(value)


def _table_data_diff_markdown_text(value: object) -> str:
    text = html.escape(str(value), quote=False)
    for character in "\\`*_{}[]()#+-.!|":
        text = text.replace(character, f"\\{character}")
    return text.replace("\r\n", "<br>").replace("\n", "<br>").replace("\r", "<br>")


def _table_compare_display(value: object) -> str:
    if value is None:
        return "（SQL NULL）"
    if isinstance(value, bytes):
        return f"0x{value.hex()}"
    return str(value)


def _table_compare_csv_value(value: object) -> object:
    if isinstance(value, bytes):
        return value.hex()
    return "（SQL NULL）" if value is None else value


def _table_compare_json_value(value: object) -> object:
    if isinstance(value, bytes):
        return {"bytes_hex": value.hex()}
    return str(value)


def _relationship_diagram(args: argparse.Namespace) -> int:
    from .schema_diagram import build_diagram
    from .schema_diagram.render import render_html, render_svg

    if args.table is not None and args.svg:
        raise ValueError("--table 仅适用于 --html")

    database = Path(args.database).expanduser().resolve()
    if not args.html and not args.svg:
        initial_path = "/schema-diagram/"
        if args.table:
            initial_path += f"?table={quote(args.table, safe='')}"
        return _open(database, args.host, args.port, args.no_browser, initial_path=initial_path)

    destination = Path(args.html or args.svg).expanduser().resolve()
    if destination == database or (
        destination.exists() and os.path.samefile(destination, database)
    ):
        raise ValueError("关系图导出路径不能覆盖源数据库文件")

    with SQLiteReader(database) as reader:
        diagram = build_diagram(reader.connection)

    base_url = f"http://127.0.0.1:{args.port}"

    def table_url(table: str) -> str:
        return f"{base_url}/?table={quote(table, safe='')}"

    def sql_url(table: str) -> str:
        identifier = table.replace('"', '""')
        sql = f'SELECT * FROM "{identifier}" LIMIT 100;'
        return f"{base_url}/?table={quote(table, safe='')}&sql={quote(sql, safe='')}#query-panel"

    document = (
        render_html(
            diagram,
            focus_table=args.table,
            table_url=table_url,
            sql_url=sql_url,
            # Use the chosen filename for downloads regenerated offline.
            export_base=quote(destination.stem, safe=""),
        )
        if args.html
        else render_svg(diagram, table_url=table_url, sql_url=sql_url)
    )
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_text(document, encoding="utf-8")
    print(f"已导出表关系图：{destination}")
    return 0


def _schema_catalog(args: argparse.Namespace) -> int:
    from .data_dictionary import (
        describe_data_dictionary,
        render_data_dictionary_markdown,
        search_data_dictionary,
        write_data_dictionary_markdown,
    )

    database_path = Path(args.database).expanduser().resolve()
    catalog = describe_data_dictionary(database_path)
    if args.search:
        catalog = search_data_dictionary(catalog, args.search)

    markdown = render_data_dictionary_markdown(catalog)
    if not args.markdown or args.markdown == "-":
        print(markdown, end="" if markdown.endswith("\n") else "\n")
        return 0

    destination = Path(args.markdown).expanduser().resolve()
    if destination == database_path or (
        destination.exists() and os.path.samefile(destination, database_path)
    ):
        raise ValueError("Markdown 导出路径不能覆盖源数据库文件")
    path = write_data_dictionary_markdown(catalog, destination)
    print(f"已导出 SQLite 数据字典：{path}")
    return 0


def _schema_report(args: argparse.Namespace) -> int:
    from .data_dictionary import SchemaCatalogError, describe_database, render_markdown, render_mermaid

    database = Path(args.database).expanduser().resolve()
    catalog = describe_database(database)
    document = (
        render_markdown(catalog, include_mermaid=True)
        if args.format == "markdown"
        else render_mermaid(catalog)
    )
    if not args.output or args.output == "-":
        print(document, end="" if document.endswith("\n") else "\n")
        return 0

    try:
        destination = Path(args.output).expanduser().resolve()
        _ensure_export_does_not_overwrite_database(database, destination)
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_text(document, encoding="utf-8")
    except OSError as exc:
        raise SchemaCatalogError(f"导出数据库结构报告失败：{exc}") from exc
    print(f"已导出 SQLite 数据库结构报告：{destination}")
    return 0


def _foreign_key_check(args: argparse.Namespace) -> int:
    from .foreign_key_check import inspect_foreign_keys

    with SQLiteReader(args.database) as reader:
        result = inspect_foreign_keys(reader.connection)
        print(f"数据库：{reader.path}")
        if not result["has_foreign_keys"]:
            print("没有可检查的外键。")
            return 0
        if result["violation_count"]:
            print(f"发现 {result['violation_count']} 条外键引用错误。")
        else:
            print(
                f"检查了 {result['foreign_key_count']} 个外键约束，"
                "未发现外键引用错误。"
            )

        for table in result["tables"]:
            if not table["foreign_key_count"]:
                continue
            print(
                f"子表：{table['table']}；外键约束：{table['foreign_key_count']}；"
                f"引用错误：{table['violation_count']}"
            )
            for foreign_key in table["foreign_keys"]:
                mappings = "；".join(
                    f"子字段：{source} → 父字段：{target}"
                    for source, target in foreign_key["columns"]
                )
                print(
                    f"  外键编号：{foreign_key['id']}；目标表："
                    f"{foreign_key['target_table']}"
                )
                print(f"    字段映射：{mappings}")
                for violation in foreign_key["violations"]:
                    if violation["identity_type"] == "rowid":
                        identity = f"子行 rowid：{violation['identity']}"
                    elif violation["identity_type"] == "primary_key":
                        identity = "子行主键（WITHOUT ROWID）：" + json.dumps(
                            violation["identity"],
                            ensure_ascii=False,
                            default=_table_compare_json_value,
                        )
                    else:
                        identity = "子行定位：不可用"
                    print(f"    {identity}")
                    if violation["row"] is not None:
                        row = json.dumps(
                            violation["row"],
                            ensure_ascii=False,
                            default=_table_compare_json_value,
                        )
                        print(f"    子行字段：{row}")
                    if violation["identification_note"]:
                        print(f"    说明：{violation['identification_note']}")
    return 0


def _query_plan(args: argparse.Namespace) -> int:
    sql = read_sql_file(args.sql_file)
    parameters = _query_parameter_values(args.param)

    if args.markdown:
        database_path = Path(args.database).expanduser().resolve()
        sql_path = Path(args.sql_file).expanduser().resolve()
        destination = Path(args.markdown).expanduser().resolve()
        if destination == database_path or (
            destination.exists() and os.path.samefile(destination, database_path)
        ):
            raise ValueError("Markdown 导出路径不能覆盖源数据库文件")
        if destination == sql_path or (
            destination.exists() and os.path.samefile(destination, sql_path)
        ):
            raise ValueError("Markdown 导出路径不能覆盖 SQL 文件")

    with SQLiteReader(args.database) as reader:
        referenced_tables: set[str] = set()
        steps = read_query_plan(reader, sql, parameters, referenced_tables=referenced_tables)
        related_indexes = {
            table: reader.table_indexes(table)
            for table in reader.list_tables()
            if table in referenced_tables
        }

    print("SQLite 原始查询计划：")
    print(format_raw_query_plan(steps))
    print("\n中文解读：")
    print(format_query_plan_interpretation(steps))
    print("\n相关索引：")
    print(format_query_plan_indexes(related_indexes, steps))

    if args.markdown:
        path = write_query_plan_markdown(args.markdown, sql, steps, related_indexes)
        print(f"\n已导出查询计划 Markdown：{path}")
    return 0


def _query(args: argparse.Namespace) -> int:
    from .query_runner import QueryError, QueryHistoryStore, QueryRunner, build_select

    history = QueryHistoryStore()
    if args.history:
        if (
            args.sql
            or args.open is not None
            or args.bookmark is not None
            or args.save_as is not None
            or args.note is not None
            or args.table is not None
            or args.columns is not None
            or args.output is not None
            or args.page != 1
            or args.page_size is not None
            or args.max_rows is not None
            or args.format not in (None, "csv")
            or args.include_header is not None
            or args.export_columns is not None
            or args.title is not None
            or args.explain
            or args.explain_only
            or args.param
        ):
            raise ValueError("--history 不能与 SQL、查询来源或导出选项同时使用")
        records = history.list(args.database)
        if not records:
            print("此数据库还没有历史查询。")
            return 0
        for record in records:
            print(f"{record['id']}\t{record['created_at']}\t{record['sql']}")
        return 0

    if args.open is not None and (args.sql or args.table is not None or args.columns is not None):
        raise ValueError("--open 不能与 SQL、--table 或 --columns 同时使用")
    if args.bookmark is not None and (
        args.sql or args.open is not None or args.table is not None or args.columns is not None
    ):
        raise ValueError("--bookmark 不能与 SQL、--open、--table 或 --columns 同时使用")
    if args.bookmark is not None and args.save_as is not None:
        raise ValueError("--bookmark 不能与 --save-as 同时使用")
    if args.save_as is not None and not args.save_as.strip():
        raise ValueError("收藏名称不能为空")
    if args.note is not None and args.save_as is None:
        raise ValueError("--note 只能与 --save-as 一起使用")
    if args.bookmark is not None and not args.bookmark.strip():
        raise ValueError("收藏查询名称或编号不能为空")
    if args.table is not None and args.sql:
        raise ValueError("--table 不能与 SQL 同时使用")
    if args.columns is not None and args.table is None:
        raise ValueError("--columns 只能与 --table 同时使用")
    if args.table is not None and not args.table.strip():
        raise ValueError("--table 的表名不能为空")
    if args.output is not None and not args.output.strip():
        raise ValueError("导出文件路径不能为空")
    if args.explain_only and args.output is not None:
        raise ValueError("--explain-only 不能与查询结果导出同时使用")
    if args.explain_only and args.save_as is not None:
        raise ValueError("--explain-only 不能与 --save-as 同时使用")
    if args.format not in (None, "csv") and args.output is None:
        raise ValueError("--format 只能与 --export 或 --csv 一起使用")
    output_format = _query_export_format(args.format, args.output)
    if args.include_header is not None and (args.output is None or output_format != "csv"):
        raise ValueError("--header 和 --no-header 仅用于 CSV 文件导出")
    if output_format != "html" and (args.title is not None or args.export_columns is not None):
        raise ValueError("--title 和 --export-columns 仅用于导出离线 HTML 数据页")
    if args.page_size is not None and args.max_rows is not None:
        raise ValueError("--page-size 不能与兼容选项 --max-rows 同时使用")

    if args.bookmark is not None:
        bookmark = QueryBookmarkStore().find(args.bookmark)
        if bookmark is None:
            raise ValueError(f"找不到收藏查询：{args.bookmark}")
        statement = bookmark["sql"]
    elif args.open is not None:
        record = next(
            (item for item in history.list(args.database, limit=500) if item["id"] == args.open),
            None,
        )
        if record is None:
            raise ValueError(f"找不到此数据库的历史查询：{args.open}")
        statement = record["sql"]
    elif args.table is not None:
        columns = (
            [column.strip() for column in args.columns.split(",") if column.strip()]
            if args.columns is not None
            else None
        )
        if args.columns is not None and not columns:
            raise ValueError("--columns 至少需要一个字段名")
        statement = build_select(args.table, columns)
    elif args.sql:
        statement = " ".join(args.sql)
    elif sys.stdin.isatty():
        try:
            statement = input("SQL> ")
        except EOFError:
            raise ValueError("没有输入 SQL 查询") from None
    else:
        statement = sys.stdin.read()

    if args.page_size is not None:
        page_size = args.page_size
    elif args.max_rows is not None:
        page_size = args.max_rows
    else:
        page_size = 50
    if args.output is not None:
        _ensure_export_does_not_overwrite_database(args.database, args.output)
    parameters = _query_parameter_values(args.param)
    if args.open is not None:
        parameters = {**record.get("parameters", {}), **parameters}

    try:
        with SQLiteReader(args.database) as reader:
            runner = QueryRunner(reader)
            if args.explain or args.explain_only:
                from .query_plan_viewer import (
                    explain_query_plan,
                    format_query_plan,
                    normalize_query_plan_sql,
                )

                plan_statement, _had_explain = normalize_query_plan_sql(statement)
                plan = explain_query_plan(reader.connection, plan_statement, parameters)
                print("查询计划：")
                print(format_query_plan(plan))
                print()
                if args.explain_only:
                    return 0

            if args.output is not None:
                preview = runner.export_preview(statement, parameters=parameters)
                destination = Path(args.output).expanduser().resolve()
                print("当前查询：")
                print(statement)
                if parameters:
                    print(f"查询参数：{json.dumps(parameters, ensure_ascii=False)}")
                selected_columns = None
                if output_format == "html":
                    columns = preview["columns"]
                    selected_columns = _query_export_columns(args.export_columns, columns)
                    print("导出列：" + "、".join(columns[index] for index in selected_columns))
                print(
                    f"导出预览：共 {preview['row_count']} 行；格式：{output_format.upper()}；"
                    f"文件名：{destination.name}；保存位置：{destination}",
                    flush=True,
                )
                started = time.perf_counter()
                row_count = runner.export(
                    statement, args.output, format=output_format, parameters=parameters,
                    title=args.title or "查询结果", selected_columns=selected_columns,
                    include_header=args.include_header is not False,
                )
                elapsed_ms = (time.perf_counter() - started) * 1000
            else:
                result = runner.run(
                    statement, page=args.page, page_size=page_size, parameters=parameters
                )
    except QueryError as exc:
        _print_query_error(statement, exc)
        return 2

    history.record(statement, args.database, parameters)
    if args.save_as is not None:
        bookmark = QueryBookmarkStore().create(args.save_as, statement, args.note or "")
        print(f"已收藏查询：{bookmark['name']}\t{bookmark['id']}")
    if args.output is not None:
        print(f"已导出完整结果 {row_count} 行到：{Path(args.output).expanduser().resolve()}")
        print(f"格式：{output_format.upper()}，耗时：{elapsed_ms:.3f} 毫秒")
    else:
        print(format_table(QueryResult(result.columns, result.rows, result.has_more)))
        more = "有下一页" if result.has_more else "没有更多结果"
        print(f"第 {result.page} 页，每页 {result.page_size} 行，{more}，耗时 {result.elapsed_ms:.3f} 毫秒")
    return 0


def _query_export_format(requested: str | None, destination: str | None) -> str:
    """规范化查询结果导出格式；未指定时从文件扩展名推断。"""
    if requested is not None:
        return "markdown" if requested == "md" else requested
    suffix = Path(destination).suffix.casefold() if destination else ""
    if suffix == ".json":
        return "json"
    if suffix in {".md", ".markdown"}:
        return "markdown"
    if suffix in {".html", ".htm"}:
        return "html"
    return "csv"


def _query_export_columns(requested: str | None, columns: list[str]) -> list[int]:
    if requested is None:
        return list(range(len(columns)))
    names = [name.strip() for name in requested.split(",")]
    if not all(names):
        raise ValueError("--export-columns 中的列名不能为空")
    if len(set(names)) != len(names):
        raise ValueError("--export-columns 不能重复选择同一列")
    for name in names:
        if name not in columns:
            raise ValueError(f"查询结果中没有列：{name}")
        if columns.count(name) > 1:
            raise ValueError(f"查询结果中有多个同名列“{name}”，请先在 SQL 中用 AS 指定不同的别名")
    return [columns.index(name) for name in names]


def _print_query_error(statement: str, error: ValueError) -> None:
    location = getattr(error, "location", None)
    if location is None:
        print(f"错误：{error}", file=sys.stderr)
        return
    line_number = location["line"]
    column_number = location["column"]
    print(f"错误：{error}（第 {line_number} 行，第 {column_number} 列）", file=sys.stderr)
    lines = statement.splitlines()
    if 1 <= line_number <= len(lines):
        prefix = f"{line_number} | "
        print(prefix + lines[line_number - 1], file=sys.stderr)
        print(" " * (len(prefix) + column_number - 1) + "^", file=sys.stderr)


def _chart(args: argparse.Namespace) -> int:
    from .query_charts import render_query_chart_svg

    database = Path(args.database).expanduser().resolve()
    destination = Path(args.output).expanduser().resolve()
    if destination == database or (
        destination.exists() and os.path.samefile(destination, database)
    ):
        raise ValueError("图表导出路径不能覆盖源数据库文件")

    with SQLiteReader(database) as reader:
        result = reader.run_query(" ".join(args.sql), max_rows=args.max_rows)

    document = render_query_chart_svg(
        result.columns,
        result.rows,
        args.category,
        args.value,
        chart_type=args.type,
        title=args.title,
        aggregation=args.aggregation,
    )
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_text(document, encoding="utf-8")
    print(f"已将 {len(result.rows)} 行查询结果导出为图表：{destination}")
    if result.truncated:
        print(f"结果超过 {args.max_rows} 行，图表仅包含前 {args.max_rows} 行；可通过 --max-rows 调整。")
    return 0


def _profile(args: argparse.Namespace) -> int:
    with SQLiteReader(args.database) as reader:
        csv_path = Path(args.csv).expanduser().resolve() if args.csv else None
        if csv_path is not None and (
            csv_path == reader.path
            or (csv_path.exists() and os.path.samefile(csv_path, reader.path))
        ):
            raise ValueError("字段分析 CSV 导出路径不能覆盖源数据库文件")
        profile = profile_table(reader.connection, args.table)

    rows = []
    csv_rows = []
    for column in profile["columns"]:
        common_values = column["common_values"]
        common_text = "、".join(
            f"{_profile_value(item['value'])}（{item['count']}）" for item in common_values
        ) or "—"
        observed_types = "、".join(column["observed_types"]) or "—"
        null_ratio = float(column["null_ratio"])
        rows.append(
            [
                column["name"],
                column["type"],
                observed_types,
                column["null_count"],
                f"{null_ratio:.2%}",
                column["unique_count"],
                column["min_value"] if column["min_value"] is not None else "—",
                column["max_value"] if column["max_value"] is not None else "—",
                common_text,
            ]
        )
        csv_rows.append(
            [
                profile["table"],
                profile["row_count"],
                column["name"],
                column["type"],
                column["affinity"],
                observed_types,
                column["null_count"],
                null_ratio,
                column["unique_count"],
                column["min_value"],
                column["max_value"],
                json.dumps(common_values, ensure_ascii=False),
            ]
        )

    print(f"表：{profile['table']}，总行数：{profile['row_count']}")
    print(
        format_table(
            QueryResult(
                ["字段", "声明类型", "实际类型", "空值数", "空值比例", "唯一值数", "最小值", "最大值", "常见值"],
                rows,
            )
        )
    )
    if args.csv:
        result_to_csv(
            QueryResult(
                [
                    "表", "总行数", "字段", "声明类型", "SQLite 亲和类型", "实际类型",
                    "空值数", "空值比例", "唯一值数", "最小值", "最大值", "常见值",
                ],
                csv_rows,
            ),
            csv_path,
        )
        print(f"已导出字段分析 CSV：{csv_path}")
    return 0


def _profile_value(value: object) -> str:
    if isinstance(value, bytes):
        return value.hex()
    return str(value)


def _column_profile_value(value: object, storage_type: str, count: int) -> str:
    type_labels = {
        "integer": "整数",
        "real": "实数",
        "text": "文本",
        "blob": "二进制",
    }
    label = type_labels.get(storage_type, storage_type)
    if storage_type == "text" and value == "":
        return f"''（空字符串，{count} 次）"
    if storage_type == "text":
        display_value = json.dumps(value, ensure_ascii=False)
    elif isinstance(value, bytes):
        display_value = value.hex()
    else:
        display_value = str(value)
    return f"{label} {display_value}（{count} 次）"


def _column_profile(args: argparse.Namespace) -> int:
    with SQLiteReader(args.database) as reader:
        profile = profile_columns(
            reader.connection,
            args.table,
            columns=[args.column],
            top=args.top,
        )

    rows = []
    for column in profile["columns"]:
        rows.append(
            [
                column["name"],
                column["non_null_count"],
                column["null_count"],
                f"{column['null_ratio']:.2%}",
                column["unique_count"],
            ]
        )

    print(f"表：{profile['table']}，总行数：{profile['row_count']}")
    if profile["row_count"] == 0:
        print("数据表为空；空值比例按 0.00% 展示。")
    print(f"统计范围：指定字段精确统计（所在表共 {profile['row_count']} 行）；--top {args.top} 仅限制常见值的展示数量，不抽样。")
    print(
        format_table(
            QueryResult(
                ["字段", "非空数", "空值数（NULL）", "空值比例", "非空唯一值数"],
                rows,
            )
        )
    )
    for column in profile["columns"]:
        print(f"常见值（{column['name']}，按出现次数排序）：")
        if not column["common_values"]:
            print("  —")
            continue
        for rank, item in enumerate(column["common_values"], start=1):
            print(f"  {rank}. {_column_profile_value(item['value'], item['storage_type'], item['count'])}")
    return 0


def _value_counts_value(value: object, storage_type: str) -> str:
    if storage_type == "null" or value is None:
        return "SQL NULL"
    if storage_type == "text":
        return "''" if value == "" else json.dumps(value, ensure_ascii=False)
    if storage_type == "blob" and isinstance(value, bytes):
        return value.hex()
    return str(value)


def _value_counts(args: argparse.Namespace) -> int:
    with SQLiteReader(args.database) as reader:
        result = count_column_values(
            reader.connection,
            args.table,
            args.column,
            top=args.top,
        )

    total_rows = int(result["total_rows"])
    remaining_count = int(result["remaining_count"])
    storage_type_labels = {
        "null": "SQL NULL",
        "integer": "整数",
        "real": "实数",
        "text": "文本",
        "blob": "二进制",
    }
    rows = []
    for item in result["values"]:
        count = int(item["count"])
        storage_type = str(item["storage_type"])
        percentage = count / total_rows if total_rows else 0.0
        rows.append(
            [
                _value_counts_value(item["value"], storage_type),
                storage_type_labels.get(storage_type, storage_type),
                count,
                f"{percentage:.2%}",
            ]
        )

    shown_rows = sum(int(item["count"]) for item in result["values"])
    print(f"表：{result['table']}，字段：{result['column']}")
    print(f"总行数：{total_rows}；已展示行数：{shown_rows}；剩余未展示行数：{remaining_count}")
    if total_rows == 0:
        print("数据表为空；字段值占比按 0.00% 展示。")
    print(
        format_table(
            QueryResult(
                ["字段值", "存储类型", "出现行数", "占总行数比例"],
                rows,
            )
        )
    )
    return 0


def _duplicate_values(args: argparse.Namespace) -> int:
    with SQLiteReader(args.database) as reader:
        csv_path = Path(args.csv).expanduser().resolve() if args.csv else None
        if csv_path is not None and (
            csv_path == reader.path
            or (csv_path.exists() and os.path.samefile(csv_path, reader.path))
        ):
            raise ValueError("重复值 CSV 导出路径不能覆盖源数据库文件")
        result = find_duplicate_values(
            reader.connection,
            args.table,
            args.column,
            sample_limit=args.sample_limit,
        )

    columns = [str(column) for column in result["columns"]]
    rows = []
    csv_rows = []
    for duplicate in result["duplicates"]:
        sample_records = [
            dict(zip(columns, sample_row))
            for sample_row in duplicate["sample_rows"]
        ]
        sample_text = json.dumps(
            sample_records,
            ensure_ascii=False,
            default=_duplicate_json_value,
        )
        value = duplicate["value"]
        rows.append(
            [
                result["table"],
                result["column"],
                _duplicate_display(value),
                duplicate["count"],
                sample_text,
            ]
        )
        csv_rows.append(
            [
                result["table"],
                result["column"],
                _duplicate_display(value),
                duplicate["count"],
                sample_text,
            ]
        )

    print(f"表：{result['table']}，字段：{result['column']}")
    if not rows:
        if result["message"].startswith("表为空"):
            print("表为空，没有重复值。")
        else:
            print("没有重复值。")
    else:
        print(
            format_table(
                QueryResult(
                    ["表", "字段", "重复值", "出现次数", "记录样例"],
                    rows,
                )
            )
        )

    if csv_path is not None:
        result_to_csv(
            QueryResult(["表", "字段", "重复值", "出现次数", "记录样例"], csv_rows),
            csv_path,
        )
        print(f"已导出重复值 CSV：{csv_path}")
    return 0


def _positive_search_limit(value: str) -> int:
    try:
        limit = int(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError("数量必须是正整数") from exc
    if limit < 1:
        raise argparse.ArgumentTypeError("数量必须大于 0")
    return limit


def _non_negative_diff_limit(value: str) -> int:
    try:
        limit = int(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError("数量必须是非负整数") from exc
    if limit < 0:
        raise argparse.ArgumentTypeError("数量必须是非负整数")
    return limit


def _search_data(args: argparse.Namespace) -> int:
    from .cross_table_search import search_text

    with SQLiteReader(args.database) as reader:
        result = search_text(
            reader.connection,
            args.keyword,
            tables=args.table,
            limit=args.limit,
        )

    print(f"搜索文本：{args.keyword}")
    if not result.matches:
        print("没有找到匹配内容。")
    else:
        for match in result.matches:
            print(f"表：{match.table}；字段：{match.column}")
            print(f"值预览：{_search_value_preview(match.value)}")
            if match.locator is None:
                print("唯一定位：无唯一定位条件，无法可靠定位此行。")
            else:
                locator = json.dumps(
                    match.locator,
                    ensure_ascii=False,
                    default=_duplicate_json_value,
                )
                if match.locator_kind == "rowid":
                    print(f"唯一定位（SQLite rowid，非稳定业务标识）：{locator}")
                else:
                    print(f"唯一定位：{locator}")
    if result.truncated:
        print(f"警告：结果已达到上限（{args.limit} 条），结果可能不完整。")
    return 0


def _search_value_preview(value: object, limit: int = 160) -> str:
    if isinstance(value, bytes):
        display = value.hex()
    else:
        display = str(value)
    if len(display) > limit:
        return display[: limit - 1] + "…"
    return display


def _duplicate_records(args: argparse.Namespace) -> int:
    with SQLiteReader(args.database) as reader:
        csv_path = Path(args.csv).expanduser().resolve() if args.csv else None
        if csv_path is not None and (
            csv_path == reader.path
            or (csv_path.exists() and os.path.samefile(csv_path, reader.path))
        ):
            raise ValueError("重复记录 CSV 导出路径不能覆盖源数据库文件")
        result = find_duplicate_records(reader.connection, args.table, args.fields)

    csv_rows = []
    for duplicate in result["duplicates"]:
        records = []
        for record in duplicate["records"]:
            identified = {"原始行": record["row"]}
            if record["primary_key"] is not None:
                identified["主键"] = record["primary_key"]
            else:
                identified["定位说明"] = record["identification_note"]
            records.append(identified)
        key_text = json.dumps(
            duplicate["key"], ensure_ascii=False, default=_duplicate_json_value
        )
        records_text = json.dumps(
            records, ensure_ascii=False, default=_duplicate_json_value
        )
        csv_rows.append([result["table"], key_text, duplicate["count"], records_text])

    print(f"表：{result['table']}，分组字段：{'、'.join(result['fields'])}")
    if result["primary_key_columns"]:
        print(
            "原始行定位：非空声明主键字段 "
            f"{'、'.join(result['primary_key_columns'])}；主键值为 NULL 的行会标注为不可可靠定位。"
        )
    else:
        print("原始行定位：未声明可靠显式主键；无法保证唯一定位，不会生成替代 ID。")
    if not csv_rows:
        if result["message"].startswith("表为空"):
            print("表为空，没有重复记录。")
        else:
            print("没有重复记录。")
    else:
        print(
            f"共发现 {result['duplicate_count']} 个重复组，涉及 "
            f"{result['duplicate_row_count']} 条原始记录。"
        )
        for duplicate in result["duplicates"]:
            key_text = json.dumps(
                duplicate["key"], ensure_ascii=False, default=_duplicate_json_value
            )
            print(f"重复键：{key_text}；出现次数：{duplicate['count']}")
            for index, record in enumerate(duplicate["records"], start=1):
                if record["primary_key"] is not None:
                    locator = "主键：" + json.dumps(
                        record["primary_key"], ensure_ascii=False, default=_duplicate_json_value
                    )
                else:
                    locator = "定位说明：" + record["identification_note"]
                row_text = json.dumps(
                    record["row"], ensure_ascii=False, default=_duplicate_json_value
                )
                print(f"  - 组内第 {index} 条，{locator}；原始行：{row_text}")

    if csv_path is not None:
        result_to_csv(
            QueryResult(["表", "重复键", "出现次数", "完整组内原始行"], csv_rows),
            csv_path,
        )
        print(f"已导出重复记录 CSV：{csv_path}")
    return 0


def _duplicates(args: argparse.Namespace) -> int:
    """运行正式的多字段重复记录命令。

    ``duplicates`` 过去是 ``duplicate-values`` 的别名。仅当调用方仍传入
    旧的 ``--sample-limit``（并且只给出一个字段）时保留旧输出，其余调用
    都按重复记录组处理。
    """

    if args.sample_limit is not None:
        if len(args.fields) != 1:
            raise ValueError("兼容的样例数量选项仅支持一个分组字段")
        compatibility_args = argparse.Namespace(**vars(args))
        compatibility_args.column = args.fields[0]
        return _duplicate_values(compatibility_args)

    from .duplicates import find_duplicates

    with SQLiteReader(args.database) as reader:
        csv_path = Path(args.csv).expanduser().resolve() if args.csv else None
        if csv_path is not None and (
            csv_path == reader.path
            or (csv_path.exists() and os.path.samefile(csv_path, reader.path))
        ):
            raise ValueError("重复记录 CSV 导出路径不能覆盖源数据库文件")
        result = find_duplicates(reader.connection, args.table, args.fields)

    csv_rows = []
    print(f"表：{result['table']}，分组字段：{'、'.join(result['fields'])}")
    if not result["duplicates"]:
        if result["message"].startswith("表为空"):
            print("表为空，没有重复记录。")
        else:
            print("没有重复记录。")
    else:
        print(
            f"共发现 {result['duplicate_count']} 个重复组，涉及 "
            f"{result['duplicate_row_count']} 条原始记录。"
        )
        for duplicate in result["duplicates"]:
            key_text = json.dumps(
                duplicate["key"], ensure_ascii=False, default=_duplicate_json_value
            )
            print(f"重复键：{key_text}；出现次数：{duplicate['count']}")
            csv_records = []
            for index, record in enumerate(duplicate["records"], start=1):
                location = _duplicates_record_location(record)
                row_text = json.dumps(
                    record["row"], ensure_ascii=False, default=_duplicate_json_value
                )
                print(f"  - 组内第 {index} 条，{location}；原始行：{row_text}")
                csv_record = {"原始行": record["row"]}
                if record["locator"] is not None:
                    csv_record["定位"] = record["locator"]
                else:
                    csv_record["定位说明"] = record["identification_note"]
                csv_records.append(csv_record)
            records_text = json.dumps(
                csv_records, ensure_ascii=False, default=_duplicate_json_value
            )
            csv_rows.append(
                [result["table"], key_text, duplicate["count"], records_text]
            )

    if csv_path is not None:
        result_to_csv(
            QueryResult(["表", "重复键", "出现次数", "完整组内原始行"], csv_rows),
            csv_path,
        )
        print(f"已导出重复记录 CSV：{csv_path}")
    return 0


def _duplicates_record_location(record: dict[str, Any]) -> str:
    locator = record["locator"]
    if locator is None:
        return "定位说明：" + record["identification_note"]
    values_text = json.dumps(
        locator["values"], ensure_ascii=False, default=_duplicate_json_value
    )
    if locator["kind"] == "primary_key":
        return "主键：" + values_text
    return "SQLite rowid（非稳定业务标识）：" + values_text


def _duplicate_display(value: object) -> str:
    if value is None:
        return "NULL"
    if isinstance(value, bytes):
        return value.hex()
    return str(value)


def _duplicate_json_value(value: object) -> object:
    if isinstance(value, bytes):
        return value.hex()
    raise TypeError(f"无法导出值：{value!r}")


def _query_notebook(args: argparse.Namespace) -> int:
    store = QueryNotebookStore()
    if args.notebook_command == "list":
        queries = store.list()
        if not queries:
            print("还没有保存的查询。")
            return 0
        for query in queries:
            descriptions = query["parameter_descriptions"]
            parameters = "、".join(
                f":{name}（{descriptions[name]}）" if descriptions.get(name) else f":{name}"
                for name in query["parameter_names"]
            ) or "无参数"
            print(f"{query['name']}\t{query['id']}\t参数：{parameters}")
        return 0

    if args.notebook_command == "create":
        descriptions = _query_descriptions(args.description)
        query = store.create(args.name, args.sql, descriptions)
        print(f"已创建查询：{query['name']}\t{query['id']}")
        return 0

    query = store.find(args.query)
    if query is None:
        raise ValueError(f"找不到已保存的查询：{args.query}")

    if args.notebook_command == "edit":
        descriptions = _query_descriptions(args.description)
        updated = store.update(query["id"], args.name, args.sql, descriptions)
        if updated is None:
            raise ValueError(f"找不到已保存的查询：{args.query}")
        print(f"已更新查询：{updated['name']}\t{updated['id']}")
        return 0
    if args.notebook_command == "copy":
        copied = store.copy(query["id"])
        if copied is None:
            raise ValueError(f"找不到已保存的查询：{args.query}")
        print(f"已复制查询：{copied['name']}\t{copied['id']}")
        return 0
    if args.notebook_command == "delete":
        store.delete(query["id"])
        print(f"已删除查询：{query['name']}")
        return 0

    parameters: dict[str, object] = {}
    for specification in args.param:
        if "=" not in specification:
            raise ValueError(f"参数格式应为 名称=值：{specification}")
        name, raw_value = specification.split("=", 1)
        if not name or name in parameters:
            raise ValueError(f"参数名称为空或重复：{name}")
        try:
            value = json.loads(raw_value)
            if isinstance(value, (dict, list)):
                value = raw_value
        except json.JSONDecodeError:
            value = raw_value
        parameters[name] = value

    if args.csv:
        _ensure_export_does_not_overwrite_database(args.database, args.csv)
        with SQLiteReader(args.database) as reader:
            exported = export_query_csv(reader.connection, query["sql"], args.csv, parameters)
        print(f"已导出完整结果 {exported} 行到：{Path(args.csv).expanduser()}")
    else:
        with SQLiteReader(args.database) as reader:
            result = reader.run_query(query["sql"], max_rows=args.max_rows, parameters=parameters)
        print(format_table(result))
    return 0


def _query_bookmark(args: argparse.Namespace) -> int:
    store = QueryBookmarkStore()
    if args.bookmark_command == "list":
        bookmarks = store.list()
        if not bookmarks:
            print("还没有收藏查询。")
            return 0
        for bookmark in bookmarks:
            note = f"\t备注：{bookmark['note']}" if bookmark["note"] else ""
            print(f"{bookmark['name']}\t{bookmark['id']}{note}\t{bookmark['sql']}")
        return 0

    bookmark = store.find(args.query)
    if bookmark is None:
        raise ValueError(f"找不到收藏查询：{args.query}")

    if args.bookmark_command == "delete":
        store.delete(bookmark["id"])
        print(f"已删除收藏查询：{bookmark['name']}")
        return 0

    if args.name is None and args.sql is None and args.note is None:
        raise ValueError("编辑收藏查询时至少需要指定 --name、--sql 或 --note")
    updated = store.update(
        bookmark["id"],
        args.name if args.name is not None else bookmark["name"],
        args.sql if args.sql is not None else bookmark["sql"],
        args.note if args.note is not None else bookmark["note"],
    )
    if updated is None:
        raise ValueError(f"找不到收藏查询：{args.query}")
    print(f"已更新收藏查询：{updated['name']}\t{updated['id']}")
    return 0


def _ensure_export_does_not_overwrite_database(database: str | Path, destination: str | Path) -> None:
    """避免 CSV 导出路径意外覆盖只读打开的源数据库。"""
    database_path = Path(database).expanduser().resolve()
    destination_path = Path(destination).expanduser().resolve()
    if destination_path == database_path or (
        destination_path.exists() and os.path.samefile(destination_path, database_path)
    ):
        raise ValueError("导出路径不能覆盖源数据库文件")


def _export_table_json(args: argparse.Namespace) -> int:
    destination = Path(args.output).expanduser().resolve()
    with SQLiteReader(args.database) as reader:
        row_count = reader.export_table_json(args.table, destination)
    if row_count == 0:
        print(f"表“{args.table}”为空，已导出空数组：{destination}")
    else:
        print(f"已将表“{args.table}”的 {row_count} 行导出为 JSON：{destination}")
    return 0


def _query_descriptions(specifications: Sequence[str]) -> dict[str, str]:
    descriptions: dict[str, str] = {}
    for specification in specifications:
        if "=" not in specification:
            raise ValueError(f"参数说明格式应为 名称=说明：{specification}")
        name, description = specification.split("=", 1)
        if not name or name in descriptions:
            raise ValueError(f"参数名称为空或重复：{name}")
        descriptions[name] = description
    return descriptions


def _query_parameter_values(specifications: Sequence[str]) -> dict[str, object]:
    """将 CLI 的 名称=值 参数转换为 SQLite 可绑定值。"""
    parameters: dict[str, object] = {}
    for specification in specifications:
        if "=" not in specification:
            raise ValueError(f"参数格式应为 名称=值：{specification}")
        name, raw_value = specification.split("=", 1)
        if not name or name in parameters:
            raise ValueError(f"参数名称为空或重复：{name}")
        try:
            value = json.loads(raw_value)
            if isinstance(value, (dict, list)):
                value = raw_value
        except json.JSONDecodeError:
            value = raw_value
        parameters[name] = value
    return parameters


def _filter(args: argparse.Namespace) -> int:
    conditions = _filter_conditions(args)
    columns = [column.strip() for column in args.columns.split(",")] if args.columns else None
    with SQLiteReader(args.database) as reader:
        if args.csv:
            sql, params = build_select_query(
                reader.connection,
                args.table,
                conditions,
                columns,
                args.sort,
                args.desc,
            )
            exported = export_csv(
                reader.connection,
                args.csv,
                args.table,
                conditions,
                columns,
                args.sort,
                args.desc,
            )
            print(f"筛选 SQL：{sql}")
            print(f"参数：{params}")
            print(f"已导出完整筛选结果 {exported} 行到：{Path(args.csv).expanduser()}")
            return 0

        result = query_rows(
            reader.connection,
            args.table,
            conditions,
            columns,
            args.sort,
            args.desc,
            args.page,
            args.page_size,
        )
    print(f"筛选 SQL：{result['sql']}")
    print(f"参数：{result['params']}")
    print(
        f"符合条件 {result['total']} 行，当前第 {result['page']}/{result['pages']} 页，"
        f"显示 {len(result['rows'])} 行。"
    )
    print(format_table(QueryResult(result["columns"], result["rows"])))
    return 0


def _filter_conditions(args: argparse.Namespace) -> list[dict[str, object]]:
    conditions: list[dict[str, object]] = []
    for operation, specifications in (("eq", args.equals), ("contains", args.contains)):
        for specification in specifications or []:
            field, value = _split_field_value(specification)
            conditions.append({"field": field, "op": operation, "value": value})
    for operation, specifications in (("range", args.range), ("date_range", args.date_range)):
        for specification in specifications or []:
            field, bounds = _split_field_value(specification)
            if "," not in bounds:
                raise ValueError(f"范围条件格式应为“字段=下限,上限”：{specification}")
            minimum, maximum = bounds.split(",", 1)
            conditions.append(
                {
                    "field": field,
                    "op": operation,
                    "min": minimum or None,
                    "max": maximum or None,
                }
            )
    for operation, fields in (("is_null", args.null), ("not_null", args.not_null)):
        for field in fields or []:
            if not field.strip():
                raise ValueError("筛选字段名不能为空")
            conditions.append({"field": field.strip(), "op": operation})
    return conditions


def _split_field_value(specification: str) -> tuple[str, str]:
    if "=" not in specification:
        raise ValueError(f"筛选条件格式应为“字段=值”：{specification}")
    field, value = specification.split("=", 1)
    if not field.strip():
        raise ValueError("筛选字段名不能为空")
    return field.strip(), value


def _summarize(args: argparse.Namespace, parser: argparse.ArgumentParser) -> int:
    metrics: list[dict[str, str]] = []
    if args.count:
        metrics.append({"operation": "count"})
    metrics.extend({"operation": "count_non_null", "field": field} for field in args.count_non_null)
    metrics.extend({"operation": "sum", "field": field} for field in args.sum_fields)
    metrics.extend({"operation": "avg", "field": field} for field in args.avg_fields)
    if not metrics:
        parser.error("summarize 至少需要 --count、--count-non-null、--sum 或 --avg")
    with SQLiteReader(args.database) as reader:
        sql, result = run_group_summary(reader.connection, args.table, args.group_by, metrics)
    if args.show_sql:
        print(sql)
    if args.csv:
        result_to_csv(result, args.csv)
        print(f"已导出完整汇总结果（{len(result.rows)} 行）到：{Path(args.csv).expanduser()}")
    else:
        print(format_table(result))
    return 0


def _open(database: Path, host: str, port: int, no_browser: bool, *, initial_path: str = "/") -> int:
    # 延迟导入，确保 query 和 demo 生成数据库时不需要加载 Web 依赖。
    try:
        from .web import create_app
    except ImportError as exc:
        raise RuntimeError("网页依赖未安装，请重新执行 pip install .") from exc
    app = create_app(database)
    url_host = "127.0.0.1" if host in {"0.0.0.0", "::"} else host
    url = f"http://{url_host}:{port}{initial_path}"
    print(f"已打开数据库网页：{database.resolve()}")
    print(f"浏览器地址：{url}")
    print("网页服务运行中，按 Ctrl+C 退出；记录修改需在详情页确认。")
    if not no_browser:
        def launch_browser() -> None:
            time.sleep(0.6)
            try:
                webbrowser.open(url)
            except Exception:
                pass
        threading.Thread(target=launch_browser, daemon=True).start()
    try:
        app.run(host=host, port=port, debug=False, use_reloader=False)
    except KeyboardInterrupt:
        print("\n已退出 sqlite-scout。")
    return 0
