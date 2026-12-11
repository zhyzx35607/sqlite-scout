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
    if (typeof value === "object") {
      if (value.integer !== undefined) return value.integer;
      if (value.real !== undefined) return value.real;
      if (value.base64 !== undefined) return `BLOB（base64：${value.base64}）`;
      return JSON.stringify(value);
    }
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
      $("#compare-fields").innerHTML = "";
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
    $("#compare-fields").innerHTML = "";
    $("#table-counts").textContent = "";
    showNotice("正在读取两份数据库的表和字段…");
    try {
      const response = await fetch("/table-data-diff/api/inspect", { method: "POST", body: uploadForm() });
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
        renderFields();
        updateSelection();
        showNotice(`变化前 ${beforeTables.length} 张表，变化后 ${afterTables.length} 张表。请选择表、比较键和字段。`, "success");
      } else {
        $("#key-fields").innerHTML = "";
        $("#compare-fields").innerHTML = "";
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
      $("#compare-fields").innerHTML = "";
      $("#table-counts").textContent = "";
      compareButton.disabled = true;
      showNotice(error.message, "error");
    }
  };

  const checkFields = (fields, selected, className) => fields.map((field) => {
    const checked = selected.has(field) ? " checked" : "";
    return `<label class="check-field"><input type="checkbox" class="${className}" value="${escapeHtml(field)}"${checked}>${escapeHtml(field)}</label>`;
  }).join("");

  const renderFields = () => {
    const { before, after } = activeTables();
    const keyBox = $("#key-fields");
    const columnBox = $("#compare-fields");
    if (!before || !after) {
      keyBox.innerHTML = "";
      columnBox.innerHTML = "";
      return;
    }
    const common = before.columns.filter((column) => after.columns.includes(column));
    const samePrimaryKey = JSON.stringify(before.primary_key) === JSON.stringify(after.primary_key);
    const primaryKey = samePrimaryKey ? before.primary_key : [];
    const defaultColumns = new Set(common.filter((column) => !primaryKey.includes(column)));
    keyBox.innerHTML = common.length
      ? checkFields(common, new Set(primaryKey), "key-input")
      : '<span class="muted">两张表没有同名字段可作为比较键。</span>';
    columnBox.innerHTML = common.length
      ? checkFields(common, defaultColumns, "column-input")
      : '<span class="muted">两张表没有同名字段可参与比较。</span>';
  };

  const updateSelection = () => {
    const { before, after } = activeTables();
    if (!before || !after) {
      compareButton.disabled = true;
      return;
    }
    const keys = [...$("#key-fields").querySelectorAll("input:checked")].map((input) => input.value);
    const columns = [...$("#compare-fields").querySelectorAll("input:checked")].map((input) => input.value);
    const keyText = keys.length ? `已选择 ${keys.length} 个比较键` : "请选择比较键";
    const columnText = columns.length ? `参与比较 ${columns.length} 个字段` : "未选择参与比较的字段";
    $("#table-counts").textContent = `${keyText} · ${columnText}`;
    compareButton.disabled = !hasBothFiles() || keys.length === 0;
  };

  const compare = async () => {
    const { before, after } = activeTables();
    if (!before || !after || !hasBothFiles()) return;
    const version = ++comparisonVersion;
    clearResults();
    const form = uploadForm();
    form.append("before_table", before.name);
    form.append("after_table", after.name);
    for (const input of $("#key-fields").querySelectorAll("input:checked")) form.append("keys", input.value);
    for (const input of $("#compare-fields").querySelectorAll("input:checked")) form.append("compare_columns", input.value);
    compareButton.disabled = true;
    showNotice("正在以只读方式比较记录…");
    try {
      const response = await fetch("/table-data-diff/api/compare", { method: "POST", body: form });
      const payload = await response.json();
      if (version !== comparisonVersion) return;
      if (!response.ok) throw new Error(payload.error || "比较失败");
      selectedResult = payload;
      page = 1;
      statusFilter.value = "全部";
      recordFilter.value = "";
      renderResults();
      results.classList.remove("hidden");
      showNotice("比较完成，源数据库保持不变。", "success");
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
    const key = Object.entries(record.key || {}).map(([name, value]) => `${name}=${displayValue(value)}`).join("，");
    const rowClass = { "新增": "added", "删除": "deleted", "修改": "modified" }[record.status] || "";
    const changes = record.changes || [];
    const rows = changes.map((change) => {
      const oldValue = record.status === "新增" ? "（该行不存在）" : displayValue(change.before);
      const newValue = record.status === "删除" ? "（该行不存在）" : displayValue(change.after);
      const oldClass = record.status === "新增" ? "missing-value" : "changed-before";
      const newClass = record.status === "删除" ? "missing-value" : "changed-after";
      return `<tr><th scope="row">${escapeHtml(change.column)}</th>
        <td class="${oldClass}"><pre>${escapeHtml(oldValue)}</pre></td>
        <td class="${newClass}"><pre>${escapeHtml(newValue)}</pre></td></tr>`;
    }).join("");
    return `<details class="record"><summary><span class="badge ${rowClass}">${escapeHtml(record.status)}</span>
      <span class="record-key">${escapeHtml(key || "匹配记录")}</span></summary>
      <div class="record-fields"><table><thead><tr><th>字段</th><th>变化前</th><th>变化后</th></tr></thead>
      <tbody>${rows || '<tr><td colspan="3" class="empty">该记录没有选中字段值可展示。</td></tr>'}</tbody></table></div></details>`;
  };

  const renderResults = () => {
    if (!selectedResult) return;
    const result = selectedResult;
    $("#result-title").textContent = `${result.before_table} → ${result.after_table}`;
    $("#result-meta").textContent = `按比较键（${result.key_columns.join("、")}）匹配记录`;
    $("#counts").innerHTML = [
      ["新增", result.counts["新增"], "added"], ["删除", result.counts["删除"], "deleted"], ["修改", result.counts["修改"], "modified"],
    ].map(([label, count, kind]) => `<div class="count ${kind}"><strong>${count}</strong>${label}记录</div>`).join("");
    $("#compared-columns").textContent = result.compare_columns.length ? result.compare_columns.join("、") : "未选择字段；只统计新增与删除记录";
    const filtered = currentRecords();
    const pages = Math.max(1, Math.ceil(filtered.length / pageSize));
    page = Math.min(page, pages);
    const visible = filtered.slice((page - 1) * pageSize, page * pageSize);
    $("#record-list").innerHTML = visible.length ? visible.map(renderRecord).join("") : '<div class="empty">没有符合筛选条件的差异记录。</div>';
    $("#page-label").textContent = `${filtered.length} 条差异 · 第 ${page} / ${pages} 页`;
    $("#previous-page").disabled = page <= 1;
    $("#next-page").disabled = page >= pages;
  };

  const csvCell = (value) => `"${String(value ?? "").replaceAll('"', '""')}"`;
  const downloadCsv = () => {
    if (!selectedResult) return;
    const rows = [["变化前表", "变化后表", "差异类型", "比较键", "字段", "变化前", "变化后"]];
    for (const record of currentRecords()) {
      const key = JSON.stringify(Object.fromEntries(
        Object.entries(record.key || {}).map(([name, value]) => [name, displayValue(value)])
      ));
      const changes = record.changes || [];
      if (!changes.length) {
        rows.push([selectedResult.before_table, selectedResult.after_table, record.status, key, "", "", ""]);
      }
      for (const change of changes) {
        rows.push([
          selectedResult.before_table,
          selectedResult.after_table,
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
    link.download = `${selectedResult.before_table}-表数据差异.csv`.replace(/[\\/:*?"<>|]/g, "_");
    link.click();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  };

  beforeFile.addEventListener("change", inspectFiles);
  afterFile.addEventListener("change", inspectFiles);
  beforeTableSelect.addEventListener("change", () => {
    comparisonVersion += 1;
    clearResults();
    if (afterTables.some((table) => table.name === beforeTableSelect.value)) afterTableSelect.value = beforeTableSelect.value;
    renderFields();
    updateSelection();
  });
  afterTableSelect.addEventListener("change", () => {
    comparisonVersion += 1;
    clearResults();
    renderFields();
    updateSelection();
  });
  $("#key-fields").addEventListener("change", () => {
    comparisonVersion += 1;
    clearResults();
    updateSelection();
  });
  $("#compare-fields").addEventListener("change", () => {
    comparisonVersion += 1;
    clearResults();
    updateSelection();
  });
  compareButton.addEventListener("click", compare);
  statusFilter.addEventListener("change", () => { page = 1; renderResults(); });
  recordFilter.addEventListener("input", () => { page = 1; renderResults(); });
  $("#previous-page").addEventListener("click", () => { page -= 1; renderResults(); });
  $("#next-page").addEventListener("click", () => { page += 1; renderResults(); });
  $("#download-csv").addEventListener("click", downloadCsv);
})();
