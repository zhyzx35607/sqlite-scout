"""渲染可交互、可离线查看的 SQLite 数据库结构图。"""

from __future__ import annotations

import html
import json
import math
import unicodedata
from collections.abc import Callable
from typing import Any
from urllib.parse import unquote, urlencode

from ..relationship_diagram import _name_key

UrlBuilder = Callable[[str], str]


def _escape(value: Any) -> str:
    return html.escape(str(value), quote=True)


def _svg_label(value: Any, limit: int) -> str:
    text = str(value)
    size = 0
    for index, character in enumerate(text):
        size += 2 if unicodedata.east_asian_width(character) in {"W", "F"} else 1
        if size > limit:
            return f"<title>{_escape(text)}</title>{_escape(text[:index])}…"
    return _escape(text)


def _default_table_url(name: str) -> str:
    return "/?" + urlencode({"table": name})


def _default_sql_url(name: str) -> str:
    # 保留表名为参数，并让已有查询面板定位到视口；网页入口可注入支持
    # SQL 预填的 URL 构造器。
    identifier = name.replace('"', '""')
    query = f'SELECT * FROM "{identifier}" LIMIT 100;'
    return "/?" + urlencode({"table": name, "sql": query}) + "#query-panel"


def _export_url(base: str, extension: str) -> str:
    return base.rstrip("/") + "." + extension


def _html_script(focus_json: str) -> str:
    return """(() => {
  const viewport = document.querySelector('.diagram');
  const svg = viewport.querySelector('svg');
  if (location.protocol === 'file:') {
    const exportedSvg = new XMLSerializer().serializeToString(svg);
    const exportedHtml = '<!doctype html>\\n' + document.documentElement.outerHTML;
    document.querySelectorAll('[data-export]').forEach((link) => {
      const isSvg = link.dataset.export === 'svg';
      const content = isSvg ? exportedSvg : exportedHtml;
      const type = isSvg ? 'image/svg+xml;charset=utf-8' : 'text/html;charset=utf-8';
      link.href = URL.createObjectURL(new Blob([content], { type }));
    });
  }
  const label = document.getElementById('zoom-level');
  const baseWidth = Number(svg.getAttribute('width'));
  const baseHeight = Number(svg.getAttribute('height'));
  let scale = 1;

  const updateZoom = () => {
    svg.style.width = `${Math.round(baseWidth * scale)}px`;
    svg.style.height = `${Math.round(baseHeight * scale)}px`;
    label.textContent = `${Math.round(scale * 100)}%`;
  };
  const zoom = (factor) => {
    scale = Math.max(0.25, Math.min(3, scale * factor));
    updateZoom();
  };

  document.querySelector('[data-zoom="out"]').addEventListener('click', () => zoom(0.85));
  document.querySelector('[data-zoom="in"]').addEventListener('click', () => zoom(1.18));
  document.querySelector('[data-zoom="reset"]').addEventListener('click', () => {
    scale = 1;
    updateZoom();
  });
  document.querySelector('[data-zoom="fit"]').addEventListener('click', () => {
    scale = Math.max(0.25, Math.min(1, (viewport.clientWidth - 16) / baseWidth));
    updateZoom();
  });
  viewport.addEventListener('wheel', (event) => {
    if (!event.ctrlKey) return;
    event.preventDefault();
    zoom(event.deltaY < 0 ? 1.08 : 0.92);
  }, { passive: false });

  const nodes = [...document.querySelectorAll('.table-node')];
  const details = [...document.querySelectorAll('.table-detail')];
  const nameKey = (name) => name.replace(/[A-Z]/g, (letter) => letter.toLowerCase());
  const openTable = (index) => {
    const detail = details[index];
    if (!detail) return;
    details.forEach((item, itemIndex) => { item.open = itemIndex === index; });
    nodes.forEach((item, itemIndex) => item.classList.toggle('selected', itemIndex === index));
    detail.scrollIntoView({ block: 'nearest' });
  };

  nodes.forEach((node, index) => {
    node.style.cursor = 'pointer';
    node.addEventListener('click', (event) => {
      if (event.target.closest('a')) return;
      openTable(index);
    });
    node.addEventListener('keydown', (event) => {
      if (event.target.closest('a')) return;
      if (event.key === 'Enter' || event.key === ' ') {
        event.preventDefault();
        openTable(index);
      }
    });
  });

  const search = document.getElementById('table-search');
  search.addEventListener('input', () => {
    const needle = nameKey(search.value.trim());
    nodes.forEach((node, index) => {
      const matches = nameKey(node.dataset.tableName).includes(needle);
      node.style.opacity = matches ? '1' : '0.18';
      details[index].hidden = !matches;
    });
  });

  const requestedTable = """ + focus_json + """ || new URLSearchParams(location.search).get('table');
  if (requestedTable) {
    const index = nodes.findIndex((node) =>
      nameKey(node.dataset.tableName) === nameKey(requestedTable)
    );
    if (index >= 0) openTable(index);
  }
})();"""


def render_svg(
    diagram: dict[str, Any],
    *,
    table_url: UrlBuilder | None = None,
    sql_url: UrlBuilder | None = None,
) -> str:
    """将元数据渲染为独立 SVG，包含字段、索引摘要和外键连线。"""
    tables = diagram.get("tables", [])
    relationships = diagram.get("relationships", [])
    table_link = table_url or _default_table_url
    sql_link = sql_url or _default_sql_url

    columns = max(1, math.ceil(math.sqrt(len(tables))))
    rows = math.ceil(len(tables) / columns) if tables else 1
    card_width, column_gap = 324, 92
    row_gap, margin = 58, 28
    card_header, field_height, index_height = 47, 25, 23
    positions: list[dict[str, Any]] = []
    for index, table in enumerate(tables):
        row, column = divmod(index, columns)
        field_count = max(1, len(table.get("fields", [])))
        index_count = max(1, len(table.get("indexes", [])))
        height = card_header + field_count * field_height + 23 + index_count * index_height + 12
        positions.append({
            "index": index,
            "row": row,
            "column": column,
            "x": margin + column * (card_width + column_gap),
            "y": 0,
            "width": card_width,
            "height": height,
            "table": table,
        })

    # 同一行的外键走表卡片上方，为多条约束各保留一条连线通道。
    row_lane_counts = [0] * rows
    row_lookup = {_name_key(str(pos["table"]["name"])): pos["row"] for pos in positions}
    for relationship in relationships:
        source_row = row_lookup.get(_name_key(str(relationship.get("from_table", ""))))
        target_row = row_lookup.get(_name_key(str(relationship.get("to_table", ""))))
        if source_row is not None and source_row == target_row:
            row_lane_counts[source_row] += 1

    top_pad = max(40, 30 + row_lane_counts[0] * 16)
    row_heights = [
        max((pos["height"] for pos in positions if pos["row"] == row), default=0)
        for row in range(rows)
    ]
    row_starts: list[int] = []
    next_y = top_pad
    for row in range(rows):
        row_starts.append(next_y)
        gap = max(row_gap, 30 + row_lane_counts[row + 1] * 16) if row + 1 < rows else row_gap
        next_y += row_heights[row] + gap
    for position in positions:
        position["y"] = row_starts[position["row"]]

    width = margin * 2 + columns * card_width + (columns - 1) * column_gap
    height = max(220, (row_starts[-1] + row_heights[-1] + margin) if tables else 220)
    position_by_name = {_name_key(str(pos["table"]["name"])): pos for pos in positions}
    parts = [
        f'<svg xmlns="http://www.w3.org/2000/svg" role="group" aria-labelledby="diagram-title diagram-description" viewBox="0 0 {width} {height}" width="{width}" height="{height}">',
        '<title id="diagram-title">SQLite 数据库结构图</title>',
        '<desc id="diagram-description">展示数据表、字段、索引和外键关系。</desc>',
        '<defs><marker id="schema-arrow" markerWidth="9" markerHeight="8" refX="8" refY="4" orient="auto"><path d="M0 0L9 4L0 8Z" fill="#74859a"/></marker></defs>',
        '<rect width="100%" height="100%" fill="#f4f7fb"/>',
    ]

    lanes_used = [0] * rows
    for relation in relationships:
        source = position_by_name.get(_name_key(str(relation.get("from_table", ""))))
        target = position_by_name.get(_name_key(str(relation.get("to_table", ""))))
        if not source or not target:
            continue
        if source["row"] == target["row"]:
            row = source["row"]
            lane = lanes_used[row]
            lanes_used[row] += 1
            lane_y = row_starts[row] - 14 - lane * 16
            source_x = source["x"] + source["width"] * 0.72
            target_x = target["x"] + target["width"] * 0.28
            path = f'M {source_x:g} {source["y"] - 1:g} L {source_x:g} {lane_y:g} L {target_x:g} {lane_y:g} L {target_x:g} {target["y"] - 2:g}'
            label_y = lane_y - 4
            label_x = (source_x + target_x) / 2
        else:
            source_x = source["x"] + source["width"] * 0.72
            target_x = target["x"] + target["width"] * 0.28
            if source["row"] < target["row"]:
                source_y, target_y = source["y"] + source["height"], target["y"] - 2
            else:
                source_y, target_y = source["y"] - 2, target["y"] + target["height"]
            bend_y = (source_y + target_y) / 2
            path = f'M {source_x:g} {source_y:g} C {source_x:g} {bend_y:g} {target_x:g} {bend_y:g} {target_x:g} {target_y:g}'
            label_y = bend_y - 4
            label_x = (source_x + target_x) / 2
        parts.append(f'<path d="{path}" fill="none" stroke="#74859a" stroke-width="1.7" marker-end="url(#schema-arrow)"/>')
        columns_label = ", ".join(
            f'{item.get("from", "")} → {item.get("to", "")}'
            for item in relation.get("columns", [])
        )
        if columns_label:
            parts.append(f'<text x="{label_x:g}" y="{label_y:g}" class="relation-label" text-anchor="middle">{_escape(columns_label)}</text>')

    for position in positions:
        table = position["table"]
        table_name = str(table.get("name", ""))
        index = position["index"]
        x, y, card_height = position["x"], position["y"], position["height"]
        parts.append(f'<g class="table-node" tabindex="0" aria-label="查看 {_escape(table_name)} 的字段和索引" data-table-index="{index}" data-table-name="{_escape(table_name)}">')
        parts.append(f'<rect x="{x}" y="{y}" width="{card_width}" height="{card_height}" rx="8" fill="#fff" stroke="#bdcad9" stroke-width="1.4"/>')
        parts.append(f'<path d="M{x + 8} {y}H{x + card_width - 8}Q{x + card_width} {y} {x + card_width} {y + 8}V{y + 43}H{x}V{y + 8}Q{x} {y} {x + 8} {y}" fill="#e7effa"/>')
        table_href = _escape(table_link(table_name))
        parts.append(f'<a href="{table_href}" aria-label="打开数据表 {_escape(table_name)}"><text x="{x + 12}" y="{y + 27}" class="table-name">{_svg_label(table_name, 21)}</text></a>')
        sql_href = _escape(sql_link(table_name))
        parts.append(f'<a href="{table_href}" aria-label="浏览 {_escape(table_name)} 表数据"><text x="{x + card_width - 54}" y="{y + 27}" text-anchor="end" class="card-action">浏览</text></a>')
        parts.append(f'<a href="{sql_href}" aria-label="在 SQL 编辑器中查询 {_escape(table_name)}"><text x="{x + card_width - 12}" y="{y + 27}" text-anchor="end" class="card-action">SQL</text></a>')
        if table.get("independent"):
            parts.append(f'<text x="{x + card_width - 12}" y="{y + 41}" text-anchor="end" class="independent">独立表 · 无外键</text>')
        field_y = y + 63
        for field_index, field in enumerate(table.get("fields", [])):
            line_y = field_y + field_index * field_height
            markers = " · ".join(
                label for label, active in (("主键", field.get("pk")), ("外键", field.get("foreign_key")))
                if active
            )
            field_type = str(field.get("type") or "未声明")
            parts.append(f'<text x="{x + 12}" y="{line_y}" class="field-name">{_svg_label(field.get("name", ""), 18)}</text>')
            parts.append(f'<text x="{x + card_width - 12}" y="{line_y}" text-anchor="end" class="field-type">{_svg_label(field_type + (" · " + markers if markers else ""), 18)}</text>')
        if not table.get("fields"):
            parts.append(f'<text x="{x + 12}" y="{field_y}" class="field-type">该表没有字段</text>')
        section_y = field_y + max(1, len(table.get("fields", []))) * field_height + 8
        parts.append(f'<text x="{x + 12}" y="{section_y}" class="section-label">索引</text>')
        indexes = table.get("indexes", [])
        for index_no, item in enumerate(indexes):
            names = ", ".join(str(term.get("name") or "表达式") for term in item.get("columns", []))
            flags = "唯一" if item.get("unique") else "普通"
            if item.get("partial"):
                flags += " · 部分"
            index_label = f'{item.get("name", "")}: {names} · {flags}'
            parts.append(f'<text x="{x + 57}" y="{section_y + index_no * index_height}" class="index-name">{_svg_label(index_label, 31)}</text>')
        if not indexes:
            parts.append(f'<text x="{x + 57}" y="{section_y}" class="index-name">无显式索引</text>')
        parts.append("</g>")

    if not tables:
        parts.append(f'<text x="{width / 2:g}" y="112" text-anchor="middle" class="empty">数据库中没有用户表</text>')
    parts.append('<style>.table-name{font:600 14px system-ui,sans-serif;fill:#17324f}.card-action{font:600 10px system-ui,sans-serif;fill:#1767a8;text-decoration:underline}.field-name{font:13px system-ui,sans-serif;fill:#26384b}.field-type,.index-name{font:11px system-ui,sans-serif;fill:#62758b}.section-label{font:600 11px system-ui,sans-serif;fill:#3f5973}.independent{font:600 9px system-ui,sans-serif;fill:#765c13}.relation-label{font:11px system-ui,sans-serif;fill:#42566d;paint-order:stroke;stroke:#f4f7fb;stroke-width:5px;stroke-linejoin:round}.table-node:focus{outline:none}.table-node:focus rect,.table-node.selected rect{stroke:#1767a8;stroke-width:2.4}.empty{font:16px system-ui,sans-serif;fill:#64748b}</style>')
    parts.append("</svg>")
    return "".join(parts)


def render_html(
    diagram: dict[str, Any],
    title: str = "SQLite 数据库结构图",
    focus_table: str | None = None,
    *,
    table_url: UrlBuilder | None = None,
    sql_url: UrlBuilder | None = None,
    export_base: str | None = None,
) -> str:
    """生成无需网络资源的交互式 HTML 单文件。"""
    tables = diagram.get("tables", [])
    names = {
        _name_key(str(table.get("name", ""))): str(table.get("name", ""))
        for table in tables
    }
    if focus_table is not None and _name_key(focus_table) not in names:
        raise ValueError(f"数据库中不存在数据表：{focus_table}")
    table_link = table_url or _default_table_url
    sql_link = sql_url or _default_sql_url
    svg = render_svg(diagram, table_url=table_link, sql_url=sql_link)

    sections: list[str] = []
    for index, table in enumerate(tables):
        name = str(table.get("name", ""))
        focused = focus_table is not None and _name_key(name) == _name_key(focus_table)
        field_rows = []
        for field in table.get("fields", []):
            flags = "、".join(label for label, active in (("主键", field.get("pk")), ("外键", field.get("foreign_key"))) if active) or "—"
            field_rows.append(
                "<tr><td>" + _escape(field.get("name", "")) + "</td><td>"
                + _escape(field.get("type") or "未声明") + "</td><td>" + _escape(flags) + "</td></tr>"
            )
        index_rows = []
        for item in table.get("indexes", []):
            columns_text = ", ".join(str(term.get("name") or "表达式") for term in item.get("columns", []))
            flags = "唯一" if item.get("unique") else "普通"
            if item.get("partial"):
                flags += "、部分索引"
            index_rows.append(
                "<tr><td>" + _escape(item.get("name", "")) + "</td><td>"
                + _escape(columns_text) + "</td><td>" + flags + "</td></tr>"
            )
        browse = _escape(table_link(name))
        query = _escape(sql_link(name))
        independent = '<span class="independent">独立表 · 无外键关系</span>' if table.get("independent") else ""
        sections.append(
            f'<details class="table-detail" id="table-detail-{index}" data-table-name="{_escape(name)}"{" open" if focused else ""}>'
            f'<summary>{_escape(name)}{independent}</summary>'
            '<div class="detail-actions"><a href="' + browse + '">浏览表数据</a><a href="' + query + '">在 SQL 编辑器中查询</a></div>'
            '<h3>字段</h3><div class="table-wrap"><table><thead><tr><th>字段名</th><th>类型</th><th>键</th></tr></thead><tbody>'
            + ("".join(field_rows) or '<tr><td colspan="3">该表没有字段</td></tr>')
            + '</tbody></table></div><h3>索引</h3><div class="table-wrap"><table><thead><tr><th>索引名</th><th>字段</th><th>属性</th></tr></thead><tbody>'
            + ("".join(index_rows) or '<tr><td colspan="3">无显式索引</td></tr>')
            + '</tbody></table></div></details>'
        )
    relationship_rows = []
    for relation in diagram.get("relationships", []):
        source, target = str(relation.get("from_table", "")), str(relation.get("to_table", ""))
        source_name = names.get(_name_key(source), source)
        target_name = names.get(_name_key(target), target)
        pairs = ", ".join(f'{item.get("from", "")} → {item.get("to", "")}' for item in relation.get("columns", []))
        relationship_rows.append(
            '<li><a href="' + _escape(table_link(source_name)) + '">' + _escape(source) + '</a> · '
            + _escape(pairs) + ' → <a href="' + _escape(table_link(target_name)) + '">' + _escape(target) + '</a></li>'
        )

    export_links = ""
    if export_base:
        export_name = unquote(export_base.rstrip("/").rsplit("/", 1)[-1])
        export_links = (
            f'<a class="button-link" data-export="svg" download="{_escape(export_name)}.svg" href="{_escape(_export_url(export_base, "svg"))}">下载 SVG</a>'
            f'<a class="button-link" data-export="html" download="{_escape(export_name)}.html" href="{_escape(_export_url(export_base, "html"))}">下载 HTML</a>'
        )
    focus_json = json.dumps(focus_table or "", ensure_ascii=True).replace("<", "\\u003c")
    return (
        '<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width,initial-scale=1">'
        f'<title>{_escape(title)}</title><style>'
        '*{box-sizing:border-box}body{margin:0;background:#eef2f7;color:#172b42;font:14px system-ui,-apple-system,sans-serif}'
        'header{position:sticky;top:0;z-index:2;display:flex;gap:20px;align-items:center;justify-content:space-between;padding:13px 20px;background:#fff;border-bottom:1px solid #d8e0ea}'
        'h1{font-size:20px;margin:0}nav,.toolbar,.detail-actions{display:flex;align-items:center;gap:8px;flex-wrap:wrap}a{color:#175d91}a:focus-visible,button:focus-visible,input:focus-visible,summary:focus-visible{outline:2px solid #1767a8;outline-offset:2px}'
        '.button-link,button{border:1px solid #cbd5e1;border-radius:6px;background:#fff;color:#17324f;padding:7px 10px;text-decoration:none;font:inherit;cursor:pointer}.button-link:hover,button:hover{background:#f5f8fc}'
        'main{padding:18px}.toolbar{margin-bottom:10px}.toolbar input{min-width:220px;flex:1;border:1px solid #bdcad9;border-radius:6px;padding:9px;font:inherit}'
        '.layout{display:grid;grid-template-columns:minmax(0,1fr) 350px;gap:16px;align-items:start}.diagram{max-height:78vh;min-height:250px;overflow:auto;background:#f4f7fb;border:1px solid #d8e0ea;border-radius:10px;padding:8px}.diagram svg{display:block;max-width:none}.details{position:sticky;top:82px;max-height:78vh;overflow:auto;background:#fff;border:1px solid #d8e0ea;border-radius:10px;padding:14px}.details h2{margin:0 0 8px;font-size:17px}.details h3{margin:12px 0 5px;font-size:13px;color:#3f5973}.table-detail{padding:9px 0;border-top:1px solid #e5eaf0}.table-detail summary{cursor:pointer;font-weight:650;overflow-wrap:anywhere}.table-detail[open] summary{color:#175d91}.independent{display:inline-block;margin-left:7px;padding:2px 6px;border-radius:10px;background:#fff3ce;color:#765c13;font-size:10px;font-weight:600}.detail-actions{margin:8px 0}.table-wrap{overflow:auto}table{width:100%;border-collapse:collapse;font-size:12px}th,td{text-align:left;padding:5px;border-bottom:1px solid #e8edf2;overflow-wrap:anywhere}.relations{margin:0;padding-left:19px;font-size:12px}.relations li{padding:4px 0}.empty-message{color:#62758b}'
        '@media(max-width:950px){header{position:static;align-items:flex-start;flex-direction:column}.layout{grid-template-columns:1fr}.details{position:static;max-height:none}}'
        '</style></head><body><header><div><h1>' + _escape(title) + '</h1><a href="/">返回数据库</a></div><nav aria-label="导出">'
        + export_links + '</nav></header><main><div class="toolbar"><label for="table-search">搜索数据表</label><input id="table-search" type="search" placeholder="输入表名筛选" autocomplete="off"><span>缩放</span>'
        '<button type="button" data-zoom="out" aria-label="缩小">−</button><span id="zoom-level" aria-live="polite">100%</span><button type="button" data-zoom="in" aria-label="放大">＋</button><button type="button" data-zoom="fit">适合窗口</button><button type="button" data-zoom="reset">重置</button></div>'
        '<div class="layout"><section class="diagram" aria-label="数据表关系图">' + svg + '</section><aside class="details"><h2>表结构</h2>'
        + ("".join(sections) or '<p class="empty-message">数据库中没有用户表。</p>')
        + '<h2>外键关系</h2>' + (('<ul class="relations">' + "".join(relationship_rows) + '</ul>') if relationship_rows else '<p class="empty-message">没有显式外键关系，各表以独立表展示。</p>')
        + '</aside></div></main><script>' + _html_script(focus_json) + '</script></body></html>'
    )


__all__ = ["render_svg", "render_html"]
