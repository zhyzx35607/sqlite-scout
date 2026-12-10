"""从 SQLite 元数据构建表关系图，并导出 SVG 与独立 HTML。"""

from __future__ import annotations

import html
import math
import sqlite3
from typing import Any

_SQLITE_NAME_TRANSLATION = str.maketrans(
    "ABCDEFGHIJKLMNOPQRSTUVWXYZ", "abcdefghijklmnopqrstuvwxyz"
)


def _identifier(value: str) -> str:
    return '"' + value.replace('"', '""') + '"'


def _name_key(value: str) -> str:
    """按 SQLite 的 ASCII 不区分大小写规则规范化标识符。"""
    return value.translate(_SQLITE_NAME_TRANSLATION)


def build_diagram(connection: sqlite3.Connection) -> dict[str, Any]:
    """读取连接中主数据库的用户表、字段、主键和外键。

    调用方负责打开只读连接。本函数只读取 ``sqlite_master`` 和 SQLite
    ``PRAGMA`` 元数据，不会执行数据修改语句。
    """
    table_names = [
        str(row[0])
        for row in connection.execute(
            """SELECT name FROM sqlite_master
               WHERE type = 'table' AND name NOT GLOB 'sqlite_*'
               ORDER BY name COLLATE NOCASE, name"""
        ).fetchall()
    ]
    tables: list[dict[str, Any]] = []
    table_by_name: dict[str, dict[str, Any]] = {}

    for table_name in table_names:
        quoted_name = _identifier(table_name)
        fields = [
            {
                "name": str(row[1]),
                "type": str(row[2] or ""),
                "notnull": bool(row[3]),
                "default": row[4],
                "pk_position": int(row[5]),
                "pk": bool(row[5]),
                "foreign_key": False,
            }
            for row in connection.execute(f"PRAGMA table_xinfo({quoted_name})").fetchall()
            if int(row[6]) != 1
        ]
        table = {
            "name": table_name,
            "fields": fields,
            "primary_key": [
                column["name"]
                for column in sorted(
                    (column for column in fields if column["pk"]),
                    key=lambda column: column["pk_position"],
                )
            ],
            "foreign_keys": [],
        }
        tables.append(table)
        table_by_name[_name_key(table_name)] = table

    relationships: list[dict[str, Any]] = []
    for table in tables:
        quoted_name = _identifier(table["name"])
        foreign_keys = connection.execute(f"PRAGMA foreign_key_list({quoted_name})").fetchall()
        grouped: dict[int, list[sqlite3.Row | tuple[Any, ...]]] = {}
        for row in foreign_keys:
            grouped.setdefault(int(row[0]), []).append(row)

        for constraint_id, rows in grouped.items():
            rows.sort(key=lambda row: int(row[1]))
            target_name = str(rows[0][2])
            target = table_by_name.get(_name_key(target_name))
            target_primary_key = target["primary_key"] if target is not None else []

            pairs = []
            for row in rows:
                source_column = str(row[3]) if row[3] is not None else ""
                target_column = (
                    str(row[4])
                    if row[4] is not None
                    else (target_primary_key[int(row[1])] if int(row[1]) < len(target_primary_key) else "")
                )
                pairs.append({"from": source_column, "to": target_column})
                table["foreign_keys"].append(
                    {
                        "from": source_column,
                        "to_table": target_name,
                        "to": target_column,
                        "id": constraint_id,
                        "seq": int(row[1]),
                    }
                )
                for column in table["fields"]:
                    if _name_key(column["name"]) == _name_key(source_column):
                        column["foreign_key"] = True

            relationships.append(
                {
                    "id": len(relationships),
                    "constraint_id": constraint_id,
                    "from_table": table["name"],
                    "to_table": target_name,
                    "columns": pairs,
                    "on_update": str(rows[0][5]),
                    "on_delete": str(rows[0][6]),
                    "match": str(rows[0][7]),
                }
            )

    return {"tables": tables, "relationships": relationships}


def _layout(diagram: dict[str, Any]) -> tuple[list[dict[str, Any]], list[dict[str, Any]], int, int]:
    tables = diagram.get("tables", [])
    if not tables:
        return [], [], 760, 220

    column_count = max(1, math.ceil(math.sqrt(len(tables))))
    row_count = math.ceil(len(tables) / column_count)
    card_width = 280
    horizontal_gap = 90
    vertical_gap = 66
    header_height = 44
    column_height = 27
    padding = 12
    positions = []
    for index, table in enumerate(tables):
        row, column = divmod(index, column_count)
        height = header_height + max(1, len(table.get("fields", []))) * column_height + padding
        positions.append(
            {
                "index": index,
                "row": row,
                "column": column,
                "table": table,
                "x": 28 + column * (card_width + horizontal_gap),
                "y": 28,
                "width": card_width,
                "height": height,
            }
        )

    row_heights = []
    for row in range(row_count):
        row_heights.append(max(item["height"] for item in positions if item["row"] == row))

    row_by_name = {_name_key(item["table"]["name"]): item["row"] for item in positions}
    same_row_counts = [0] * row_count
    for relationship in diagram.get("relationships", []):
        source_row = row_by_name.get(_name_key(str(relationship["from_table"])))
        target_row = row_by_name.get(_name_key(str(relationship["to_table"])))
        if source_row is not None and source_row == target_row:
            same_row_counts[source_row] += 1

    top_lanes = same_row_counts[0]
    top_padding = 28 if top_lanes == 0 else 44 + 14 * (top_lanes - 1)
    row_gaps = [0]
    for row in range(1, row_count):
        lane_count = max(1, same_row_counts[row])
        row_gaps.append(max(vertical_gap, 42 + 14 * (lane_count - 1)))

    for item in positions:
        row = item["row"]
        item["y"] = top_padding + sum(row_heights[:row]) + sum(row_gaps[1 : row + 1])

    width = 56 + column_count * card_width + (column_count - 1) * horizontal_gap
    height = top_padding + sum(row_heights) + sum(row_gaps) + 28
    return positions, diagram.get("relationships", []), width, height


def render_svg(diagram: dict[str, Any]) -> str:
    """将关系图渲染为含字段与主外键标记的 SVG。"""
    positions, relationships, width, height = _layout(diagram)
    position_by_name = {_name_key(item["table"]["name"]): item for item in positions}
    parts = [
        f'<svg xmlns="http://www.w3.org/2000/svg" role="group" aria-labelledby="diagram-title diagram-desc" viewBox="0 0 {width} {height}" width="{width}" height="{height}">',
        "<title id=\"diagram-title\">SQLite 数据表关系图</title>",
        "<desc id=\"diagram-desc\">显示数据表字段、主键和外键关联。</desc>",
        '<defs><marker id="arrow" markerWidth="10" markerHeight="8" refX="9" refY="4" orient="auto"><path d="M0,0 L10,4 L0,8 Z" fill="#718096"/></marker></defs>',
        '<rect width="100%" height="100%" fill="#f4f7fb"/>',
    ]

    row_lane_indices: dict[int, int] = {}
    row_lane_counts: dict[int, int] = {}
    pair_counts: dict[tuple[str, str], int] = {}
    for relationship in relationships:
        pair = tuple(
            sorted(
                (
                    _name_key(str(relationship["from_table"])),
                    _name_key(str(relationship["to_table"])),
                )
            )
        )
        pair_counts[pair] = pair_counts.get(pair, 0) + 1
    for index, relationship in enumerate(relationships):
        source = position_by_name.get(_name_key(str(relationship["from_table"])))
        target = position_by_name.get(_name_key(str(relationship["to_table"])))
        if source is not None and target is not None and source["row"] == target["row"]:
            row = source["row"]
            row_lane_indices[index] = row_lane_counts.get(row, 0)
            row_lane_counts[row] = row_lane_indices[index] + 1

    pair_seen: dict[tuple[str, str], int] = {}
    for relationship_index, relationship in enumerate(relationships):
        source = position_by_name.get(_name_key(str(relationship["from_table"])))
        target = position_by_name.get(_name_key(str(relationship["to_table"])))
        if source is None or target is None:
            continue
        pair = tuple(
            sorted(
                (
                    _name_key(str(relationship["from_table"])),
                    _name_key(str(relationship["to_table"])),
                )
            )
        )
        pair_index = pair_seen.get(pair, 0)
        pair_seen[pair] = pair_index + 1
        pair_count = pair_counts[pair]

        if source is target:
            port_fraction = (pair_index + 1) / (pair_count + 1)
            lane_index = row_lane_indices[relationship_index]
            lane_y = source["y"] - 14 - lane_index * 14
            source_x = source["x"] + source["width"] * (0.6 + 0.3 * port_fraction)
            target_x = source["x"] + source["width"] * (0.4 - 0.3 * port_fraction)
            source_y = source["y"] - 2
            target_y = source["y"] - 4
            path = (
                f"M {source_x:g} {source_y:g} L {source_x:g} {lane_y:g} "
                f"L {target_x:g} {lane_y:g} L {target_x:g} {target_y:g}"
            )
            label_y = lane_y - 5
        elif source["row"] == target["row"]:
            lane_index = row_lane_indices[relationship_index]
            lane_y = min(source["y"], target["y"]) - 14 - lane_index * 14
            port_fraction = (pair_index + 1) / (pair_count + 1)
            source_x = source["x"] + source["width"] * port_fraction
            target_x = target["x"] + target["width"] * port_fraction
            source_y = source["y"] - 2
            target_y = target["y"] - 4
            path = (
                f"M {source_x:g} {source_y:g} L {source_x:g} {lane_y:g} "
                f"L {target_x:g} {lane_y:g} L {target_x:g} {target_y:g}"
            )
            label_y = lane_y - 5
        else:
            port_fraction = (pair_index + 1) / (pair_count + 1)
            source_x = source["x"] + source["width"] * port_fraction
            target_x = target["x"] + target["width"] * port_fraction
            if source["row"] < target["row"]:
                source_y = source["y"] + source["height"] + 1
                target_y = target["y"] - 4
            else:
                source_y = source["y"] - 1
                target_y = target["y"] + target["height"] + 4
            parallel_offset = (pair_index - (pair_count - 1) / 2) * 12
            bend_y = (source_y + target_y) / 2 + parallel_offset
            path = (
                f"M {source_x:g} {source_y:g} C {source_x:g} {bend_y:g}, "
                f"{target_x:g} {bend_y:g}, {target_x:g} {target_y:g}"
            )
            label_y = bend_y - 5

        parts.append(f'<path d="{path}" fill="none" stroke="#718096" stroke-width="1.8" marker-end="url(#arrow)"/>')
        pair_labels = ", ".join(
            f'{pair["from"]} → {pair["to"]}' for pair in relationship.get("columns", [])
        )
        if pair_labels:
            mid_x = (source_x + target_x) / 2
            if pair_count > 1:
                pair_labels = f"外键 {pair_index + 1} · {pair_labels}"
            parts.append(
                f'<text x="{mid_x:g}" y="{label_y:g}" text-anchor="middle" class="relation-label">{html.escape(pair_labels)}</text>'
            )

    for position in positions:
        table = position["table"]
        index = position["index"]
        name = str(table["name"])
        x, y, width, height = (position[key] for key in ("x", "y", "width", "height"))
        parts.append(f'<g id="table-{index}" class="table-node" data-table-index="{index}">')
        parts.append(f'<rect x="{x}" y="{y}" width="{width}" height="{height}" rx="9" fill="#fff" stroke="#cbd5e1" stroke-width="1.4"/>')
        parts.append(f'<path d="M{x + 9} {y} H{x + width - 9} Q{x + width} {y} {x + width} {y + 9} V{y + 44} H{x} V{y + 9} Q{x} {y} {x + 9} {y}" fill="#e9f0fa"/>')
        parts.append(f'<text x="{x + 13}" y="{y + 28}" class="table-name">{html.escape(name)}</text>')
        parts.append(f'<title>{html.escape(name)} · 点击查看字段</title>')
        for column_index, column in enumerate(table.get("fields", [])):
            column_y = y + 63 + column_index * 27
            markers = " · ".join(
                marker
                for marker, present in (("主键", column.get("pk")), ("外键", column.get("foreign_key")))
                if present
            )
            description = str(column.get("type") or "未声明")
            if markers:
                description += f" · {markers}"
            name_text = html.escape(str(column["name"]))
            type_text = html.escape(description)
            parts.append(f'<text x="{x + 13}" y="{column_y}" class="column-name">{name_text}</text>')
            parts.append(f'<text x="{x + width - 12}" y="{column_y}" text-anchor="end" class="column-type">{type_text}</text>')
        parts.append("</g>")

    if not positions:
        parts.append('<text x="380" y="112" text-anchor="middle" class="empty">数据库中没有用户表</text>')
    parts.append(
        '<style>.table-node{cursor:pointer}.table-node.selected rect{stroke:#1767a8;stroke-width:2.5}.table-name{font:600 15px system-ui,sans-serif;fill:#17324f}.column-name{font:13px system-ui,sans-serif;fill:#26384b}.column-type{font:11px system-ui,sans-serif;fill:#64748b}.relation-label{font:11px system-ui,sans-serif;fill:#42566d;paint-order:stroke;stroke:#f4f7fb;stroke-width:5px;stroke-linejoin:round}.empty{font:16px system-ui,sans-serif;fill:#64748b}</style>'
    )
    parts.append("</svg>")
    return "".join(parts)


def render_html(
    diagram: dict[str, Any],
    title: str = "SQLite 表关系图",
    focus_table: str | None = None,
) -> str:
    """生成包含 SVG 图和可点击字段详情的独立 HTML 文档。"""
    if focus_table is not None and not any(
        _name_key(str(table["name"])) == _name_key(focus_table)
        for table in diagram.get("tables", [])
    ):
        raise ValueError(f"数据库中不存在数据表：{focus_table}")

    svg = render_svg(diagram)
    detail_sections = []
    for index, table in enumerate(diagram.get("tables", [])):
        fields = []
        for column in table.get("fields", []):
            flags = "、".join(
                marker
                for marker, present in (("主键", column.get("pk")), ("外键", column.get("foreign_key")))
                if present
            ) or "—"
            fields.append(
                "<tr><td>"
                + html.escape(str(column["name"]))
                + "</td><td>"
                + html.escape(str(column.get("type") or "未声明"))
                + "</td><td>"
                + html.escape(flags)
                + "</td></tr>"
            )
        detail_sections.append(
            f'<details id="table-detail-{index}"{" open" if focus_table is not None and _name_key(str(table["name"])) == _name_key(focus_table) else ""}><summary>{html.escape(str(table["name"]))}</summary>'
            '<div class="table-wrap"><table><thead><tr><th>字段</th><th>类型</th><th>键</th></tr></thead><tbody>'
            + ("".join(fields) or '<tr><td colspan="3">该表没有字段</td></tr>')
            + "</tbody></table></div></details>"
        )

    return (
        "<!doctype html><html lang=\"zh-CN\"><head><meta charset=\"utf-8\">"
        '<meta name="viewport" content="width=device-width,initial-scale=1">'
        f"<title>{html.escape(title)}</title><style>"
        "*{box-sizing:border-box}body{margin:0;background:#eef2f7;color:#172b42;font:15px system-ui,sans-serif}"
        "header{padding:18px 24px;background:#fff;border-bottom:1px solid #d8e0ea}h1{margin:0;font-size:20px}"
        ".layout{display:grid;grid-template-columns:minmax(0,1fr) 330px;gap:18px;padding:18px;align-items:start}"
        ".diagram-panel{min-width:0}.diagram-toolbar{display:flex;align-items:center;gap:8px;margin:0 0 8px}"
        ".diagram-toolbar button{border:1px solid #cbd5e1;border-radius:6px;background:#fff;color:#172b42;padding:6px 10px;font:inherit;cursor:pointer}"
        ".diagram-toolbar button:hover{background:#f4f7fb}.zoom-level{min-width:48px;text-align:center;color:#52657a;font-size:13px}"
        ".diagram{max-height:72vh;overflow:auto;background:#f4f7fb;border:1px solid #d8e0ea;border-radius:10px;padding:8px}"
        ".diagram svg{display:block;max-width:none}aside{position:sticky;top:18px;max-height:72vh;overflow:auto;background:#fff;border:1px solid #d8e0ea;border-radius:10px;padding:14px}"
        "h2{font-size:16px;margin:0 0 10px}details{border-top:1px solid #e5eaf0;padding:9px 0}summary{cursor:pointer;font-weight:600}"
        ".table-wrap{overflow:auto}table{width:100%;border-collapse:collapse;margin-top:8px;font-size:13px}th,td{text-align:left;padding:6px;border-bottom:1px solid #e8edf2}"
        "@media(max-width:850px){.layout{grid-template-columns:1fr}aside{position:static}}"
        "</style></head><body data-focus-table=\""
        + html.escape(focus_table or "", quote=True)
        + "\"><header><h1>"
        + html.escape(title)
        + "</h1></header><main class=\"layout\"><section class=\"diagram-panel\" aria-label=\"表关系图\">"
        + '<div class="diagram-toolbar" role="group" aria-label="关系图缩放控制">'
        + '<button type="button" data-zoom="out" aria-label="缩小关系图">−</button>'
        + '<span class="zoom-level" aria-live="polite">100%</span>'
        + '<button type="button" data-zoom="in" aria-label="放大关系图">+</button>'
        + '<button type="button" data-zoom="fit">适应宽度</button>'
        + '<button type="button" data-zoom="reset">重置</button></div>'
        + '<div class="diagram">'
        + svg
        + "</div></section><aside><h2>表字段</h2><p>点击图中的表名查看字段。按住 Ctrl 滚动鼠标滚轮也可缩放关系图。</p>"
        + ("".join(detail_sections) or "<p>数据库中没有用户表。</p>")
        + "</aside></main><script>"
        + "(()=>{const viewport=document.querySelector('.diagram');const svg=viewport.querySelector('svg');"
        + "const label=document.querySelector('.zoom-level');const baseWidth=Number(svg.getAttribute('width'));"
        + "const baseHeight=Number(svg.getAttribute('height'));let scale=1;"
        + "const update=()=>{svg.style.width=`${baseWidth*scale}px`;svg.style.height=`${baseHeight*scale}px`;label.textContent=`${Math.round(scale*100)}%`;};"
        + "const zoom=(factor)=>{scale=Math.min(2.5,Math.max(.1,scale*factor));update();};"
        + "document.querySelector('[data-zoom=\"in\"]').addEventListener('click',()=>zoom(1.2));"
        + "document.querySelector('[data-zoom=\"out\"]').addEventListener('click',()=>zoom(1/1.2));"
        + "document.querySelector('[data-zoom=\"fit\"]').addEventListener('click',()=>{scale=Math.max(.1,Math.min(1,(viewport.clientWidth-16)/baseWidth));update();});"
        + "document.querySelector('[data-zoom=\"reset\"]').addEventListener('click',()=>{scale=1;update();});"
        + "viewport.addEventListener('wheel',event=>{if(!event.ctrlKey)return;event.preventDefault();zoom(event.deltaY<0?1.1:1/1.1);},{passive:false});})();"
        + "document.addEventListener('click',event=>{const node=event.target.closest('.table-node');if(!node)return;document.querySelectorAll('.table-node').forEach(item=>item.classList.toggle('selected',item===node));const detail=document.getElementById('table-detail-'+node.dataset.tableIndex);if(detail){detail.open=true;detail.scrollIntoView({behavior:'smooth',block:'nearest'});}});"
        + "const requested=new URLSearchParams(location.search).get('table')||document.body.dataset.focusTable;"
        + "const nameKey=name=>name.replace(/[A-Z]/g,letter=>letter.toLowerCase());"
        + "if(requested){const node=[...document.querySelectorAll('.table-node')].find(item=>nameKey(item.querySelector('.table-name').textContent)===nameKey(requested));if(node){node.classList.add('selected');document.getElementById('table-detail-'+node.dataset.tableIndex).open=true;node.scrollIntoView({block:'center',inline:'center'});}}"
        + "</script></body></html>"
    )


__all__ = ["build_diagram", "render_svg", "render_html"]
