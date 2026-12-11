(() => {
  const $ = (selector) => document.querySelector(selector);
  const beforeFile = $("#before-file");
  const afterFile = $("#after-file");
  const beforeTableSelect = $("#before-table-select");
  const afterTableSelect = $("#after-table-select");
  const compareButton = $("#compare-button");
  const notice = $("#notice");
  const results = $("#results");
  const statusFilter = $("#status-filter");
  const recordFilter = $("#record-filter");
  const pageSize = 25;
  let beforeTables = [];
  let afterTables = [];
  let selectedResult = null;
  let page = 1;
  let inspectionVersion = 0;
  let comparisonVersion = 0;

  const escapeHtml = (value) => {
    const node = document.createElement("span");
    node.textContent = value == null ? "" : String(value);
    return node.innerHTML.replaceAll('"', "&quot;").replaceAll("'", "&#39;");
  };

  const displayValue = (value) => {
    if (value === null || value === undefined) return "（SQL NULL）";
    if (typeof value === "object") return value.integer ?? value.real ?? JSON.stringify(value);
    return String(value);
  };

  const showNotice = (message = "", kind = "") => {
    notice.textContent = message;
    notice.className = `notice ${kind}`;
  };

  const hasBothFiles = () => Boolean(beforeFile.files[0] && afterFile.files[0]);

  const uploadForm = () => {
    const form = new FormData();
    form.append("before", beforeFile.files[0]);
    form.append("after", afterFile.files[0]);
    return form;
  };

  const activeTables = () => ({
    before: beforeTables.find((table) => table.name === beforeTableSelect.value),
    after: afterTables.find((table) => table.name === afterTableSelect.value),
  });

  const clearResults = () => {
    selectedResult = null;
    results.classList.add("hidden");
  };

  const inspectFiles = async () => {
    const version = ++inspectionVersion;
    comparisonVersion += 1;
    clearResults();
    if (!hasBothFiles()) {
      beforeTables = [];
      afterTables = [];
      beforeTableSelect.disabled = true;
      afterTableSelect.disabled = true;
      beforeTableSelect.innerHTML = '<option value="">先选择两份数据库</option>';
      afterTableSelect.innerHTML = '<option value="">先选择两份数据库</option>';
      $("#key-fields").innerHTML = "";
      $("#table-counts").textContent = "";
      compareButton.disabled = true;
      showNotice(beforeFile.files[0] || afterFile.files[0] ? "请再选择另一份 SQLite 数据库。" : "");
      return;
    }
    beforeTableSelect.disabled = true;
    afterTableSelect.disabled = true;
    compareButton.disabled = true;
    beforeTableSelect.innerHTML = '<option value="">正在读取…</option>';
    afterTableSelect.innerHTML = '<option value="">正在读取…</option>';
    beforeTables = [];
    afterTables = [];
    $("#key-fields").innerHTML = "";
    $("#table-counts").textContent = "";
    showNotice("正在读取两份数据库的表结构…");
    try {
      const response = await fetch("/table-compare/api/inspect", { method: "POST", body: uploadForm() });
      const payload = await response.json();
      if (version !== inspectionVersion) return;
      if (!response.ok) throw new Error(payload.error || "无法读取数据库");
      beforeTables = payload.before_tables || [];
      afterTables = payload.after_tables || [];
      const options = (tables) => tables.length
        ? tables.map((table) => `<option value="${escapeHtml(table.name)}">${escapeHtml(table.name)}</option>`).join("")
        : '<option value="">没有用户表</option>';
      beforeTableSelect.innerHTML = options(beforeTables);
      afterTableSelect.innerHTML = options(afterTables);
      beforeTableSelect.disabled = beforeTables.length === 0;
      afterTableSelect.disabled = afterTables.length === 0;
      if (beforeTables.length && afterTables.length) {
        beforeTableSelect.value = beforeTables[0].name;
        afterTableSelect.value = afterTables.some((table) => table.name === beforeTables[0].name)
          ? beforeTables[0].name : afterTables[0].name;
        renderKeys();
        updateSelection();
        showNotice(`变化前 ${beforeTables.length} 张表，变化后 ${afterTables.length} 张表。请选择要对应比较的表。`, "success");
      } else {
        $("#key-fields").innerHTML = "";
        $("#table-counts").textContent = "";
        showNotice("至少一份数据库没有可比较的用户表。", "error");
      }
    } catch (error) {
      if (version !== inspectionVersion) return;
      beforeTables = [];
      afterTables = [];
      beforeTableSelect.innerHTML = '<option value="">无法读取数据库</option>';
      afterTableSelect.innerHTML = '<option value="">无法读取数据库</option>';
      beforeTableSelect.disabled = true;
      afterTableSelect.disabled = true;
      $("#key-fields").innerHTML = "";
      $("#table-counts").textContent = "";
      compareButton.disabled = true;
      showNotice(error.message, "error");
    }
  };

  const renderKeys = () => {
    const { before, after } = activeTables();
    const box = $("#key-fields");
    if (!before || !after) {
      box.innerHTML = "";
      return;
    }
    const commonColumns = before.columns.filter((column) => after.columns.includes(column));
    const primaryKey = JSON.stringify(before.primary_key) === JSON.stringify(after.primary_key) ? before.primary_key : [];
    box.innerHTML = commonColumns.map((column) => {
      const checked = primaryKey.includes(column) ? " checked" : "";
      return `<label class="key-field"><input type="checkbox" value="${escapeHtml(column)}"${checked}>${escapeHtml(column)}</label>`;
    }).join("") || "<span class=\"muted\">两边没有同名字段可作为匹配键。</span>";
  };

  const updateSelection = () => {
    const { before, after } = activeTables();
    if (!before || !after) return;
    const keys = [...$("#key-fields").querySelectorAll("input:checked")];
    const keyNames = keys.map((input) => input.value);
    const samePrimaryKey = JSON.stringify(before.primary_key) === JSON.stringify(after.primary_key);
    const source = samePrimaryKey && before.primary_key.length && before.primary_key.join("\0") === keyNames.join("\0")
      ? "已选用两边相同的主键"
      : keyNames.length ? `已选择 ${keyNames.length} 个匹配字段` : "请选择匹配字段";
    const counts = before.count == null || after.count == null
      ? ""
      : ` · 变化前 ${before.count} 行 → 变化后 ${after.count} 行`;
    $("#table-counts").textContent = source + counts;
    compareButton.disabled = !hasBothFiles() || keyNames.length === 0;
  };

  const compare = async () => {
    const { before, after } = activeTables();
    if (!before || !after || !hasBothFiles()) return;
    const version = ++comparisonVersion;
    clearResults();
    const form = uploadForm();
    form.append("table", before.name);
    form.append("after_table", after.name);
    for (const input of $("#key-fields").querySelectorAll("input:checked")) form.append("keys", input.value);
    compareButton.disabled = true;
    showNotice("正在只读比较记录…");
    try {
      const response = await fetch("/table-compare/api/compare", { method: "POST", body: form });
      const payload = await response.json();
      if (version !== comparisonVersion) return;
      if (!response.ok) throw new Error(payload.error || "比较失败");
      selectedResult = payload;
      page = 1;
      statusFilter.value = "全部";
      recordFilter.value = "";
      renderResults();
      results.classList.remove("hidden");
      showNotice("比较完成，原数据库保持不变。", "success");
    } catch (error) {
      if (version !== comparisonVersion) return;
      showNotice(error.message, "error");
    } finally {
      if (version === comparisonVersion) updateSelection();
    }
  };

  const currentRecords = () => {
    if (!selectedResult) return [];
    const kind = statusFilter.value;
    const term = recordFilter.value.trim().toLocaleLowerCase();
    return selectedResult.records.filter((record) => {
      if (kind !== "全部" && record.status !== kind) return false;
      return !term || JSON.stringify(record).toLocaleLowerCase().includes(term);
    });
  };

  const renderRecord = (record) => {
    const keys = Object.entries(record.key || {}).map(([name, value]) => `${name}=${displayValue(value)}`).join("，");
    const rowClass = { "新增": "added", "删除": "deleted", "修改": "modified" }[record.status] || "";
    const changes = record.changes || [];
    const changeNames = changes.map((change) => change.column).join("、");
    const rows = changes.map((change) => {
      const oldValue = record.status === "新增" ? "（该行不存在）" : displayValue(change.before);
      const newValue = record.status === "删除" ? "（该行不存在）" : displayValue(change.after);
      const oldClass = record.status === "新增" ? "missing-value" : "changed-before";
      const newClass = record.status === "删除" ? "missing-value" : "changed-after";
      return `<tr class="field-change ${rowClass}"><th scope="row">${escapeHtml(change.column)}</th>
        <td class="${oldClass}"><pre>${escapeHtml(oldValue)}</pre></td>
        <td class="${newClass}"><pre>${escapeHtml(newValue)}</pre></td></tr>`;
    }).join("");
    return `<details class="record"><summary><span class="badge ${rowClass}">${escapeHtml(record.status)}</span>
      <span class="record-key">${escapeHtml(keys || "匹配记录")}</span><span class="muted">${escapeHtml(changeNames)}</span></summary>
      <div class="record-fields"><table><thead><tr><th>字段</th><th>变化前</th><th>变化后</th></tr></thead>
      <tbody>${rows || '<tr><td colspan="3" class="empty">没有字段值变化。</td></tr>'}</tbody></table></div></details>`;
  };

  const columnDefinition = (definition) => {
    if (!definition) return "（字段不存在）";
    const parts = [
      `类型 ${definition.type || "未指定"}`,
      `非空 ${definition.not_null ? "是" : "否"}`,
      `主键 ${definition.primary_key ? "是" : "否"}`,
    ];
    if (definition.default !== null && definition.default !== undefined) {
      parts.push(`默认值 ${displayValue(definition.default)}`);
    }
    return parts.join("；");
  };

  const renderSchemaChanges = (result) => {
    const changes = result.schema_changes || [];
    const box = $("#schema-box");
    if (!result.schema_warning && changes.length === 0) {
      box.classList.add("hidden");
      return;
    }
    $("#schema-warning").textContent = result.schema_warning || "两侧字段定义存在差异。";
    $("#schema-change-list").innerHTML = changes.map((change) => `<tr>
      <th scope="row">${escapeHtml(change.kind)}</th>
      <td>${escapeHtml(change.column)}</td>
      <td><pre>${escapeHtml(columnDefinition(change.before))}</pre></td>
      <td><pre>${escapeHtml(columnDefinition(change.after))}</pre></td>
    </tr>`).join("") || '<tr><td colspan="4" class="empty">没有列出具体字段定义变化。</td></tr>';
    box.classList.remove("hidden");
  };

  const renderResults = () => {
    if (!selectedResult) return;
    const result = selectedResult;
    $("#result-title").textContent = result.after_table && result.after_table !== result.table
      ? `${result.table} → ${result.after_table}` : result.table;
    $("#result-meta").textContent = `按匹配字段（${result.key_columns.join("、")}）比较`;
    $("#counts").innerHTML = [
      ["新增", result.counts["新增"], "added"], ["删除", result.counts["删除"], "deleted"], ["修改", result.counts["修改"], "modified"],
    ].map(([label, count, kind]) => `<div class="count ${kind}"><strong>${count}</strong>${label}记录</div>`).join("");
    const list = (items) => items.length ? items.join("、") : "无";
    $("#common-columns").textContent = list(result.common_columns);
    $("#before-only-columns").textContent = list(result.before_only_columns);
    $("#after-only-columns").textContent = list(result.after_only_columns);
    renderSchemaChanges(result);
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
    const rows = [["变化前表", "变化后表", "差异类型", "匹配字段", "变化字段", "变化前", "变化后"]];
    for (const record of currentRecords()) {
      const key = JSON.stringify(Object.fromEntries(
        Object.entries(record.key || {}).map(([name, value]) => [name, displayValue(value)])
      ));
      for (const change of record.changes || []) {
        rows.push([
          selectedResult.table,
          selectedResult.after_table || selectedResult.table,
          record.status,
          key,
          change.column,
          record.status === "新增" ? "（该行不存在）" : displayValue(change.before),
          record.status === "删除" ? "（该行不存在）" : displayValue(change.after),
        ]);
      }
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
  beforeTableSelect.addEventListener("change", () => {
    comparisonVersion += 1;
    clearResults();
    if (afterTables.some((table) => table.name === beforeTableSelect.value)) afterTableSelect.value = beforeTableSelect.value;
    renderKeys();
    updateSelection();
  });
  afterTableSelect.addEventListener("change", () => { comparisonVersion += 1; clearResults(); renderKeys(); updateSelection(); });
  $("#key-fields").addEventListener("change", () => { comparisonVersion += 1; clearResults(); updateSelection(); });
  compareButton.addEventListener("click", compare);
  statusFilter.addEventListener("change", () => { page = 1; renderResults(); });
  recordFilter.addEventListener("input", () => { page = 1; renderResults(); });
  $("#previous-page").addEventListener("click", () => { page -= 1; renderResults(); });
  $("#next-page").addEventListener("click", () => { page += 1; renderResults(); });
  $("#download-csv").addEventListener("click", downloadCsv);
})();
