(() => {
  const $ = (selector) => document.querySelector(selector);
  const tableSearch = $("#table-search");
  const tableList = $("#table-list");
  const title = $("#table-title");
  const schema = $("#schema");
  const dataTable = $("#data-table");
  const pager = $("#pager");
  const pageLabel = $("#page-label");
  const tableMeta = $("#table-meta");
  const notice = $("#notice");
  const editor = $("#sql-editor");
  const queryResult = $("#query-result");
  let activeTable = null;
  let activePage = 1;
  let activePages = 1;
  let latestSql = "";

  const escapeHtml = (value) => {
    const node = document.createElement("span");
    node.textContent = value == null ? "" : String(value);
    return node.innerHTML;
  };

  const valueText = (value) => {
    if (value === null || value === undefined) return "NULL";
    if (typeof value === "object") return JSON.stringify(value);
    return String(value);
  };

  const showNotice = (message, kind = "") => {
    notice.textContent = message || "";
    notice.className = `notice ${kind}`;
  };

  const renderRows = (payload) => {
    const columns = payload.columns || [];
    dataTable.querySelector("thead").innerHTML = `<tr>${columns.map((column) => `<th>${escapeHtml(column)}</th>`).join("")}</tr>`;
    const body = payload.rows || [];
    dataTable.querySelector("tbody").innerHTML = body.length
      ? body.map((row) => `<tr>${row.map((value) => `<td>${escapeHtml(valueText(value))}</td>`).join("")}</tr>`).join("")
      : `<tr><td class="empty" colspan="${Math.max(columns.length, 1)}">这一页没有数据。</td></tr>`;
  };

  const renderSchema = (fields) => {
    schema.innerHTML = fields && fields.length
      ? fields.map((field) => `<div class="field"><span class="field-name">${escapeHtml(field.name)}</span><span class="field-type">${escapeHtml(field.type)}</span>${field.pk ? '<span class="field-key">主键</span>' : ""}</div>`).join("")
      : `<span class="schema-empty">该表没有可展示的字段信息。</span>`;
  };

  const loadTable = async (table, page = 1) => {
    activeTable = table;
    activePage = page;
    title.textContent = table;
    showNotice("正在读取表数据…");
    try {
      const response = await fetch(`/api/table/${encodeURIComponent(table)}?page=${page}&page_size=25`);
      const payload = await response.json();
      if (!response.ok) throw new Error(payload.error || "读取表失败");
      renderSchema(payload.fields);
      renderRows(payload);
      activePages = payload.pages || 1;
      pageLabel.textContent = `第 ${payload.page} / ${activePages} 页`;
      pager.classList.toggle("hidden", activePages <= 1);
      $("#prev-page").disabled = payload.page <= 1;
      $("#next-page").disabled = payload.page >= activePages;
      tableMeta.textContent = `共 ${payload.total} 行 · 每页 ${payload.page_size} 行`;
      showNotice("已加载，数据库保持只读。", "success");
      document.querySelectorAll(".table-item").forEach((button) => button.classList.toggle("active", button.dataset.table === table));
    } catch (error) {
      showNotice(error.message, "error");
    }
  };

  const renderQuery = (payload) => {
    latestSql = payload.sql || editor.value;
    const columns = payload.columns || [];
    const rows = payload.rows || [];
    const limitNote = payload.truncated ? "（网页预览最多显示 2000 行；CSV 会导出完整结果）" : "";
    queryResult.innerHTML = `<div class="result-title">返回 ${payload.count || 0} 行${limitNote}</div><div class="data-wrap"><table class="data-table query-table"><thead><tr>${columns.map((column) => `<th>${escapeHtml(column)}</th>`).join("")}</tr></thead><tbody>${rows.length ? rows.map((row) => `<tr>${row.map((value) => `<td>${escapeHtml(valueText(value))}</td>`).join("")}</tr>`).join("") : `<tr><td class="empty" colspan="${Math.max(columns.length, 1)}">查询没有返回数据。</td></tr>`}</tbody></table></div>`;
  };

  const runQuery = async () => {
    const sql = editor.value.trim();
    if (!sql) {
      showNotice("请输入 SQL 查询。", "error");
      return;
    }
    showNotice("正在执行只读查询…");
    try {
      const response = await fetch("/api/query", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ sql }),
      });
      const payload = await response.json();
      if (!response.ok) throw new Error(payload.error || "查询失败");
      renderQuery(payload);
      showNotice(`查询完成，返回 ${payload.count} 行。`, "success");
    } catch (error) {
      showNotice(error.message, "error");
    }
  };

  const downloadCsv = async () => {
    const sql = editor.value.trim() || latestSql;
    if (!sql) {
      showNotice("请输入要导出的 SQL 查询。", "error");
      return;
    }
    try {
      const response = await fetch("/query.csv", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ sql }),
      });
      if (!response.ok) {
        const error = await response.json();
        throw new Error(error.error || "CSV 导出失败");
      }
      const blob = await response.blob();
      const link = document.createElement("a");
      link.href = URL.createObjectURL(blob);
      link.download = "sqlite-scout-query.csv";
      link.click();
      URL.revokeObjectURL(link.href);
      showNotice("CSV 已下载。", "success");
    } catch (error) {
      showNotice(error.message, "error");
    }
  };

  tableSearch.addEventListener("input", () => {
    const needle = tableSearch.value.trim().toLowerCase();
    let visible = 0;
    document.querySelectorAll(".table-item").forEach((button) => {
      const matches = button.dataset.table.toLowerCase().includes(needle);
      button.hidden = !matches;
      if (matches) visible += 1;
    });
    $("#table-count").textContent = `${visible}/${document.querySelectorAll(".table-item").length}`;
  });
  document.querySelectorAll(".table-item").forEach((button) => button.addEventListener("click", () => loadTable(button.dataset.table)));
  $("#prev-page").addEventListener("click", () => activeTable && activePage > 1 && loadTable(activeTable, activePage - 1));
  $("#next-page").addEventListener("click", () => activeTable && activePage < activePages && loadTable(activeTable, activePage + 1));
  $("#run-query").addEventListener("click", runQuery);
  $("#download-csv").addEventListener("click", downloadCsv);
  document.querySelectorAll("[data-sql]").forEach((button) => button.addEventListener("click", () => {
    editor.value = button.dataset.sql;
    runQuery();
  }));
  editor.addEventListener("keydown", (event) => {
    if ((event.ctrlKey || event.metaKey) && event.key === "Enter") {
      event.preventDefault();
      runQuery();
    }
  });

  const firstTable = document.querySelector(".table-item");
  if (firstTable) loadTable(firstTable.dataset.table);
})();
