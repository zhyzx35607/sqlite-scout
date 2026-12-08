"""比较两个 SQLite 快照，并生成可离线查看的 HTML 报告。"""
from __future__ import annotations

import csv
import html
import json
import sqlite3
from pathlib import Path
from urllib.parse import quote
from typing import Any, Sequence


class SnapshotDiffError(RuntimeError):
    """可直接展示给用户的快照对比错误。"""


def describe_database(database: str | Path) -> dict[str, Any]:
    """返回可供选择表和匹配字段使用的数据库元信息。"""
    path = Path(database).expanduser().resolve()
    connection = _open_database(path)
    try:
        tables = []
        for name in _table_names(connection):
            columns = _table_columns(connection, name)
            tables.append(
                {
                    "name": name,
                    "columns": columns,
                    "primary_key": _primary_key(columns),
                    "count": _row_count(connection, name),
                }
            )
        return {"path": str(path), "tables": tables}
    except sqlite3.Error as exc:
        raise SnapshotDiffError(f"读取数据库失败：{exc}") from exc
    finally:
        connection.close()


def compare_databases(
    before: str | Path,
    after: str | Path,
    *,
    tables: Sequence[str] | None = None,
    key_specs: Sequence[str] | None = None,
) -> dict[str, Any]:
    """只读比较两个数据库，返回结构变化和可确定对应关系的记录变化。"""
    before_path = Path(before).expanduser().resolve()
    after_path = Path(after).expanduser().resolve()
    before_db = _open_database(before_path)
    try:
        after_db = _open_database(after_path)
    except Exception:
        before_db.close()
        raise

    try:
        before_tables = _table_names(before_db)
        after_tables = _table_names(after_db)
        all_tables = set(before_tables) | set(after_tables)
        selected = list(dict.fromkeys(tables or sorted(all_tables)))
        missing_tables = [name for name in selected if name not in all_tables]
        if missing_tables:
            raise SnapshotDiffError(f"找不到指定表：{', '.join(missing_tables)}")

        keys = _parse_key_specs(key_specs or [])
        unknown_keys = sorted(set(keys) - all_tables)
        if unknown_keys:
            raise SnapshotDiffError(f"关联键指定了不存在的表：{', '.join(unknown_keys)}")

        comparisons = []
        for name in selected:
            old_exists = name in before_tables
            new_exists = name in after_tables
            old_columns = _table_columns(before_db, name) if old_exists else []
            new_columns = _table_columns(after_db, name) if new_exists else []
            old_count = _row_count(before_db, name) if old_exists else None
            new_count = _row_count(after_db, name) if new_exists else None
            column_changes = _column_changes(old_columns, new_columns)
            if not old_exists:
                table_status = "新增表"
            elif not new_exists:
                table_status = "删除表"
            elif column_changes:
                table_status = "字段变化"
            else:
                table_status = "无结构变化"

            key_columns, key_source, key_problem = _choose_key(
                name, old_columns, new_columns, old_exists, new_exists, keys
            )
            record_changes: list[dict[str, Any]] = []
            data_note = ""
            duplicate_values: list[dict[str, str]] = []
            if not key_columns:
                data_note = key_problem or (
                    "没有可用主键或关联键；本表只展示结构和行数。"
                    f"如需比较记录，请使用 --key {name}=字段[,字段...] 指定关联键。"
                )
            else:
                old_rows = _read_rows(before_db, name) if old_exists else []
                new_rows = _read_rows(after_db, name) if new_exists else []
                old_index, problem, duplicate_values = _index_rows(old_rows, key_columns, name)
                if problem:
                    data_note = f"变化前{problem}"
                    key_columns = []
                else:
                    new_index, problem, duplicate_values = _index_rows(new_rows, key_columns, name)
                    if problem:
                        data_note = f"变化后{problem}"
                        key_columns = []
                    else:
                        record_changes = _compare_rows(
                            old_index,
                            new_index,
                            old_columns,
                            new_columns,
                            key_columns,
                        )

            comparisons.append(
                {
                    "name": name,
                    "status": table_status,
                    "before_exists": old_exists,
                    "after_exists": new_exists,
                    "before_columns": old_columns,
                    "after_columns": new_columns,
                    "column_changes": column_changes,
                    "before_count": old_count,
                    "after_count": new_count,
                    "key_columns": key_columns,
                    "key_source": key_source,
                    "key_problem": data_note,
                    "duplicate_values": duplicate_values,
                    "data_note": data_note,
                    "records": record_changes,
                }
            )
        return {"before": str(before_path), "after": str(after_path), "tables": comparisons}
    except sqlite3.Error as exc:
        raise SnapshotDiffError(f"读取数据库失败：{exc}") from exc
    finally:
        before_db.close()
        after_db.close()


def format_summary(result: dict[str, Any]) -> str:
    """生成适合终端阅读的中文摘要，并列出所有记录字段变化。"""
    added, deleted, modified = _record_totals(result)
    new_tables = sum(table["status"] == "新增表" for table in result["tables"])
    removed_tables = sum(table["status"] == "删除表" for table in result["tables"])
    altered_tables = sum(table["status"] == "字段变化" for table in result["tables"])
    lines = [
        "SQLite 快照对比",
        f"变化前：{result['before']}",
        f"变化后：{result['after']}",
        f"表：新增 {new_tables}，删除 {removed_tables}，字段变化 {altered_tables}",
        f"可比较记录变化：新增 {added}，删除 {deleted}，修改 {modified}",
    ]
    for table in result["tables"]:
        old_count = "—" if table["before_count"] is None else str(table["before_count"])
        new_count = "—" if table["after_count"] is None else str(table["after_count"])
        lines.append(f"\n【{table['status']}】{table['name']}（行数：{old_count} → {new_count}）")
        if table["column_changes"]:
            for change in table["column_changes"]:
                if change["status"] == "新增字段":
                    lines.append(f"  + 字段 {change['name']}：{_column_text(change['after'])}")
                elif change["status"] == "删除字段":
                    lines.append(f"  - 字段 {change['name']}：{_column_text(change['before'])}")
                else:
                    lines.append(
                        f"  ~ 字段 {change['name']}："
                        f"{_column_text(change['before'])} → {_column_text(change['after'])}"
                    )
        if table["key_columns"]:
            lines.append(f"  关联键：{table['key_source']}（{', '.join(table['key_columns'])}）")
            counts = _table_record_totals(table)
            lines.append(f"  记录：新增 {counts[0]}，删除 {counts[1]}，修改 {counts[2]}")
            for record in table["records"]:
                key_text = _key_text(record["key"])
                changes = "；".join(
                    f"{item['column']}：{_value_text(item['before'], item['before_missing'], item['before_row_missing'])}"
                    f" → {_value_text(item['after'], item['after_missing'], item['after_row_missing'])}"
                    for item in record["changes"]
                )
                lines.append(f"    {record['status']} {key_text}：{changes}")
        if table["data_note"]:
            lines.append(f"  {table['data_note']}")
    return "\n".join(lines)


def write_html(result: dict[str, Any], destination: str | Path) -> Path:
    """写入可脱离网络使用的报告；每条记录可展开查看逐列前后值。"""
    path = Path(destination).expanduser().resolve()
    input_paths = {Path(result["before"]).resolve(), Path(result["after"]).resolve()}
    if path in input_paths:
        raise SnapshotDiffError("HTML 报告路径不能覆盖变化前或变化后的数据库文件。")
    path.parent.mkdir(parents=True, exist_ok=True)
    added, deleted, modified = _record_totals(result)
    sections = []
    for table in result["tables"]:
        sections.append(_html_table(table))
    title = "SQLite 快照对比报告"
    document = f"""<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>{title}</title><style>
body{{font:15px/1.6 system-ui,-apple-system,"Segoe UI",sans-serif;max-width:1100px;margin:2rem auto;padding:0 1rem;color:#17212b;background:#f7f9fb}}
h1,h2{{line-height:1.25}}h1{{font-size:1.8rem}}h2{{font-size:1.25rem;margin:0}}section{{background:#fff;border:1px solid #d9e0e7;border-radius:8px;padding:1rem;margin:1rem 0}}
.meta,.muted{{color:#536273;overflow-wrap:anywhere}}.badge{{display:inline-block;border-radius:1rem;padding:.1rem .65rem;background:#e8edf2;font-size:.85rem}}
.counts{{display:flex;gap:1rem;flex-wrap:wrap;margin:.75rem 0}}.columns{{border-collapse:collapse;width:100%;margin:.75rem 0;font-size:.92rem}}
.columns th,.columns td{{border:1px solid #d9e0e7;padding:.4rem .55rem;text-align:left;vertical-align:top}}.columns th{{background:#f0f4f7}}
details{{border-top:1px solid #e4e9ee;padding:.55rem 0}}summary{{cursor:pointer}}pre{{white-space:pre-wrap;overflow-wrap:anywhere;margin:.2rem 0;font:inherit}}
.record{{margin-left:.6rem}}.change-name{{font-weight:600}}.added{{color:#176b36}}.removed{{color:#a33131}}.changed{{color:#805500}}
</style></head><body>
<h1>{title}</h1><p class="meta">变化前：{_esc(result['before'])}<br>变化后：{_esc(result['after'])}</p>
<p class="counts"><span>可比较记录新增：{added}</span><span>可比较记录删除：{deleted}</span><span>可比较记录修改：{modified}</span></p>
{''.join(sections) if sections else '<p>没有可比较的表。</p>'}
<p class="muted">报告在本地生成，不连接网络；原数据库以只读模式打开。</p></body></html>"""
    path.write_text(document, encoding="utf-8")
    return path


def write_csv(result: dict[str, Any], destination: str | Path) -> Path:
    """导出逐字段差异；表结构变化使用独立行标识。"""
    path = Path(destination).expanduser().resolve()
    input_paths = {Path(result["before"]).resolve(), Path(result["after"]).resolve()}
    if path in input_paths:
        raise SnapshotDiffError("CSV 路径不能覆盖变化前或变化后的数据库文件。")
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(["表", "变化类型", "匹配键", "字段", "变化前", "变化后"])
        for table in result["tables"]:
            for change in table["column_changes"]:
                writer.writerow(
                    [
                        table["name"],
                        change["status"],
                        "",
                        change["name"],
                        _column_text(change["before"]) if change["before"] else "",
                        _column_text(change["after"]) if change["after"] else "",
                    ]
                )
            for record in table["records"]:
                key = json.dumps(record["key"], ensure_ascii=False, sort_keys=True, default=_json_value)
                for change in record["changes"]:
                    writer.writerow(
                        [
                            table["name"],
                            record["status"],
                            key,
                            change["column"],
                            _csv_value(change["before"], change["before_missing"], change["before_row_missing"]),
                            _csv_value(change["after"], change["after_missing"], change["after_row_missing"]),
                        ]
                    )
    return path


def _open_database(path: Path) -> sqlite3.Connection:
    if not path.exists():
        raise SnapshotDiffError(f"找不到数据库文件：{path}")
    if not path.is_file():
        raise SnapshotDiffError(f"数据库路径不是文件：{path}")
    uri = f"file:{quote(path.as_posix(), safe='/:')}?mode=ro"
    try:
        connection = sqlite3.connect(uri, uri=True)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA query_only = ON")
        connection.execute("SELECT name FROM sqlite_master LIMIT 1").fetchone()
        return connection
    except sqlite3.Error as exc:
        connection = locals().get("connection")
        if connection is not None:
            connection.close()
        raise SnapshotDiffError(f"无法打开 SQLite 数据库 {path}：{exc}") from exc


def _table_names(connection: sqlite3.Connection) -> list[str]:
    rows = connection.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name"
    ).fetchall()
    return [str(row[0]) for row in rows]


def _table_columns(connection: sqlite3.Connection, table: str) -> list[dict[str, Any]]:
    rows = connection.execute(f"PRAGMA table_info({_identifier(table)})").fetchall()
    return [
        {
            "name": str(row[1]),
            "type": str(row[2] or ""),
            "notnull": bool(row[3]),
            "default": row[4],
            "pk": int(row[5]),
            "cid": int(row[0]),
        }
        for row in rows
    ]


def _row_count(connection: sqlite3.Connection, table: str) -> int:
    return int(connection.execute(f"SELECT COUNT(*) FROM {_identifier(table)}").fetchone()[0])


def _read_rows(connection: sqlite3.Connection, table: str) -> list[dict[str, Any]]:
    return [dict(row) for row in connection.execute(f"SELECT * FROM {_identifier(table)}").fetchall()]


def _identifier(value: str) -> str:
    return '"' + value.replace('"', '""') + '"'


def _parse_key_specs(specs: Sequence[str]) -> dict[str, list[str]]:
    result: dict[str, list[str]] = {}
    for spec in specs:
        if "=" not in spec:
            raise SnapshotDiffError(f"关联键格式应为 表=字段[,字段...]：{spec}")
        table, raw_columns = spec.split("=", 1)
        table = table.strip()
        columns = [part.strip() for part in raw_columns.split(",")]
        if not table or not columns or any(not column for column in columns):
            raise SnapshotDiffError(f"关联键格式应为 表=字段[,字段...]：{spec}")
        if table in result:
            raise SnapshotDiffError(f"表 {table} 的关联键重复指定")
        result[table] = columns
    return result


def _primary_key(columns: list[dict[str, Any]]) -> list[str]:
    return [column["name"] for column in sorted(columns, key=lambda item: item["pk"]) if column["pk"]]


def _choose_key(
    table: str,
    before_columns: list[dict[str, Any]],
    after_columns: list[dict[str, Any]],
    before_exists: bool,
    after_exists: bool,
    keys: dict[str, list[str]],
) -> tuple[list[str], str, str]:
    if table in keys:
        columns = keys[table]
        source = "指定键"
    else:
        before_key = _primary_key(before_columns)
        after_key = _primary_key(after_columns)
        if before_exists and after_exists and before_key != after_key:
            return [], "", "前后主键不一致，无法安全对应记录；请用 --key 指定两侧共有且唯一的关联键。"
        columns = before_key if before_exists else after_key
        source = "主键"
    if not columns:
        return [], "", ""
    old_names = {column["name"] for column in before_columns}
    new_names = {column["name"] for column in after_columns}
    if before_exists and not set(columns) <= old_names:
        return [], source, f"关联键字段在变化前的表中不存在：{', '.join(sorted(set(columns) - old_names))}。"
    if after_exists and not set(columns) <= new_names:
        return [], source, f"关联键字段在变化后的表中不存在：{', '.join(sorted(set(columns) - new_names))}。"
    return columns, source, ""


def _index_rows(
    rows: list[dict[str, Any]], key_columns: list[str], table: str
) -> tuple[dict[tuple[Any, ...], dict[str, Any]], str, list[dict[str, str]]]:
    indexed: dict[tuple[Any, ...], dict[str, Any]] = {}
    duplicates: set[tuple[Any, ...]] = set()
    null_keys: set[tuple[Any, ...]] = set()
    for row in rows:
        values = tuple(row[column] for column in key_columns)
        if any(value is None for value in values):
            null_keys.add(values)
        if values in indexed:
            duplicates.add(values)
        else:
            indexed[values] = row
    duplicate_values = [
        {column: _plain_value(value) for column, value in zip(key_columns, key)}
        for key in sorted(duplicates, key=_key_sort)
    ]
    problems = []
    if null_keys:
        samples = "、".join(_key_text(dict(zip(key_columns, key))) for key in sorted(null_keys, key=_key_sort)[:20])
        suffix = f"；另有 {len(null_keys) - 20} 个" if len(null_keys) > 20 else ""
        problems.append(f"关联键含 NULL（{samples}{suffix}），无法唯一对应记录")
    if duplicates:
        samples = "、".join(_key_text(dict(zip(key_columns, key))) for key in sorted(duplicates, key=_key_sort)[:20])
        suffix = f"；另有 {len(duplicates) - 20} 个" if len(duplicates) > 20 else ""
        problems.append(f"关联键有重复值：{samples}{suffix}，请更换匹配字段")
    if problems:
        return {}, f"表 {table} 的" + "；".join(problems) + "。", duplicate_values[:20]
    return indexed, "", []


def _column_changes(
    before_columns: list[dict[str, Any]], after_columns: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    before_by_name = {column["name"]: column for column in before_columns}
    after_by_name = {column["name"]: column for column in after_columns}
    common = set(before_by_name) & set(after_by_name)
    before_order = {
        name: index
        for index, name in enumerate(column["name"] for column in before_columns if column["name"] in common)
    }
    after_order = {
        name: index
        for index, name in enumerate(column["name"] for column in after_columns if column["name"] in common)
    }
    changes = []
    for column in after_columns:
        name = column["name"]
        old = before_by_name.get(name)
        if old is None:
            changes.append({"status": "新增字段", "name": name, "before": None, "after": column})
            continue
        definition_changed = any(old[key] != column[key] for key in ("type", "notnull", "default", "pk"))
        order_changed = before_order[name] != after_order[name]
        if definition_changed or order_changed:
            changes.append(
                {
                    "status": "定义变化" if definition_changed else "顺序变化",
                    "name": name,
                    "before": old,
                    "after": column,
                }
            )
    for column in before_columns:
        if column["name"] not in after_by_name:
            changes.append({"status": "删除字段", "name": column["name"], "before": column, "after": None})
    return changes


def _compare_rows(
    before: dict[tuple[Any, ...], dict[str, Any]],
    after: dict[tuple[Any, ...], dict[str, Any]],
    before_columns: list[dict[str, Any]],
    after_columns: list[dict[str, Any]],
    key_columns: list[str],
) -> list[dict[str, Any]]:
    # 字段新增或删除单独列在 schema 变化中，不要把它们误算成每条记录的值修改。
    common_columns = {column["name"] for column in before_columns} & {
        column["name"] for column in after_columns
    }
    names = [
        name
        for name in dict.fromkeys(
            [column["name"] for column in after_columns]
            + [column["name"] for column in before_columns]
        )
        if name in common_columns
    ]
    row_names = list(
        dict.fromkeys(
            [column["name"] for column in after_columns]
            + [column["name"] for column in before_columns]
        )
    )
    result = []
    for key in sorted(set(before) | set(after), key=_key_sort):
        old_row = before.get(key)
        new_row = after.get(key)
        if old_row is None:
            status = "新增"
            changes = [
                {
                    "column": name,
                    "before": None,
                    "after": new_row.get(name),
                    "before_missing": False,
                    "after_missing": name not in new_row,
                    "before_row_missing": True,
                    "after_row_missing": False,
                }
                for name in row_names
            ]
        elif new_row is None:
            status = "删除"
            changes = [
                {
                    "column": name,
                    "before": old_row.get(name),
                    "after": None,
                    "before_missing": name not in old_row,
                    "after_missing": False,
                    "before_row_missing": False,
                    "after_row_missing": True,
                }
                for name in row_names
            ]
        else:
            changes = []
            for name in names:
                old_missing = name not in old_row
                new_missing = name not in new_row
                old_value = old_row.get(name)
                new_value = new_row.get(name)
                if old_missing != new_missing or not _same_value(old_value, new_value):
                    changes.append(
                        {
                            "column": name,
                            "before": old_value,
                            "after": new_value,
                            "before_missing": old_missing,
                            "after_missing": new_missing,
                            "before_row_missing": False,
                            "after_row_missing": False,
                        }
                    )
            status = "修改" if changes else ""
        if status:
            result.append(
                {
                    "status": status,
                    "key": dict(zip(key_columns, key)),
                    "changes": changes,
                }
            )
    return result


def _same_value(before: Any, after: Any) -> bool:
    return type(before) is type(after) and before == after


def _key_sort(key: tuple[Any, ...]) -> tuple[str, ...]:
    return tuple(_value_text(value) for value in key)


def _record_totals(result: dict[str, Any]) -> tuple[int, int, int]:
    totals = [0, 0, 0]
    for table in result["tables"]:
        counts = _table_record_totals(table)
        for index, value in enumerate(counts):
            totals[index] += value
    return tuple(totals)  # type: ignore[return-value]


def _table_record_totals(table: dict[str, Any]) -> tuple[int, int, int]:
    return tuple(sum(record["status"] == status for record in table["records"]) for status in ("新增", "删除", "修改"))  # type: ignore[return-value]


def _column_text(column: dict[str, Any]) -> str:
    text = column["type"] or "未声明类型"
    if column["notnull"]:
        text += "，非空"
    if column["default"] is not None:
        text += f"，默认值 {_value_text(column['default'])}"
    if column["pk"]:
        text += f"，主键序号 {column['pk']}"
    return text


def _key_text(key: dict[str, Any]) -> str:
    return "{" + ", ".join(f"{name}={_value_text(value)}" for name, value in key.items()) + "}"


def _value_text(value: Any, missing: bool = False, row_missing: bool = False) -> str:
    if row_missing:
        return "（记录不存在）"
    if missing:
        return "（字段不存在）"
    if value is None:
        return "NULL"
    if isinstance(value, bytes):
        return "X'" + value.hex() + "'"
    if isinstance(value, str):
        return json.dumps(value, ensure_ascii=False)
    return str(value)


def _csv_value(value: Any, missing: bool, row_missing: bool) -> str:
    if row_missing:
        return "（记录不存在）"
    if missing:
        return "（字段不存在）"
    return _plain_value(value)


def _plain_value(value: Any) -> str:
    if value is None:
        return "NULL"
    if isinstance(value, bytes):
        return "X'" + value.hex() + "'"
    return str(value)


def _json_value(value: Any) -> Any:
    if isinstance(value, bytes):
        return "X'" + value.hex() + "'"
    return str(value)


def _html_table(table: dict[str, Any]) -> str:
    old_count = "—" if table["before_count"] is None else str(table["before_count"])
    new_count = "—" if table["after_count"] is None else str(table["after_count"])
    bits = [
        "<section>",
        f"<h2>{_esc(table['name'])} <span class=\"badge\">{_esc(table['status'])}</span></h2>",
        f"<p class=\"muted\">行数：{old_count} → {new_count}</p>",
    ]
    if table["column_changes"]:
        bits.append("<h3>字段变化</h3><table class=\"columns\"><thead><tr><th>状态</th><th>字段</th><th>变化前</th><th>变化后</th></tr></thead><tbody>")
        for change in table["column_changes"]:
            bits.append(
                "<tr><td>" + _esc(change["status"]) + "</td><td>" + _esc(change["name"]) + "</td>"
                + "<td>" + _esc(_column_text(change["before"]) if change["before"] else "—") + "</td>"
                + "<td>" + _esc(_column_text(change["after"]) if change["after"] else "—") + "</td></tr>"
            )
        bits.append("</tbody></table>")
    if table["key_columns"]:
        bits.append(
            f"<p>关联键：{_esc(table['key_source'])}（{_esc(', '.join(table['key_columns']))}）"
            f"；记录新增 {_table_record_totals(table)[0]}、删除 {_table_record_totals(table)[1]}、修改 {_table_record_totals(table)[2]}</p>"
        )
    if table["data_note"]:
        bits.append(f"<p class=\"muted\">{_esc(table['data_note'])}</p>")
    if table["records"]:
        bits.append("<h3>记录变化</h3>")
        for record in table["records"]:
            classes = {"新增": "added", "删除": "removed", "修改": "changed"}
            columns = "、".join(item["column"] for item in record["changes"])
            summary = f"{record['status']}｜{_key_text(record['key'])}"
            if columns:
                summary += f"｜字段：{columns}"
            bits.append(
                f"<details class=\"record {classes[record['status']] }\"><summary>{_esc(summary)}</summary>"
                "<table class=\"columns\"><thead><tr><th>字段</th><th>变化前</th><th>变化后</th></tr></thead><tbody>"
            )
            for item in record["changes"]:
                bits.append(
                    "<tr><td>" + _esc(item["column"]) + "</td><td><pre>"
                    + _esc(_value_text(item["before"], item["before_missing"], item["before_row_missing"]))
                    + "</pre></td><td><pre>"
                    + _esc(_value_text(item["after"], item["after_missing"], item["after_row_missing"]))
                    + "</pre></td></tr>"
                )
            bits.append("</tbody></table></details>")
    bits.append("</section>")
    return "".join(bits)


def _esc(value: Any) -> str:
    return html.escape(str(value), quote=True)
