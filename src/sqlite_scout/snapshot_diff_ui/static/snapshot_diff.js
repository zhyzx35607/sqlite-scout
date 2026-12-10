(() => {
  const $ = (selector) => document.querySelector(selector);
  const beforeFile = $("#before-file");
  const afterFile = $("#after-file");
  const tableSelect = $("#table-select");
  const compareButton = $("#compare-button");
  const notice = $("#notice");
  const results = $("#results");
  const statusFilter = $("#status-filter");
  const recordFilter = $("#record-filter");
  const pageSize = 25;
  let tables = [];
  let selectedResult = null;
  let page = 1;

  const escapeHtml = (value) => {
    const node = document.createElement("span");
    node.textContent = value == null ? "" : String(value);
    return node.innerHTML;
  };

  const displayValue = (value, missing = false, rowMissing = false) => {
    if (rowMissing) return "（记录不存在）";
    if (missing) return "（字段不存在）";
    if (value === null || value === undefined) return "NULL";
    if (typeof value === "object") return JSON.stringify(value);
    return String(value);
  };

  const showNotice = (message = "", kind = "") => {
    notice.textContent = message;
    notice.className = `notice ${kind}`;
  };

  const chosenFiles = () => beforeFile.files[0] && afterFile.files[0];

  const uploadForm = () => {
    const form = new FormData();
    form.append("before", beforeFile.files[0]);
    form.append("after", afterFile.files[0]);
    return form;
  };

  const inspectFiles = async () => {
    if (!chosenFiles()) {
      tables = [];
      tableSelect.disabled = true;
      compareButton.disabled = true;
      results.classList.add("hidden");
      $("#overview-section").classList.add("hidden");
      return;
    }
    selectedResult = null;
    results.classList.add("hidden");
    tableSelect.disabled = true;
    compareButton.disabled = true;
    showNotice("正在读取两份数据库的表结构…");
    try {
      const response = await fetch("/snapshot-diff/api/inspect", { method: "POST", body: uploadForm() });
      const payload = await response.json();
      if (!response.ok) throw new Error(payload.error || "无法读取数据库");
      tables = payload.tables || [];
      renderOverview(payload.all_tables || []);
      tableSelect.innerHTML = tables.length
        ? tables.map((table) => `<option value="${escapeHtml(table.name)}">${escapeHtml(table.name)}</option>`).join("")
        : '<option value="">没有两边同名的表</option>';
      tableSelect.disabled = tables.length === 0;
      if (tables.length) {
        tableSelect.value = tables[0].name;
        renderKeys();
        updateSelection();
        showNotice(`找到 ${tables.length} 张两边同名的表。`, "success");
      } else {
        $("#key-fields").innerHTML = "";
        $("#table-counts").textContent = "";
        showNotice("结构总览已显示，两份数据库没有可继续比较的同名表。", "success");
      }
    } catch (error) {
      tables = [];
      $("#overview-section").classList.add("hidden");
      showNotice(error.message, "error");
    }
  };

  const activeTable = () => tables.find((table) => table.name === tableSelect.value);

  const renderKeys = () => {
    const table = activeTable();
    const box = $("#key-fields");
    if (!table) {
      box.innerHTML = "";
      return;
    }
    box.innerHTML = table.columns.map((column) => {
      const checked = table.primary_key.includes(column) ? " checked" : "";
      return `<label class="key-field"><input type="checkbox" value="${escapeHtml(column)}"${checked}>${escapeHtml(column)}</label>`;
    }).join("") || '<small>两边没有同名字段可用作匹配键。</small>';
  };

  const updateSelection = () => {
    const table = activeTable();
    if (!table) return;
    $("#table-counts").textContent = `变化前 ${table.before_count} 行 · 变化后 ${table.after_count} 行`;
    const mode = $('input[name="key-mode"]:checked').value;
    const hasPrimary = table.primary_key.length > 0;
    const checked = [...$("#key-fields").querySelectorAll("input:checked")];
    const hasCustom = checked.length > 0;
    const customSelected = $('input[name="key-mode"][value="custom"]:checked') !== null;
    $("#key-fields").classList.toggle("hidden", !customSelected);
    compareButton.disabled = !chosenFiles() || (mode === "primary" ? !hasPrimary : !hasCustom);
  };

  const compare = async () => {
    const table = activeTable();
    if (!table || !chosenFiles()) return;
    const mode = $('input[name="key-mode"]:checked').value;
    const keys = [...$("#key-fields").querySelectorAll("input:checked")].map((input) => input.value);
    const form = uploadForm();
    form.append("table", table.name);
    form.append("mode", mode);
    form.append("keys", keys.join(","));
    compareButton.disabled = true;
    showNotice("正在只读比较记录…");
    try {
      const response = await fetch("/snapshot-diff/api/compare", { method: "POST", body: form });
      const payload = await response.json();
      if (!response.ok) throw new Error(payload.error || "比较失败");
      selectedResult = payload;
      page = 1;
      renderResults();
      results.classList.remove("hidden");
      showNotice("比较完成，原数据库保持不变。", "success");
    } catch (error) {
      showNotice(error.message, "error");
    } finally {
      updateSelection();
    }
  };

  const columnDefinition = (column) => {
    if (!column) return "（字段不存在）";
    const details = [column.type || "未声明类型"];
    if (column.notnull) details.push("非空");
    if (column.default !== null && column.default !== undefined) details.push(`默认值 ${column.default}`);
    if (column.pk) details.push(`主键序号 ${column.pk}`);
    return details.join(" · ");
  };

  const renderOverview = (allTables) => {
    const section = $("#overview-section");
    section.classList.remove("hidden");
    const statuses = ["新增表", "删除表", "字段变化", "无结构变化"];
    $("#overview-counts").innerHTML = statuses.map((status) => {
      const count = allTables.filter((table) => table.status === status).length;
      return `<div class="count"><strong>${count}</strong>${escapeHtml(status)}</div>`;
    }).join("");
    $("#overview-table thead").innerHTML = "<tr><th>表</th><th>状态</th><th>变化前行数</th><th>变化后行数</th><th>字段变化</th></tr>";
    $("#overview-table tbody").innerHTML = allTables.map((table) => {
      const changes = (table.column_changes || []).map((change) =>
        `${change.status}：${change.name}（${columnDefinition(change.before)} → ${columnDefinition(change.after)}）`
      ).join("；");
      return `<tr><td>${escapeHtml(table.name)}</td><td>${escapeHtml(table.status)}</td>
        <td>${table.before_count == null ? "—" : escapeHtml(table.before_count)}</td>
        <td>${table.after_count == null ? "—" : escapeHtml(table.after_count)}</td>
        <td>${escapeHtml(changes || "—")}</td></tr>`;
    }).join("") || '<tr><td colspan="5" class="empty">两份数据库都没有用户表。</td></tr>';
  };

  const renderStructure = () => {
    const changes = selectedResult.column_changes || [];
    const section = $("#schema-section");
    section.classList.toggle("hidden", changes.length === 0);
    if (!changes.length) return;
    $("#schema-table thead").innerHTML = "<tr><th>状态</th><th>字段</th><th>变化前定义</th><th>变化后定义</th></tr>";
    $("#schema-table tbody").innerHTML = changes.map((change) => `
      <tr><td>${escapeHtml(change.status)}</td><td>${escapeHtml(change.name)}</td>
      <td>${escapeHtml(columnDefinition(change.before))}</td><td>${escapeHtml(columnDefinition(change.after))}</td></tr>`).join("");
  };

  const currentRecords = () => {
    if (!selectedResult) return [];
    const kind = statusFilter.value;
    const term = recordFilter.value.trim().toLocaleLowerCase();
    return selectedResult.records.filter((record) => {
      if (kind !== "全部" && record.status !== kind) return false;
      if (!term) return true;
      return JSON.stringify(record).toLocaleLowerCase().includes(term);
    });
  };

  const visibleChanges = (record) => (record.changes || []).filter((change) =>
    !change.before_missing && !change.after_missing
  );

  const renderRecord = (record) => {
    const keys = Object.entries(record.key || {}).map(([name, value]) => `${name}=${displayValue(value)}`).join("，");
    const rowClass = { "新增": "added", "删除": "deleted", "修改": "modified" }[record.status] || "";
    const changes = visibleChanges(record);
    const changeNames = changes.map((change) => change.column).join("、");
    const rows = changes.map((change) => `<tr><td>${escapeHtml(change.column)}</td>
      <td><pre>${escapeHtml(displayValue(change.before, change.before_missing, change.before_row_missing))}</pre></td>
      <td><pre>${escapeHtml(displayValue(change.after, change.after_missing, change.after_row_missing))}</pre></td></tr>`).join("");
    return `<details class="record"><summary><span class="badge ${rowClass}">${escapeHtml(record.status)}</span>
      <span class="record-key">${escapeHtml(keys || "匹配记录")}</span><span class="muted">${escapeHtml(changeNames)}</span></summary>
      <div class="record-fields"><table><thead><tr><th>字段</th><th>变化前</th><th>变化后</th></tr></thead>
      <tbody>${rows || '<tr><td colspan="3" class="empty">该记录只有结构字段变化，详见上方结构字段变化。</td></tr>'}</tbody></table></div></details>`;
  };

  const renderResults = () => {
    if (!selectedResult) return;
    const result = selectedResult;
    $("#result-title").textContent = result.table;
    $("#result-meta").textContent = `变化前 ${result.before_count} 行 → 变化后 ${result.after_count} 行 · 按${result.key_source}（${result.key_columns.join("、")}）匹配`;
    const counts = result.counts;
    $("#counts").innerHTML = [
      ["新增", counts["新增"], "added"], ["删除", counts["删除"], "deleted"], ["修改", counts["修改"], "modified"],
    ].map(([label, count, kind]) => `<div class="count ${kind}"><strong>${count}</strong>${label}记录</div>`).join("");
    renderStructure();
    const filtered = currentRecords();
    const pages = Math.max(1, Math.ceil(filtered.length / pageSize));
    page = Math.min(page, pages);
    const visible = filtered.slice((page - 1) * pageSize, page * pageSize);
    $("#record-list").innerHTML = visible.length ? visible.map(renderRecord).join("") : '<div class="empty">没有符合条件的差异记录。</div>';
    $("#page-label").textContent = `${filtered.length} 条差异 · 第 ${page} / ${pages} 页`;
    $("#previous-page").disabled = page <= 1;
    $("#next-page").disabled = page >= pages;
  };

  const csvCell = (value) => `"${String(value ?? "").replaceAll('"', '""')}"`;

  const downloadCsv = () => {
    if (!selectedResult) return;
    const rows = [["表", "差异类型", "匹配字段", "变化字段", "变化前", "变化后"]];
    for (const record of currentRecords()) {
      const key = JSON.stringify(record.key || {});
      for (const change of visibleChanges(record)) {
        rows.push([
          selectedResult.table, record.status, key, change.column,
          displayValue(change.before, change.before_missing, change.before_row_missing),
          displayValue(change.after, change.after_missing, change.after_row_missing),
        ]);
      }
    }
    for (const change of selectedResult.column_changes || []) {
      rows.push([
        selectedResult.table, change.status, "", change.name,
        columnDefinition(change.before), columnDefinition(change.after),
      ]);
    }
    const csv = "\ufeff" + rows.map((row) => row.map(csvCell).join(",")).join("\r\n");
    const url = URL.createObjectURL(new Blob([csv], { type: "text/csv;charset=utf-8" }));
    const link = document.createElement("a");
    link.href = url;
    link.download = `${selectedResult.table}-差异.csv`;
    link.click();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  };

  beforeFile.addEventListener("change", inspectFiles);
  afterFile.addEventListener("change", inspectFiles);
  tableSelect.addEventListener("change", () => { renderKeys(); updateSelection(); });
  document.querySelectorAll('input[name="key-mode"]').forEach((input) => input.addEventListener("change", updateSelection));
  $("#key-fields").addEventListener("change", updateSelection);
  compareButton.addEventListener("click", compare);
  statusFilter.addEventListener("change", () => { page = 1; renderResults(); });
  recordFilter.addEventListener("input", () => { page = 1; renderResults(); });
  $("#previous-page").addEventListener("click", () => { page -= 1; renderResults(); });
  $("#next-page").addEventListener("click", () => { page += 1; renderResults(); });
  $("#download-csv").addEventListener("click", downloadCsv);
})();
