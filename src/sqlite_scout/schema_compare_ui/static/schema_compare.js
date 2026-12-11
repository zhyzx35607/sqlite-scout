(() => {
  const form = document.getElementById("compare-form");
  const notice = document.getElementById("notice");
  const results = document.getElementById("results");
  const tableResults = document.getElementById("table-results");
  const compareButton = document.getElementById("compare-button");
  const reportButton = document.getElementById("download-report");
  const csvButton = document.getElementById("download-csv");
  const changeFilter = document.getElementById("change-filter");
  let currentResult = null;

  const text = (tag, value, className) => {
    const node = document.createElement(tag);
    if (className) node.className = className;
    node.textContent = value == null || value === "" ? "—" : String(value);
    return node;
  };

  const columnText = (column) => {
    if (!column) return "—";
    const parts = [column.type || "无类型"];
    if (column.notnull) parts.push("非空");
    if (column.default !== null && column.default !== undefined) parts.push(`默认 ${column.default}`);
    if (column.pk) parts.push(`主键(${column.pk})`);
    if (column.hidden) parts.push("生成/隐藏字段");
    return parts.join(" · ");
  };

  const indexText = (index) => {
    if (!index) return "—";
    const columns = (index.columns || []).map((column) =>
      `${column.name || "表达式"}${column.descending ? " 降序" : ""}${column.collation && column.collation.toUpperCase() !== "BINARY" ? ` COLLATE ${column.collation}` : ""}`
    ).join("，") || "无字段";
    const definition = index.sql ? ` · ${index.sql}` : "";
    return `${index.unique ? "唯一" : "普通"}索引 · ${columns}${index.partial ? " · 部分索引" : ""}${definition}`;
  };

  const catalogLink = (tableName, side, label, kind = "", item = "") => {
    const url = new URL(`${results.dataset.catalogUrl}${encodeURIComponent(currentResult.comparison_id)}/${side}`, window.location.href);
    url.searchParams.set("table", tableName);
    if (kind) {
      url.searchParams.set("kind", kind);
      url.searchParams.set("item", item);
    }
    url.hash = "catalog-target";
    const link = text("a", label, kind ? "definition-link" : "catalog-link");
    link.href = url.toString();
    link.dataset.side = side;
    link.target = "_blank";
    link.rel = "noopener";
    return link;
  };

  const appendChangeRows = (table, tableName, type, kind, changes, describe) => {
    for (const change of changes || []) {
      const row = document.createElement("tr");
      [type, change.status, change.name].forEach((value) =>
        row.append(text("td", value))
      );
      for (const side of ["before", "after"]) {
        const cell = document.createElement("td");
        if (change[side]) cell.append(catalogLink(tableName, side, describe(change[side]), kind, change.name));
        else cell.textContent = "—";
        row.append(cell);
      }
      table.querySelector("tbody").append(row);
    }
  };

  const renderTable = (item) => {
    const details = document.createElement("details");
    details.className = "table-result";
    const summary = document.createElement("summary");
    const badgeClass = item.status === "新增表" ? "added" : item.status === "删除表" ? "deleted" : item.status === "无结构变化" ? "" : "changed";
    summary.append(text("span", item.status, `badge ${badgeClass}`), text("span", item.name, "table-name"));
    details.append(summary);

    const wrapper = document.createElement("div");
    wrapper.className = "detail-wrap";
    const table = document.createElement("table");
    table.className = "detail-table";
    const head = document.createElement("thead");
    const headerRow = document.createElement("tr");
    ["对象", "变化", "名称", "对比前", "对比后"].forEach((value) => headerRow.append(text("th", value)));
    head.append(headerRow);
    table.append(head, document.createElement("tbody"));
    appendChangeRows(table, item.name, "字段", "column", item.column_changes, columnText);
    if (item.column_order_change) {
      const order = item.column_order_change;
      const row = document.createElement("tr");
      ["字段", "字段顺序变化", "字段顺序", order.before.join("，"), order.after.join("，")].forEach((value) =>
        row.append(text("td", value))
      );
      table.querySelector("tbody").append(row);
    }
    appendChangeRows(table, item.name, "索引", "index", item.index_changes, indexText);
    const body = table.querySelector("tbody");
    if (!body.children.length) {
      const row = document.createElement("tr");
      const cell = text("td", item.status === "无结构变化" ? "此表结构没有变化。" : "表结构已新增或删除。", "empty");
      cell.colSpan = 5;
      row.append(cell);
      body.append(row);
    }
    wrapper.append(table);
    if (item.before_exists) wrapper.append(catalogLink(item.name, "before", "查看对比前结构"));
    if (item.after_exists) wrapper.append(catalogLink(item.name, "after", "查看对比后结构"));
    details.append(wrapper);
    return details;
  };

  const render = () => {
    if (!currentResult) return;
    const tables = currentResult.tables || [];
    const changed = tables.filter((table) => table.status !== "无结构变化");
    const added = tables.filter((table) => table.status === "新增表").length;
    const deleted = tables.filter((table) => table.status === "删除表").length;
    const modified = tables.filter((table) => !["新增表", "删除表", "无结构变化"].includes(table.status)).length;
    document.getElementById("result-meta").textContent = `${currentResult.before} → ${currentResult.after} · ${tables.length} 张表`;
    const counts = document.getElementById("counts");
    counts.replaceChildren(
      countCard("新增表", added, "added"),
      countCard("删除表", deleted, "deleted"),
      countCard("结构变化", modified, "changed"),
      countCard("无变化", tables.length - changed.length, "")
    );
    const visible = tables.filter((table) => {
      const hasColumnChanges = Boolean(table.column_order_change) || (table.column_changes || []).length > 0;
      const hasIndexChanges = (table.index_changes || []).length > 0;
      const tableExistsOnBothSides = table.before_exists && table.after_exists;
      switch (changeFilter.value) {
        case "columns": return tableExistsOnBothSides && hasColumnChanges;
        case "indexes": return tableExistsOnBothSides && hasIndexChanges;
        case "added": return table.status === "新增表";
        case "deleted": return table.status === "删除表";
        case "unchanged": return table.status === "无结构变化";
        case "all": return true;
        default: return table.status !== "无结构变化";
      }
    });
    tableResults.replaceChildren(...visible.map(renderTable));
    if (!visible.length) tableResults.append(text("p", "没有符合此变化类型的表。", "empty"));
  };

  const countCard = (label, number, kind) => {
    const card = document.createElement("div");
    card.className = `count ${kind}`;
    card.append(text("strong", number), document.createTextNode(label));
    return card;
  };

  const requestResult = async (url) => {
    const response = await fetch(url, { method: "POST", body: new FormData(form) });
    if (!response.ok) {
      const payload = await response.json().catch(() => ({}));
      throw new Error(payload.error || "比较失败，请检查所选文件。");
    }
    return response;
  };

  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    if (!form.reportValidity()) return;
    compareButton.disabled = true;
    notice.className = "notice";
    notice.textContent = "正在只读分析两个数据库的结构…";
    try {
      const response = await requestResult("/schema-compare/api/compare");
      currentResult = await response.json();
      results.classList.remove("hidden");
      reportButton.disabled = false;
      csvButton.disabled = false;
      notice.className = "notice success";
      notice.textContent = "比较完成，可以展开表查看字段和索引变化，或下载报告。";
      render();
    } catch (error) {
      currentResult = null;
      results.classList.add("hidden");
      reportButton.disabled = true;
      csvButton.disabled = true;
      notice.className = "notice error";
      notice.textContent = error.message;
    } finally {
      compareButton.disabled = false;
    }
  });

  form.querySelectorAll('input[type="file"]').forEach((input) => {
    input.addEventListener("change", () => {
      if (!currentResult) return;
      currentResult = null;
      results.classList.add("hidden");
      reportButton.disabled = true;
      csvButton.disabled = true;
      notice.className = "notice";
      notice.textContent = "数据库文件已更改，请重新比较后查看结果或下载报告。";
    });
  });

  const download = async (url) => {
    notice.className = "notice";
    notice.textContent = "正在生成文件…";
    try {
      const response = await requestResult(url);
      const blob = await response.blob();
      const disposition = response.headers.get("Content-Disposition") || "";
      const encodedName = disposition.match(/filename\*=UTF-8''([^;]+)/i);
      const plainName = disposition.match(/filename="?([^";]+)"?/i);
      const link = document.createElement("a");
      link.href = URL.createObjectURL(blob);
      link.download = encodedName
        ? decodeURIComponent(encodedName[1].trim())
        : plainName ? plainName[1] : "sqlite-scout-结构差异";
      link.click();
      URL.revokeObjectURL(link.href);
      notice.className = "notice success";
      notice.textContent = "文件已生成并开始下载。";
    } catch (error) {
      notice.className = "notice error";
      notice.textContent = error.message;
    }
  };

  reportButton.addEventListener("click", () => download("/schema-compare/api/report"));
  csvButton.addEventListener("click", () => download("/schema-compare/api/csv"));
  changeFilter.addEventListener("change", render);
})();
