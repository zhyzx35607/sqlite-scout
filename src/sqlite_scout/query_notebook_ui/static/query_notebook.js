(() => {
  const $ = (selector) => document.querySelector(selector);
  const API_ROOT = $(".layout").dataset.apiRoot;
  const queryList = $("#query-list");
  const form = $("#query-form");
  const nameInput = $("#query-name");
  const sqlInput = $("#query-sql");
  const descriptionInput = $("#parameter-descriptions");
  const runCard = $("#run-card");
  const parameterFields = $("#parameter-fields");
  const result = $("#query-result");
  let queries = [];
  let activeQuery = null;
  let currentPage = 1;
  let currentPages = 1;

  const showNotice = (message, kind = "") => {
    const notice = $("#notice");
    notice.textContent = message;
    notice.className = `notice ${kind}`;
  };

  const request = async (url, options = {}) => {
    const response = await fetch(url, options);
    const payload = await response.json();
    if (!response.ok) throw new Error(payload.error || "请求失败。");
    return payload;
  };

  const jsonOptions = (method, body) => ({
    method,
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });

  const renderList = () => {
    queryList.replaceChildren();
    $("#list-empty").classList.toggle("hidden", queries.length > 0);
    for (const query of queries) {
      const item = document.createElement("li");
      const button = document.createElement("button");
      button.type = "button";
      button.className = "query-item";
      button.classList.toggle("active", activeQuery?.id === query.id);
      const title = document.createElement("strong");
      title.textContent = query.name;
      const detail = document.createElement("span");
      detail.textContent = `${query.parameter_names.length} 个参数`;
      button.append(title, detail);
      button.addEventListener("click", () => selectQuery(query.id));
      item.append(button);
      queryList.append(item);
    }
  };

  const resetForm = () => {
    activeQuery = null;
    nameInput.value = "";
    sqlInput.value = "";
    descriptionInput.value = "";
    resetPagination();
    $("#editor-title").textContent = "新建查询";
    $("#save-query").textContent = "保存查询";
    $("#saved-actions").classList.add("hidden");
    runCard.classList.add("hidden");
    result.replaceChildren();
    result.append(emptyMessage("保存或选择一条查询后即可运行。"));
    renderList();
  };

  const emptyMessage = (message) => {
    const paragraph = document.createElement("p");
    paragraph.className = "empty";
    paragraph.textContent = message;
    return paragraph;
  };

  const resetPagination = () => {
    currentPage = 1;
    currentPages = 1;
    $("#pager").classList.add("hidden");
    $("#page-label").textContent = "";
    $("#previous-page").disabled = true;
    $("#next-page").disabled = true;
  };

  const selectQuery = async (id) => {
    try {
      const payload = await request(`${API_ROOT}/${encodeURIComponent(id)}`);
      activeQuery = payload.query;
      nameInput.value = activeQuery.name;
      sqlInput.value = activeQuery.sql;
      descriptionInput.value = JSON.stringify(activeQuery.parameter_descriptions, null, 2);
      $("#editor-title").textContent = "编辑查询";
      $("#save-query").textContent = "保存修改";
      $("#saved-actions").classList.remove("hidden");
      renderRunForm(activeQuery);
      resetPagination();
      result.replaceChildren(emptyMessage("填写参数后运行查询。"));
      renderList();
      showNotice("");
    } catch (error) {
      showNotice(error.message, "error");
    }
  };

  const renderRunForm = (query) => {
    parameterFields.replaceChildren();
    $("#run-title").textContent = query.name;
    $("#saved-sql").textContent = query.sql;
    for (const name of query.parameter_names) {
      const label = document.createElement("label");
      label.htmlFor = `parameter-${name}`;
      label.textContent = query.parameter_descriptions[name]
        ? `${query.parameter_descriptions[name]}（${name}）`
        : name;
      const input = document.createElement("input");
      input.id = `parameter-${name}`;
      input.name = name;
      input.type = "text";
      input.autocomplete = "off";
      input.dataset.parameter = name;
      parameterFields.append(label, input);
    }
    runCard.classList.remove("hidden");
  };

  const collectParameters = () => Object.fromEntries(
    [...parameterFields.querySelectorAll("[data-parameter]")].map((input) => [input.dataset.parameter, input.value]),
  );

  const renderResult = (payload) => {
    const table = document.createElement("table");
    table.className = "result-table";
    const head = document.createElement("thead");
    const headerRow = document.createElement("tr");
    for (const column of payload.columns || []) {
      const cell = document.createElement("th");
      cell.textContent = column;
      headerRow.append(cell);
    }
    head.append(headerRow);
    const body = document.createElement("tbody");
    const rows = payload.rows || [];
    if (rows.length) {
      for (const row of rows) {
        const tr = document.createElement("tr");
        for (const value of row) {
          const cell = document.createElement("td");
          cell.textContent = value === null ? "NULL" : typeof value === "object" ? JSON.stringify(value) : String(value);
          tr.append(cell);
        }
        body.append(tr);
      }
    } else {
      const tr = document.createElement("tr");
      const cell = document.createElement("td");
      cell.className = "empty-cell";
      cell.colSpan = Math.max((payload.columns || []).length, 1);
      cell.textContent = "没有匹配的数据。";
      tr.append(cell);
      body.append(tr);
    }
    table.append(head, body);
    result.replaceChildren(table);
    if (payload.truncated) {
      const note = document.createElement("p");
      note.className = "hint";
      note.textContent = "预览结果已达到读取上限，下载 CSV 可获取完整查询结果。";
      result.append(note);
    }
    currentPage = payload.page || 1;
    currentPages = payload.pages || 1;
    $("#pager").classList.toggle("hidden", currentPages <= 1);
    $("#page-label").textContent = `第 ${currentPage} / ${currentPages} 页`;
    $("#previous-page").disabled = currentPage <= 1;
    $("#next-page").disabled = currentPage >= currentPages;
  };

  const runQuery = async (page = 1) => {
    if (!activeQuery) return;
    showNotice("正在执行只读查询…");
    try {
      const payload = await request(`${API_ROOT}/${encodeURIComponent(activeQuery.id)}/run`, jsonOptions("POST", {
        parameters: collectParameters(),
        page,
        page_size: 100,
      }));
      renderResult(payload);
      showNotice(`查询完成，当前显示 ${payload.count || 0} 行。`, "success");
    } catch (error) {
      showNotice(error.message, "error");
    }
  };

  const downloadCsv = async () => {
    if (!activeQuery) return;
    try {
      const response = await fetch(`${API_ROOT}/${encodeURIComponent(activeQuery.id)}/csv`, jsonOptions("POST", {
        parameters: collectParameters(),
      }));
      if (!response.ok) {
        const payload = await response.json();
        throw new Error(payload.error || "CSV 导出失败。");
      }
      const link = document.createElement("a");
      link.href = URL.createObjectURL(await response.blob());
      link.download = "sqlite-scout-query-notebook.csv";
      document.body.append(link);
      link.click();
      link.remove();
      window.setTimeout(() => URL.revokeObjectURL(link.href), 1000);
      showNotice("查询结果 CSV 已下载。", "success");
    } catch (error) {
      showNotice(error.message, "error");
    }
  };

  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    let descriptions;
    const rawDescriptions = descriptionInput.value.trim();
    try {
      descriptions = rawDescriptions ? JSON.parse(rawDescriptions) : {};
    } catch (_error) {
      showNotice("参数说明 JSON 格式无效。", "error");
      return;
    }
    if (!descriptions || typeof descriptions !== "object" || Array.isArray(descriptions)) {
      showNotice("参数说明必须是 JSON 对象。", "error");
      return;
    }
    const body = { name: nameInput.value, sql: sqlInput.value, parameter_descriptions: descriptions };
    try {
      const payload = await request(
        activeQuery ? `${API_ROOT}/${encodeURIComponent(activeQuery.id)}` : API_ROOT,
        jsonOptions(activeQuery ? "PUT" : "POST", body),
      );
      await refreshList();
      await selectQuery(payload.query.id);
      showNotice("查询笔记已保存。", "success");
    } catch (error) {
      showNotice(error.message, "error");
    }
  });

  const refreshList = async () => {
    const payload = await request(API_ROOT);
    queries = payload.queries;
    renderList();
  };

  $("#new-query").addEventListener("click", resetForm);
  $("#cancel-edit").addEventListener("click", resetForm);
  $("#copy-query").addEventListener("click", async () => {
    if (!activeQuery) return;
    try {
      const payload = await request(`${API_ROOT}/${encodeURIComponent(activeQuery.id)}/copy`, { method: "POST" });
      await refreshList();
      await selectQuery(payload.query.id);
      showNotice("已复制查询笔记。", "success");
    } catch (error) {
      showNotice(error.message, "error");
    }
  });
  $("#delete-query").addEventListener("click", async () => {
    if (!activeQuery) return;
    try {
      await request(`${API_ROOT}/${encodeURIComponent(activeQuery.id)}`, { method: "DELETE" });
      await refreshList();
      resetForm();
      showNotice("查询笔记已删除。", "success");
    } catch (error) {
      showNotice(error.message, "error");
    }
  });
  $("#run-query").addEventListener("click", () => runQuery(1));
  $("#previous-page").addEventListener("click", () => currentPage > 1 && runQuery(currentPage - 1));
  $("#next-page").addEventListener("click", () => currentPage < currentPages && runQuery(currentPage + 1));
  $("#download-csv").addEventListener("click", downloadCsv);
  $("#copy-sql").addEventListener("click", async () => {
    if (!activeQuery) return;
    try {
      await navigator.clipboard.writeText(activeQuery.sql);
      showNotice("SQL 已复制。", "success");
    } catch (_error) {
      showNotice("复制失败，请展开 SQL 后手动复制。", "error");
    }
  });

  refreshList().catch((error) => showNotice(error.message, "error"));
})();
