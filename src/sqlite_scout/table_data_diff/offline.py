"""Standalone HTML reports for table data differences."""

from __future__ import annotations

import base64
import json
import math
from pathlib import Path
from typing import Any, Sequence


def render_html(
    result: dict[str, Any],
    records: Sequence[dict[str, Any]] | None = None,
    change_type: str | None = None,
    *,
    truncation_limit: int | None = None,
) -> str:
    """Render comparison results as a self-contained, script-safe HTML report."""
    selected_records = result["records"] if records is None else records
    payload = {
        "before": str(result["before"]),
        "after": str(result["after"]),
        "before_table": str(result["before_table"]),
        "after_table": str(result["after_table"]),
        "before_count": result["before_count"],
        "after_count": result["after_count"],
        "key_columns": list(result["key_columns"]),
        "compare_columns": list(result.get("compare_columns", result["common_columns"])),
        "counts": dict(result["counts"]),
        "change_type": change_type,
        "truncation_limit": truncation_limit,
        "records": [
            {
                "status": str(record["status"]),
                "key": _json_safe(record["key"]),
                "before_exists": record["before"] is not None,
                "after_exists": record["after"] is not None,
                "changes": [
                    {
                        "column": str(change["column"]),
                        "before": _json_safe(change["before"]),
                        "after": _json_safe(change["after"]),
                    }
                    for change in record["changes"]
                ],
            }
            for record in selected_records
        ],
    }
    serialized = json.dumps(payload, ensure_ascii=True, separators=(",", ":"), allow_nan=False)
    serialized = (
        serialized.replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
        .replace("\u2028", "\\u2028")
        .replace("\u2029", "\\u2029")
    )
    return _DOCUMENT.replace("__REPORT_JSON__", serialized)


def write_html(
    result: dict[str, Any],
    records: Sequence[dict[str, Any]],
    destination: str | Path,
    change_type: str | None = None,
    *,
    truncation_limit: int | None = None,
) -> Path:
    """Write a standalone HTML report to ``destination`` and return its path."""
    path = Path(destination).expanduser().resolve()
    input_paths = (
        Path(result["before"]).expanduser().resolve(),
        Path(result["after"]).expanduser().resolve(),
    )
    if path in input_paths or (
        path.exists()
        and any(input_path.exists() and path.samefile(input_path) for input_path in input_paths)
    ):
        raise ValueError("HTML 报告路径不能覆盖变化前或变化后的数据库。")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        render_html(result, records, change_type, truncation_limit=truncation_limit),
        encoding="utf-8",
    )
    return path


def _json_safe(value: Any) -> Any:
    if value is None or isinstance(value, (str, bool)):
        return value
    if isinstance(value, int):
        if abs(value) > 2**53 - 1:
            return {"kind": "integer", "value": str(value)}
        return value
    if isinstance(value, float):
        if math.isfinite(value):
            return value
        return {"kind": "real", "value": str(value)}
    if isinstance(value, bytes):
        return {"kind": "blob", "value": base64.b64encode(value).decode("ascii")}
    if isinstance(value, dict):
        return {str(key): _json_safe(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json_safe(item) for item in value]
    return str(value)


_DOCUMENT = """<!doctype html>
<html lang="zh-CN">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>SQLite Scout · 表数据差异离线报告</title>
  <style>
    :root { color: #1d2a36; background: #f4f7f9; font: 15px/1.5 system-ui, -apple-system, "Segoe UI", sans-serif; }
    * { box-sizing: border-box; }
    body { margin: 0; }
    header { padding: 20px max(20px, calc((100vw - 1080px) / 2)); background: #fff; border-bottom: 1px solid #dfe6eb; }
    header strong { font-size: 18px; }
    main { max-width: 1080px; margin: 30px auto; padding: 0 20px; }
    h1 { margin: 0 0 5px; font-size: 28px; }
    h2 { margin: 0; font-size: 19px; }
    p { margin: 0; }
    .muted { color: #657482; }
    .panel { margin: 18px 0; padding: 20px; background: #fff; border: 1px solid #dfe6eb; border-radius: 10px; }
    .sources { display: grid; grid-template-columns: 1fr 1fr; gap: 18px; margin-top: 20px; }
    .source { min-width: 0; }
    .source strong { display: block; margin-bottom: 4px; }
    .source-path { overflow-wrap: anywhere; color: #526473; }
    .metadata { display: flex; flex-wrap: wrap; gap: 8px 20px; margin-top: 16px; color: #526473; }
    .counts { display: flex; flex-wrap: wrap; gap: 10px; margin-top: 18px; }
    .count { min-width: 110px; padding: 9px 12px; background: #eff4f6; border-radius: 7px; }
    .count strong { display: block; font-size: 20px; }
    .added { color: #176b43; }
    .deleted { color: #a53d32; }
    .modified { color: #805800; }
    .filters { display: flex; align-items: end; gap: 14px; margin: 18px 0 12px; }
    label { display: flex; flex-direction: column; gap: 5px; font-weight: 600; }
    label.search { flex: 1; }
    select, input { min-height: 40px; padding: 7px 10px; color: inherit; background: #fff; border: 1px solid #cbd5dc; border-radius: 6px; font: inherit; }
    #result-count { margin-bottom: 10px; }
    .record { border-top: 1px solid #e7ecef; }
    .record:last-child { border-bottom: 1px solid #e7ecef; }
    .record summary { display: flex; flex-wrap: wrap; align-items: center; gap: 8px 12px; padding: 13px 2px; cursor: pointer; }
    .record-key { display: flex; flex-wrap: wrap; gap: 5px; }
    .key-part { padding: 2px 7px; color: #526473; background: #eff4f6; border-radius: 4px; }
    .badge { padding: 2px 8px; border-radius: 20px; font-size: 13px; font-weight: 700; }
    .badge.added { background: #ebf6ef; }
    .badge.deleted { background: #fff0ee; }
    .badge.modified { background: #fff6e7; }
    .table-wrap { padding: 0 0 14px; overflow-x: auto; }
    table { width: 100%; border-collapse: collapse; }
    th, td { min-width: 180px; padding: 9px 10px; border: 1px solid #e1e7eb; text-align: left; vertical-align: top; }
    th { background: #f7f9fa; }
    th:first-child { min-width: 140px; }
    .value-kind { display: inline-block; margin-bottom: 5px; padding: 1px 6px; color: #526473; background: #eef2f4; border-radius: 4px; font-size: 12px; }
    pre { margin: 0; white-space: pre-wrap; overflow-wrap: anywhere; font: inherit; }
    .missing { color: #657482; font-style: italic; }
    .empty { padding: 18px 4px; color: #657482; }
    footer { padding: 0 20px 24px; color: #657482; text-align: center; }
    @media (max-width: 650px) { .sources { grid-template-columns: 1fr; } .filters { align-items: stretch; flex-direction: column; } }
  </style>
</head>
<body>
  <header><strong>SQLite Scout</strong><span class="muted"> · 只读比较 · 离线报告</span></header>
  <main>
    <section class="panel">
      <h1>表数据差异报告</h1>
      <p class="muted">报告文件可离线打开；筛选和搜索仅在本地浏览器中执行。</p>
      <div class="sources">
        <div class="source"><strong>变化前数据库</strong><div id="before-source" class="source-path"></div><div id="before-count" class="muted"></div></div>
        <div class="source"><strong>变化后数据库</strong><div id="after-source" class="source-path"></div><div id="after-count" class="muted"></div></div>
      </div>
      <div class="metadata">
        <span>比较表：<strong id="table-label"></strong></span>
        <span>比较键：<strong id="key-label"></strong></span>
        <span>参与比较字段：<strong id="column-label"></strong></span>
      </div>
      <div id="counts" class="counts"></div>
    </section>
    <section class="panel">
      <h2>差异明细</h2>
      <p id="truncation-notice" class="muted" hidden></p>
      <div class="filters">
        <label>差异类型
          <select id="category-filter"><option value="全部">全部</option><option value="新增">新增</option><option value="删除">删除</option><option value="修改">修改</option></select>
        </label>
        <label class="search">搜索比较键字段或值
          <input id="key-search" type="search" placeholder="输入比较键字段名或值">
        </label>
      </div>
      <p id="result-count" class="muted"></p>
      <div id="records"></div>
    </section>
  </main>
  <footer>数据库以只读方式比较；本报告不包含可执行 SQL 或远程资源。</footer>
  <script id="report-data" type="application/json">__REPORT_JSON__</script>
  <script>
    (() => {
      const decodeReport = (value) => {
        if (typeof value === "string") {
          return value.replace(/&(?:amp|lt|gt);/g, (entity) => ({
            "&amp;": "&", "&lt;": "<", "&gt;": ">",
          })[entity]);
        }
        if (Array.isArray(value)) return value.map(decodeReport);
        if (value && typeof value === "object") {
          return Object.fromEntries(Object.entries(value).map(([key, item]) => [decodeReport(key), decodeReport(item)]));
        }
        return value;
      };
      const report = decodeReport(JSON.parse(document.getElementById("report-data").textContent));
      const categoryFilter = document.getElementById("category-filter");
      const keySearch = document.getElementById("key-search");
      const recordsRoot = document.getElementById("records");
      const text = (tag, value, className = "") => {
        const node = document.createElement(tag);
        if (className) node.className = className;
        node.textContent = value == null ? "" : String(value);
        return node;
      };
      const valueParts = (value) => {
        if (value === null) return { kind: "（SQL NULL）", text: "" };
        if (value === "") return { kind: "（空字符串）", text: "\\"\\"" };
        if (value && typeof value === "object") {
          if (value.kind === "blob") return { kind: "BLOB · Base64", text: value.value };
          if (value.kind === "integer") return { kind: "整数", text: value.value };
          if (value.kind === "real") return { kind: "实数", text: value.value };
        }
        if (typeof value === "number") return { kind: Number.isInteger(value) ? "整数" : "实数", text: String(value) };
        if (typeof value === "boolean") return { kind: "布尔值", text: String(value) };
        return { kind: "文本", text: String(value) };
      };
      const searchValue = (value) => {
        if (value === null) return "SQL NULL";
        if (value === "") return "空字符串";
        if (value && typeof value === "object" && value.value !== undefined) return String(value.value);
        return String(value);
      };
      const addValue = (cell, exists, value) => {
        if (!exists) {
          cell.append(text("span", "该行不存在", "missing"));
          return;
        }
        const parts = valueParts(value);
        cell.append(text("span", parts.kind, "value-kind"));
        if (parts.text !== "") cell.append(text("pre", parts.text));
      };
      const renderRecord = (record) => {
        const details = document.createElement("details");
        details.className = "record";
        const summary = document.createElement("summary");
        const badge = text("span", record.status, `badge ${record.status === "新增" ? "added" : record.status === "删除" ? "deleted" : "modified"}`);
        const key = document.createElement("span");
        key.className = "record-key";
        for (const [name, value] of Object.entries(record.key)) {
          const parts = valueParts(value);
          key.append(text("span", `${name} = ${parts.kind}${parts.text ? `：${parts.text}` : ""}`, "key-part"));
        }
        summary.append(badge, key);
        details.append(summary);
        const wrap = document.createElement("div");
        wrap.className = "table-wrap";
        const table = document.createElement("table");
        const head = document.createElement("thead");
        const headRow = document.createElement("tr");
        for (const label of ["字段", "变化前", "变化后"]) headRow.append(text("th", label));
        head.append(headRow);
        const body = document.createElement("tbody");
        for (const change of record.changes) {
          const row = document.createElement("tr");
          row.append(text("th", change.column));
          const beforeCell = document.createElement("td");
          const afterCell = document.createElement("td");
          addValue(beforeCell, record.before_exists, change.before);
          addValue(afterCell, record.after_exists, change.after);
          row.append(beforeCell, afterCell);
          body.append(row);
        }
        if (!record.changes.length) {
          const row = document.createElement("tr");
          const cell = text("td", "该记录没有选中字段值可展示。", "empty");
          cell.colSpan = 3;
          row.append(cell);
          body.append(row);
        }
        table.append(head, body);
        wrap.append(table);
        details.append(wrap);
        return details;
      };
      const render = () => {
        const category = categoryFilter.value;
        const query = keySearch.value.trim().toLocaleLowerCase();
        const filtered = report.records.filter((record) => {
          if (category !== "全部" && record.status !== category) return false;
          if (!query) return true;
          const searchableKey = Object.entries(record.key)
            .map(([name, value]) => `${name} ${searchValue(value)}`).join(" ").toLocaleLowerCase();
          return searchableKey.includes(query);
        });
        recordsRoot.replaceChildren();
        if (filtered.length) {
          for (const record of filtered) recordsRoot.append(renderRecord(record));
        } else {
          const message = report.truncation_limit === 0
            ? "差异明细未包含在此报告中。" : "没有符合筛选条件的差异记录。";
          recordsRoot.append(text("p", message, "empty"));
        }
        document.getElementById("result-count").textContent = `显示 ${filtered.length} 条差异`;
      };
      document.getElementById("before-source").textContent = report.before;
      document.getElementById("after-source").textContent = report.after;
      document.getElementById("before-count").textContent = `记录总数：${report.before_count}`;
      document.getElementById("after-count").textContent = `记录总数：${report.after_count}`;
      document.getElementById("table-label").textContent = report.before_table === report.after_table
        ? report.before_table : `${report.before_table} → ${report.after_table}`;
      document.getElementById("key-label").textContent = report.key_columns.join("、");
      document.getElementById("column-label").textContent = report.compare_columns.length ? report.compare_columns.join("、") : "未选择字段";
      if (report.truncation_limit !== null) {
        const notice = document.getElementById("truncation-notice");
        notice.textContent = `明细已截断，仅包含前 ${report.truncation_limit} 条差异，汇总仍按全部差异统计。`;
        notice.hidden = false;
      }
      const countRoot = document.getElementById("counts");
      for (const [label, kind] of [["新增", "added"], ["删除", "deleted"], ["修改", "modified"]]) {
        const count = document.createElement("div");
        count.className = `count ${kind}`;
        count.append(text("strong", report.counts[label]), text("span", `${label}记录`));
        countRoot.append(count);
      }
      if (report.change_type) categoryFilter.value = report.change_type;
      categoryFilter.addEventListener("change", render);
      keySearch.addEventListener("input", render);
      render();
    })();
  </script>
</body>
</html>
"""


__all__ = ["render_html", "write_html"]
