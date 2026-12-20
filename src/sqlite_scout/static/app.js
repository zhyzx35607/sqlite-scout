(() => {
  const $ = (selector) => document.querySelector(selector);
  const tableSearch = $("#table-search");
  const title = $("#table-title");
  const schema = $("#schema");
  const dataTable = $("#data-table");
  const tableChartSlot = $("#table-chart-slot");
  const tablePanel = $("#table-panel");
  const recordPanel = $("#record-panel");
  const relatedPanel = $("#related-panel");
  const queryPanel = $("#query-panel");
  const groupSummaryPanel = $("#group-summary-panel");
  const profilePanel = $("#profile-panel");
  const duplicateValuesPanel = $("#duplicate-values-panel");
  const duplicateValuesTable = $("#duplicate-values-table");
  const duplicateValuesColumn = $("#duplicate-values-column");
  const duplicateValuesSampleLimit = $("#duplicate-values-sample-limit");
  const duplicateValuesResults = $("#duplicate-values-results");
  const duplicateValuesSummary = $("#duplicate-values-summary");
  const duplicateValuesSqlWrap = $("#duplicate-values-sql-wrap");
  const duplicateValuesSql = $("#duplicate-values-sql");
  const summaryGroup1 = $("#summary-group-1");
  const summaryGroup2 = $("#summary-group-2");
  const summaryMeasures = $("#summary-measures");
  const recordTable = $("#related-table");
  const notice = $("#notice");
  const editor = $("#sql-editor");
  const queryResult = $("#query-result");
  const queryResultStatus = $("#query-result-status");
  const queryExportPreview = $("#query-export-preview");
  const queryExportForm = $("#query-export-form");
  const queryExportColumns = $("#query-export-columns");
  const queryExportSelection = queryExportForm.elements.namedItem("selected_columns");
  const queryExportSelectAll = $("#query-export-select-all");
  const queryExportTitle = $("#query-export-title");
  const queryPlanView = $("#query-plan-view");
  const queryError = $("#query-error");
  const queryHistorySelect = $("#query-history-select");
  const queryBookmarkSelect = $("#query-bookmark-select");
  const queryHistoryById = new Map();
  const queryBookmarksById = new Map();
  const queryParameterFields = $("#query-parameter-fields");
  const queryParameterDescriptions = $("#query-parameter-descriptions");
  const recordKeysByTable = new WeakMap();
  const foreignKeysByTable = new Map();
  const viewHistory = [];
  let savedViews = [];
  let activeSavedViewId = null;
  let manualFieldNames = [];
  let manualRelatedFieldNames = [];
  let activeTable = null;
  let activePage = 1;
  let activePages = 1;
  let filterMode = false;
  let appliedRowFilter = null;
  let activeForeignKeys = [];
  let filterFields = [];
  let currentView = { kind: "table", table: null, page: 1 };
  let latestRelatedPageRequest = 0;
  let latestSql = "";
  let latestQueryParameters = {};
  let lastSuccessfulQuery = null;
  let latestQueryResultRevision = 0;
  let latestQueryExportRequest = 0;
  let pendingQueryExport = null;
  let activeSavedQueryId = null;
  let latestQueryRequest = 0;
  let latestQueryPlanRequest = 0;
  let latestChangeSqlRequest = 0;
  let latestRecordUpdateRequest = 0;
  let pendingRecordUpdateChanges = null;
  let queryPage = 1;
  let queryPageSize = 50;
  let queryHasMore = false;
  let querySourceFieldsRequest = 0;
  let latestGroupSummaryRequest = null;
  let latestGroupSummarySql = "";
  let latestGroupSummaryPayload = null;
  let summarySort = { column: -1, direction: 1 };
  let latestDuplicateValuesRequest = 0;
  let latestDuplicateColumnsRequest = 0;
  let profileFields = [];
  let latestProfileRequest = 0;

  const escapeHtml = (value) => {
    const node = document.createElement("span");
    node.textContent = value == null ? "" : String(value);
    return node.innerHTML;
  };

  const escapeAttribute = (value) => escapeHtml(value).replaceAll('"', "&quot;");

  const valueText = (value) => {
    if (value === null || value === undefined) return "NULL";
    if (typeof value === "object") return JSON.stringify(value);
    return String(value);
  };

  const showNotice = (message, kind = "") => {
    notice.textContent = message || "";
    notice.className = `notice ${kind}`;
  };

  const renderSavedViews = () => {
    const list = $("#saved-view-list");
    $("#saved-view-count").textContent = String(savedViews.length);
    const activeView = savedViews.find((view) => String(view.id) === String(activeSavedViewId));
    const activeViewLabel = $("#active-view-label");
    activeViewLabel.textContent = activeView ? `正在使用常用视图：${activeView.name}` : "";
    activeViewLabel.hidden = !activeView;
    if (!savedViews.length) {
      list.innerHTML = '<p class="saved-view-empty">保存后可从这里一键打开。</p>';
      return;
    }
    list.innerHTML = savedViews.map((view) => {
      const details = [
        view.table,
        `${(view.filters || []).length} 个条件`,
        view.sort_by ? `按 ${view.sort_by}${view.descending ? "降序" : "升序"}` : "",
      ].filter(Boolean).join(" · ");
      const id = escapeAttribute(view.id);
      return `<div class="saved-view-item${String(view.id) === String(activeSavedViewId) ? " active" : ""}" data-saved-view-id="${id}">
        <button class="saved-view-open" type="button" title="打开视图：${escapeAttribute(view.name)}"><strong>${escapeHtml(view.name)}</strong><small>${escapeHtml(details)}</small></button>
        <button class="saved-view-action" type="button" data-saved-view-rename aria-label="重命名视图 ${escapeAttribute(view.name)}">重命名</button>
        <button class="saved-view-action" type="button" data-saved-view-delete aria-label="删除视图 ${escapeAttribute(view.name)}">删除</button>
      </div>`;
    }).join("");
  };

  const clearActiveSavedView = () => {
    if (activeSavedViewId === null) return;
    activeSavedViewId = null;
    renderSavedViews();
  };

  const savedViewRequest = async (url, method = "GET", body) => {
    const options = { method, headers: {} };
    if (body !== undefined) {
      options.headers["Content-Type"] = "application/json";
      options.body = JSON.stringify(body);
    }
    const response = await fetch(url, options);
    const payload = await response.json();
    if (!response.ok) throw new Error(payload.error || "保存视图操作失败");
    return payload;
  };

  const refreshSavedViews = async (silent = false) => {
    try {
      const payload = await savedViewRequest("/api/saved-views");
      savedViews = Array.isArray(payload.views) ? payload.views : [];
      renderSavedViews();
    } catch (error) {
      if (!silent) showNotice(error.message, "error");
    }
  };

  const saveCurrentView = async () => {
    if (!activeTable) {
      showNotice("请先打开一张表，再保存当前视图。", "error");
      return;
    }
    try {
      const state = readRowFilter(1);
      const name = window.prompt("请为当前视图命名：", `${activeTable}视图`);
      if (name === null) return;
      if (!name.trim()) throw new Error("视图名称不能为空。");
      const payload = {
        name: name.trim(),
        table: state.table,
        filters: state.filters,
        search: state.search,
        columns: state.columns,
        column_order: state.column_order,
        sort_by: state.sort_by,
        descending: state.descending,
      };
      await fetchFilteredRows(1);
      const result = await savedViewRequest("/api/saved-views", "POST", payload);
      activeSavedViewId = result.view?.id || null;
      await refreshSavedViews();
      showNotice(`已保存视图“${name.trim()}”。`, "success");
    } catch (error) {
      showNotice(error.message, "error");
    }
  };

  const openSavedView = async (id) => {
    const view = savedViews.find((item) => String(item.id) === String(id));
    if (!view) return;
    if (![...document.querySelectorAll(".table-item")].some((button) => button.dataset.table === view.table)) {
      showNotice(`当前数据库中找不到视图使用的表“${view.table}”。`, "error");
      return;
    }
    try {
      viewHistory.length = 0;
      clearActiveSavedView();
      if (!await loadTable(view.table)) return;
      restoreRowFilter(view);
      await fetchFilteredRows(1);
      activeSavedViewId = view.id;
      renderSavedViews();
    } catch (error) {
      showNotice(error.message, "error");
    }
  };

  const showPanel = (kind) => {
    tablePanel.classList.toggle("hidden", kind !== "table");
    recordPanel.classList.toggle("hidden", kind !== "record");
    relatedPanel.classList.toggle("hidden", kind !== "related");
    queryPanel.classList.toggle("hidden", kind !== "table");
  };

  const cellValue = (row, column, index) => Array.isArray(row) ? row[index] : row[column];

  const renderDataTable = (table, columns, rows, recordKeys, emptyMessage, showRecordActions = true, sortable = false, foreignKeys = []) => {
    const actionHeading = showRecordActions ? '<th class="record-action-heading">记录</th>' : "";
    const sortedColumn = sortable ? $("#filter-sort-column").value : "";
    const sortDirection = $("#filter-sort-direction").value;
    table.querySelector("thead").innerHTML = `<tr>${columns.map((column) => {
      if (!sortable) return `<th>${escapeHtml(column)}</th>`;
      const isSorted = column === sortedColumn;
      const directionLabel = sortDirection === "desc" ? "降序" : "升序";
      const indicator = isSorted ? (sortDirection === "desc" ? " ↓" : " ↑") : "";
      return `<th aria-sort="${isSorted ? (sortDirection === "desc" ? "descending" : "ascending") : "none"}"><button class="table-sort" type="button" data-sort-field="${escapeAttribute(column)}"${isSorted ? ` aria-label="${escapeAttribute(column)}，${directionLabel}"` : ""}>${escapeHtml(column)}${indicator}</button></th>`;
    }).join("")}${actionHeading}</tr>`;
    const keys = Array.isArray(recordKeys) ? recordKeys : [];
    recordKeysByTable.set(table, keys);
    const foreignKeysByColumn = new Map();
    for (const foreignKey of foreignKeys) {
      for (const mapping of foreignKey.columns || []) {
        const links = foreignKeysByColumn.get(mapping.source_column) || [];
        links.push(foreignKey);
        foreignKeysByColumn.set(mapping.source_column, links);
      }
    }
    table.querySelector("tbody").innerHTML = rows.length
      ? rows.map((row, rowIndex) => {
        const action = !showRecordActions ? "" : keys[rowIndex]
          ? `<button class="record-link" type="button" data-record-index="${rowIndex}">查看</button>`
          : `<span class="record-unavailable" aria-label="该行没有主键">—</span>`;
        const cells = columns.map((column, index) => {
          const value = cellValue(row, column, index);
          const text = escapeHtml(valueText(value));
          const links = foreignKeysByColumn.get(column) || [];
          if (!showRecordActions || !keys[rowIndex] || !links.length) return `<td>${text}</td>`;
          const buttons = links.filter((foreignKey) => {
            const mappings = foreignKey.columns || [];
            return mappings.length && mappings.every((mapping) => columns.includes(mapping.source_column))
              && mappings.every((mapping) => {
                const sourceIndex = columns.indexOf(mapping.source_column);
                return cellValue(row, mapping.source_column, sourceIndex) !== null
                  && cellValue(row, mapping.source_column, sourceIndex) !== undefined;
              });
          }).map((foreignKey) => `<button class="foreign-key-link" type="button" data-fk-row-index="${rowIndex}" data-fk-relation="${escapeAttribute(foreignKey.id)}" title="打开 ${escapeAttribute(foreignKey.table)} 中的关联记录" aria-label="通过 ${escapeAttribute(column)} 查看 ${escapeAttribute(foreignKey.table)} 记录，当前值 ${escapeAttribute(valueText(value))}">${text}</button>`);
          return `<td>${buttons.length ? buttons.join(" ") : text}</td>`;
        }).join("");
        const actionCell = showRecordActions ? `<td class="record-action">${action}</td>` : "";
        return `<tr>${cells}${actionCell}</tr>`;
      }).join("")
      : `<tr><td class="empty" colspan="${Math.max(columns.length + Number(showRecordActions), 1)}">${escapeHtml(emptyMessage)}</td></tr>`;
  };

  const renderSchema = (fields) => {
    schema.innerHTML = fields && fields.length
      ? fields.map((field) => `<div class="field"><span class="field-name">${escapeHtml(field.name)}</span><span class="field-type">${escapeHtml(field.type)}</span>${field.pk ? '<span class="field-key">主键</span>' : ""}</div>`).join("")
      : `<span class="schema-empty">该表没有可展示的字段信息。</span>`;
  };

  const loadForeignKeys = async (table) => {
    if (foreignKeysByTable.has(table)) return foreignKeysByTable.get(table);
    const response = await fetch(`/api/foreign-keys/${encodeURIComponent(table)}`);
    const payload = await response.json();
    if (!response.ok) throw new Error(payload.error || "读取外键关系失败");
    const foreignKeys = payload.foreign_keys || [];
    foreignKeysByTable.set(table, foreignKeys);
    return foreignKeys;
  };

  const renderProfile = (payload) => {
    const column = (payload.columns || [])[0];
    if (!column) {
      $("#profile-results").innerHTML = '<div class="result-placeholder">没有可显示的字段分析结果。</div>';
      return;
    }
    const emptyTable = Number(payload.row_count) === 0;
    const commonValues = (column.common_values || []).map((item) =>
      `<li><span>${escapeHtml(item.value === "" ? '""（空字符串）' : valueText(item.value))}</span><small>${escapeHtml(item.storage_type || "未知类型")} · ${escapeHtml(item.count)} 次</small></li>`
    ).join("");
    const nullPercent = (Number(column.null_ratio || 0) * 100).toFixed(1);
    const observedTypes = (column.observed_types || []).join("、") || "—";
    const minValue = column.min_value == null ? "—" : valueText(column.min_value);
    const maxValue = column.max_value == null ? "—" : valueText(column.max_value);
    const values = commonValues
      ? `<ol class="profile-values">${commonValues}</ol>`
      : `<span class="profile-no-values">${emptyTable ? "空表没有可统计值。" : "该字段没有非空值。"}</span>`;
    $("#profile-row-count").textContent = `共 ${payload.row_count} 行`;
    $("#profile-results").innerHTML = `${emptyTable ? '<p class="profile-empty-table">该表为空，以下计数均为 0。</p>' : ""}
      <div class="data-wrap"><table id="profile-table" class="data-table profile-table">
        <thead><tr><th>字段</th><th>声明类型</th><th>实际类型</th><th>行数</th><th>空值数（NULL）</th><th>空值比例（NULL）</th><th>非空值数</th><th>非空唯一值数</th><th>最小值</th><th>最大值</th><th>出现次数最高的值</th></tr></thead>
        <tbody><tr data-profile-field="${escapeAttribute(column.name)}">
          <td>${escapeHtml(column.name)}</td>
          <td>${escapeHtml(column.type || "未声明")}</td>
          <td>${escapeHtml(observedTypes)}</td>
          <td>${escapeHtml(payload.row_count)}</td>
          <td>${escapeHtml(column.null_count)}</td>
          <td>${nullPercent}%</td>
          <td>${escapeHtml(column.non_null_count)}</td>
          <td>${escapeHtml(column.unique_count)}</td>
          <td>${escapeHtml(minValue)}</td>
          <td>${escapeHtml(maxValue)}</td>
          <td>${values}</td>
        </tr></tbody>
      </table></div>`;
  };

  const openProfile = () => {
    if (!activeTable) return;
    const openButton = $("#open-profile");
    if (openButton.hidden) return;
    profilePanel.classList.remove("hidden");
    if (!profileFields.length) {
      $("#profile-results").innerHTML = '<div class="result-placeholder">该表没有可分析的字段。</div>';
      $("#profile-row-count").textContent = "";
      $("#profile-column").disabled = true;
      $("#analyze-profile").disabled = true;
    }
    profilePanel.scrollIntoView({ behavior: "smooth", block: "start" });
  };

  const loadProfile = async () => {
    if (!activeTable || !profileFields.length) return;
    const table = activeTable;
    const column = $("#profile-column").value;
    const top = $("#profile-top").value;
    const profileRequest = ++latestProfileRequest;
    $("#profile-results").innerHTML = '<div class="result-placeholder">正在分析字段…</div>';
    $("#profile-row-count").textContent = "";
    showNotice("正在分析字段…");
    try {
      const params = new URLSearchParams({ table, column, top });
      const response = await fetch(`/api/profile?${params}`);
      const payload = await response.json();
      if (!response.ok) throw new Error(payload.error || "字段分析失败");
      if (activeTable !== table || profileRequest !== latestProfileRequest) return;
      renderProfile(payload);
      showNotice("字段分析已完成。", "success");
    } catch (error) {
      if (activeTable !== table || profileRequest !== latestProfileRequest) return;
      $("#profile-results").innerHTML = `<div class="result-placeholder error">${escapeHtml(error.message)}</div>`;
      showNotice(error.message, "error");
    }
  };

  const resetProfile = (message = "选择字段并运行分析。") => {
    latestProfileRequest += 1;
    $("#profile-row-count").textContent = "";
    $("#profile-results").innerHTML = `<div class="result-placeholder">${escapeHtml(message)}</div>`;
  };

  const duplicateValuesPlaceholder = (message = "选择表和字段后生成重复值结果。") => {
    duplicateValuesResults.innerHTML = `<div class="result-placeholder">${escapeHtml(message)}</div>`;
  };

  const renderDuplicateValues = (payload) => {
    const columns = Array.isArray(payload.columns) ? payload.columns : [];
    const duplicates = Array.isArray(payload.duplicates) ? payload.duplicates : [];
    if (duplicates.length) {
      duplicateValuesSummary.textContent = `发现 ${payload.duplicate_count || duplicates.length} 个重复值组，共涉及 ${payload.duplicate_row_count || 0} 行。`;
      duplicateValuesResults.innerHTML = duplicates.map((duplicate) => {
        const sampleRows = Array.isArray(duplicate.sample_rows) ? duplicate.sample_rows : [];
        const header = columns.map((column) => `<th>${escapeHtml(column)}</th>`).join("");
        const rows = sampleRows.length
          ? sampleRows.map((row) => `<tr>${columns.map((column, index) => `<td>${escapeHtml(valueText(row[index]))}</td>`).join("")}</tr>`).join("")
          : `<tr><td class="empty" colspan="${Math.max(columns.length, 1)}">没有可展示的样例记录。</td></tr>`;
        return `<section class="duplicate-value-group">
          <div class="duplicate-value-heading"><strong>重复值：${escapeHtml(valueText(duplicate.value))}</strong><span>出现 ${escapeHtml(duplicate.count)} 次</span></div>
          <div class="data-wrap"><table class="data-table duplicate-sample-table"><thead><tr>${header}</tr></thead><tbody>${rows}</tbody></table></div>
        </section>`;
      }).join("");
    } else {
      duplicateValuesSummary.textContent = payload.message || "未发现重复值。";
      duplicateValuesPlaceholder(payload.message || "未发现重复值。");
    }
    duplicateValuesSql.textContent = payload.sql || "";
    duplicateValuesSqlWrap.classList.toggle("hidden", !payload.sql);
  };

  const resetDuplicateValues = () => {
    latestDuplicateValuesRequest += 1;
    latestDuplicateColumnsRequest += 1;
    duplicateValuesPanel.classList.add("hidden");
    duplicateValuesSummary.textContent = "选择表和字段后查找重复值。";
    duplicateValuesPlaceholder();
    duplicateValuesSql.textContent = "";
    duplicateValuesSqlWrap.classList.add("hidden");
    duplicateValuesColumn.innerHTML = "";
    duplicateValuesColumn.disabled = true;
  };

  const populateDuplicateValueTables = (selectedTable = activeTable) => {
    const tables = [...document.querySelectorAll(".table-item")];
    duplicateValuesTable.innerHTML = tables.map((button) =>
      `<option value="${escapeAttribute(button.dataset.table)}">${escapeHtml(button.dataset.table)}${button.dataset.tableType === "view" ? "（视图）" : ""}</option>`
    ).join("");
    duplicateValuesTable.value = tables.some((button) => button.dataset.table === selectedTable) ? selectedTable : (tables[0]?.dataset.table || "");
    duplicateValuesTable.disabled = !tables.length;
  };

  const loadDuplicateValueColumns = async (table, preferredColumn = "") => {
    const requestId = ++latestDuplicateColumnsRequest;
    duplicateValuesColumn.disabled = true;
    duplicateValuesColumn.innerHTML = '<option value="">正在读取字段…</option>';
    duplicateValuesPlaceholder("正在读取字段…");
    try {
      const response = await fetch(`/api/table/${encodeURIComponent(table)}?page=1&page_size=1`);
      const payload = await response.json();
      if (!response.ok) throw new Error(payload.error || "读取字段失败");
      if (requestId !== latestDuplicateColumnsRequest) return;
      const columns = payload.columns || (payload.fields || []).map((field) => field.name);
      duplicateValuesColumn.innerHTML = columns.map((column) => `<option value="${escapeAttribute(column)}">${escapeHtml(column)}</option>`).join("");
      duplicateValuesColumn.disabled = !columns.length;
      if (preferredColumn && columns.includes(preferredColumn)) duplicateValuesColumn.value = preferredColumn;
      duplicateValuesSummary.textContent = columns.length ? "选择字段后查找重复值。" : "该表没有可分析的字段。";
      duplicateValuesPlaceholder(columns.length ? "选择字段后生成重复值结果。" : "该表没有可分析的字段。");
    } catch (error) {
      if (requestId !== latestDuplicateColumnsRequest) return;
      duplicateValuesColumn.innerHTML = "";
      duplicateValuesColumn.disabled = true;
      duplicateValuesSummary.textContent = "读取字段失败。";
      duplicateValuesPlaceholder("读取字段失败。");
      showNotice(error.message, "error");
    }
  };

  const openDuplicateValues = async () => {
    if (!activeTable || $("#open-duplicate-values").hidden) return;
    duplicateValuesPanel.classList.remove("hidden");
    populateDuplicateValueTables(activeTable);
    await loadDuplicateValueColumns(duplicateValuesTable.value);
    duplicateValuesPanel.scrollIntoView({ behavior: "smooth", block: "start" });
  };

  const runDuplicateValues = async () => {
    const table = duplicateValuesTable.value;
    const column = duplicateValuesColumn.value;
    const sampleLimit = Number(duplicateValuesSampleLimit.value);
    if (!table || !column) {
      showNotice("请选择表和字段。", "error");
      return;
    }
    if (!Number.isInteger(sampleLimit) || sampleLimit < 1) {
      showNotice("每组样例数必须是大于等于 1 的整数。", "error");
      duplicateValuesSampleLimit.focus();
      return;
    }
    const requestId = ++latestDuplicateValuesRequest;
    $("#run-duplicate-values").disabled = true;
    duplicateValuesSummary.textContent = "正在查找重复值…";
    duplicateValuesPlaceholder("正在查找重复值…");
    duplicateValuesSqlWrap.classList.add("hidden");
    showNotice("正在查找重复值…");
    try {
      const params = new URLSearchParams({ table, column, sample_limit: String(sampleLimit) });
      const response = await fetch(`/api/duplicate-values?${params}`);
      const payload = await response.json();
      if (!response.ok) throw new Error(payload.error || "重复值查询失败");
      if (requestId !== latestDuplicateValuesRequest) return;
      renderDuplicateValues(payload);
      showNotice(payload.message || "重复值查询已完成。", "success");
    } catch (error) {
      if (requestId !== latestDuplicateValuesRequest) return;
      duplicateValuesSummary.textContent = "重复值查询失败。";
      duplicateValuesPlaceholder("重复值查询失败。");
      showNotice(error.message, "error");
    } finally {
      if (requestId === latestDuplicateValuesRequest) $("#run-duplicate-values").disabled = false;
    }
  };

  const markSummaryDirty = () => {
    latestGroupSummaryRequest = null;
    latestGroupSummarySql = "";
    latestGroupSummaryPayload = null;
    $("#download-group-summary").disabled = true;
    $("#group-summary-results").innerHTML = '<div class="result-placeholder">设置已更改，请重新生成汇总。</div>';
    $("#group-summary-sql-wrap").classList.add("hidden");
  };

  const updateMeasureRow = (row) => {
    const operation = row.querySelector(".summary-operation").value;
    row.querySelector(".summary-measure-field").classList.toggle("hidden", operation === "count");
    const removeButtons = summaryMeasures.querySelectorAll(".remove-summary-measure");
    removeButtons.forEach((button) => { button.disabled = removeButtons.length === 1; });
  };

  const addSummaryMeasure = () => {
    const row = document.createElement("div");
    row.className = "summary-measure-row";
    const fields = [...document.querySelectorAll("#schema .field-name")].map((element) => element.textContent);
    const fieldOptions = fields.map((field) => `<option value="${escapeHtml(field)}">${escapeHtml(field)}</option>`).join("");
    row.innerHTML = `<label>统计方式<select class="summary-operation"><option value="count">记录数</option><option value="count_non_null">非空计数</option><option value="sum">合计</option><option value="avg">平均值</option></select></label><label class="summary-measure-field">统计字段<select class="summary-field"><option value="">选择字段</option>${fieldOptions}</select></label><button class="remove-summary-measure" type="button" aria-label="移除统计项">移除</button>`;
    summaryMeasures.append(row);
    updateMeasureRow(row);
    row.querySelector(".summary-operation").addEventListener("change", () => {
      updateMeasureRow(row);
      markSummaryDirty();
    });
    row.querySelector(".summary-field").addEventListener("change", markSummaryDirty);
    row.querySelector(".remove-summary-measure").addEventListener("click", () => {
      row.remove();
      updateMeasureRow(summaryMeasures.querySelector(".summary-measure-row"));
      markSummaryDirty();
    });
    markSummaryDirty();
  };

  const fillGroupFields = (fields) => {
    const options = fields.map((field) => `<option value="${escapeHtml(field.name)}">${escapeHtml(field.name)}</option>`).join("");
    summaryGroup1.innerHTML = `<option value="">选择字段</option>${options}`;
    summaryGroup2.innerHTML = `<option value="">不添加第二个字段</option>${options}`;
    summaryGroup1.value = fields.length ? fields[0].name : "";
    summaryGroup2.value = "";
    summaryMeasures.innerHTML = "";
    addSummaryMeasure();
    markSummaryDirty();
  };

  const collectSummaryRequest = () => {
    const groupBy = [summaryGroup1.value, summaryGroup2.value].filter(Boolean);
    if (!groupBy.length) throw new Error("请选择至少一个分组字段。");
    if (new Set(groupBy).size !== groupBy.length) throw new Error("两个分组字段不能重复。");
    const metrics = [...summaryMeasures.querySelectorAll(".summary-measure-row")].map((row) => {
      const operation = row.querySelector(".summary-operation").value;
      const metric = { operation };
      if (operation !== "count") {
        metric.field = row.querySelector(".summary-field").value;
        if (!metric.field) throw new Error("请为非空计数、合计或平均值选择统计字段。");
      }
      return metric;
    });
    if (!metrics.length) throw new Error("请至少添加一项统计。");
    return { table: activeTable, group_by: groupBy, metrics };
  };

  const sortedSummaryRows = (rows) => {
    if (summarySort.column < 0) return rows;
    return [...rows].sort((left, right) => {
      const first = left[summarySort.column];
      const second = right[summarySort.column];
      if (first == null) return second == null ? 0 : 1;
      if (second == null) return -1;
      if (typeof first === "number" && typeof second === "number") return (first - second) * summarySort.direction;
      return String(first).localeCompare(String(second), "zh-CN", { numeric: true, sensitivity: "base" }) * summarySort.direction;
    });
  };

  const renderGroupSummary = (payload) => {
    const columns = payload.columns || [];
    const rows = payload.rows || [];
    const headers = columns.map((column, index) => {
      const arrow = summarySort.column === index ? (summarySort.direction === 1 ? " ↑" : " ↓") : "";
      return `<th><button class="summary-sort" type="button" data-summary-sort="${index}">${escapeHtml(column)}${arrow}</button></th>`;
    }).join("");
    const body = sortedSummaryRows(rows).map((row) => `<tr>${row.map((value) => `<td>${escapeHtml(valueText(value))}</td>`).join("")}</tr>`).join("");
    $("#group-summary-results").innerHTML = `<div class="result-title">返回 ${payload.count || 0} 个分组 · 点击列名排序</div><div class="data-wrap"><table class="data-table summary-table"><thead><tr>${headers}</tr></thead><tbody>${body || `<tr><td class="empty" colspan="${Math.max(columns.length, 1)}">没有匹配的数据。</td></tr>`}</tbody></table></div>`;
    $("#group-summary-sql").value = payload.sql || "";
    $("#group-summary-sql-wrap").classList.remove("hidden");
  };

  const runGroupSummary = async () => {
    let summaryRequest;
    try {
      summaryRequest = collectSummaryRequest();
    } catch (error) {
      showNotice(error.message, "error");
      return;
    }
    showNotice("正在生成分组汇总…");
    try {
      const response = await fetch("/api/group-summary", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(summaryRequest),
      });
      const payload = await response.json();
      if (!response.ok) throw new Error(payload.error || "生成汇总失败");
      latestGroupSummaryRequest = summaryRequest;
      latestGroupSummarySql = payload.sql || "";
      latestGroupSummaryPayload = payload;
      summarySort = { column: -1, direction: 1 };
      renderGroupSummary(payload);
      $("#download-group-summary").disabled = false;
      showNotice(`汇总完成，得到 ${payload.count || 0} 个分组。`, "success");
    } catch (error) {
      showNotice(error.message, "error");
    }
  };

  const downloadGroupSummary = async () => {
    if (!latestGroupSummaryRequest) return;
    try {
      const response = await fetch("/api/group-summary/csv", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(latestGroupSummaryRequest),
      });
      if (!response.ok) {
        const error = await response.json();
        throw new Error(error.error || "CSV 导出失败");
      }
      const link = document.createElement("a");
      link.href = URL.createObjectURL(await response.blob());
      link.download = "sqlite-scout-group-summary.csv";
      document.body.append(link);
      link.click();
      link.remove();
      window.setTimeout(() => URL.revokeObjectURL(link.href), 1000);
      showNotice("完整汇总 CSV 已下载。", "success");
    } catch (error) {
      showNotice(error.message, "error");
    }
  };

  const loadTable = async (table, page = 1) => {
    const tableChanged = activeTable !== table;
    const tableButton = [...document.querySelectorAll(".table-item")].find((button) => button.dataset.table === table);
    const profileAvailable = tableButton?.dataset.tableType === "table";
    $("#open-profile").hidden = !profileAvailable;
    if (tableChanged) {
      groupSummaryPanel.classList.add("hidden");
      profilePanel.classList.add("hidden");
      profileFields = [];
      $("#profile-column").innerHTML = '<option value="">正在读取字段…</option>';
      $("#profile-column").disabled = true;
      $("#analyze-profile").disabled = true;
      resetProfile();
      $("#table-search-keyword").value = "";
    }
    activeTable = table;
    activePage = page;
    filterMode = false;
    appliedRowFilter = null;
    tableChartSlot.replaceChildren();
    currentView = { kind: "table", table, page };
    showPanel("table");
    title.textContent = table;
    const diagramLink = $("#open-relationship-diagram");
    if (diagramLink) diagramLink.href = `/schema-diagram/?table=${encodeURIComponent(table)}`;
    showNotice("正在读取表数据…");
    try {
      const [response, foreignKeys] = await Promise.all([
        fetch(`/api/table/${encodeURIComponent(table)}?page=${page}&page_size=25`),
        loadForeignKeys(table),
      ]);
      const payload = await response.json();
      if (!response.ok) throw new Error(payload.error || "读取表失败");
      if (activeTable !== table) return;
      activeForeignKeys = foreignKeys;
      if (tableChanged) {
        profileFields = (payload.fields || []).map((field) => field.name);
        $("#profile-column").innerHTML = profileFields.length
          ? profileFields.map((field) => `<option value="${escapeAttribute(field)}">${escapeHtml(field)}</option>`).join("")
          : '<option value="">该表没有字段</option>';
        $("#profile-column").disabled = profileFields.length === 0;
        $("#analyze-profile").disabled = profileFields.length === 0;
        if (!profileFields.length && !profilePanel.classList.contains("hidden")) {
          $("#profile-results").innerHTML = '<div class="result-placeholder">该表没有可分析的字段。</div>';
        }
      }
      renderSchema(payload.fields);
      configureRowFilter(payload.columns || (payload.fields || []).map((field) => field.name), tableChanged);
      $("#filter-sql").classList.add("hidden");
      if (tableChanged) fillGroupFields(payload.fields || []);
      renderDataTable(dataTable, payload.columns || [], payload.rows || [], payload.record_keys, "这一页没有数据。", true, true, activeForeignKeys);
      activePages = payload.pages || 1;
      $("#page-label").textContent = `第 ${payload.page} / ${activePages} 页`;
      $("#pager").classList.toggle("hidden", activePages <= 1);
      $("#prev-page").disabled = payload.page <= 1;
      $("#next-page").disabled = payload.page >= activePages;
      $("#table-meta").textContent = `共 ${payload.total} 行 · 每页 ${payload.page_size} 行`;
      showNotice("已加载，数据库保持只读。", "success");
      document.querySelectorAll(".table-item").forEach((button) => button.classList.toggle("active", button.dataset.table === table));
      return true;
    } catch (error) {
      showNotice(error.message, "error");
      return false;
    }
  };

  const operatorOptions = [
    ["eq", "等于"],
    ["contains", "包含"],
    ["range", "数值范围"],
    ["date_range", "日期文本范围"],
    ["is_null", "为空（NULL）"],
    ["not_null", "不为空（非 NULL）"],
  ];

  const configureRowFilter = (columns, clearKeyword) => {
    filterFields = columns;
    const options = columns.map((column) => `<option value="${escapeAttribute(column)}">${escapeHtml(column)}</option>`).join("");
    $("#filter-conditions").innerHTML = "";
    $("#filter-columns").innerHTML = columns.map((column) => `<div class="filter-column">
      <label><input type="checkbox" value="${escapeAttribute(column)}" checked><span>${escapeHtml(column)}</span></label>
      <span class="filter-column-order">
        <button type="button" data-column-move="up" aria-label="将字段“${escapeAttribute(column)}”上移" title="上移">↑</button>
        <button type="button" data-column-move="down" aria-label="将字段“${escapeAttribute(column)}”下移" title="下移">↓</button>
      </span>
    </div>`).join("");
    updateColumnOrderControls();
    $("#filter-sort-column").innerHTML = `<option value="">保持原顺序</option>${options}`;
  };

  const updateColumnOrderControls = () => {
    const rows = [...$("#filter-columns").children];
    rows.forEach((row, index) => {
      row.querySelector('[data-column-move="up"]').disabled = index === 0;
      row.querySelector('[data-column-move="down"]').disabled = index === rows.length - 1;
    });
  };

  const renderConditionValues = (row) => {
    const operation = row.querySelector(".filter-operation").value;
    const values = row.querySelector(".condition-values");
    const pair = operation === "range" || operation === "date_range";
    if (operation === "is_null" || operation === "not_null") {
      values.innerHTML = `<span class="no-value">此条件不需要填写内容</span>`;
    } else if (pair) {
      const type = operation === "range" ? "number" : "text";
      const step = operation === "range" ? ' step="any"' : "";
      const placeholders = operation === "range" ? ["最小值", "最大值"] : ["开始日期", "结束日期"];
      values.innerHTML = `<input class="condition-min" type="${type}"${step} placeholder="${placeholders[0]}"><input class="condition-max" type="${type}"${step} placeholder="${placeholders[1]}">`;
    } else {
      const placeholder = operation === "contains" ? "包含文本" : "匹配值";
      values.innerHTML = `<input class="condition-value" type="text" placeholder="${placeholder}">`;
    }
  };

  const addFilterCondition = () => {
    if (!filterFields.length) return;
    const row = document.createElement("div");
    row.className = "filter-condition";
    const fieldOptions = filterFields.map((field) => `<option value="${escapeAttribute(field)}">${escapeHtml(field)}</option>`).join("");
    const operationOptions = operatorOptions.map(([value, label]) => `<option value="${value}">${label}</option>`).join("");
    row.innerHTML = `<select class="filter-field" aria-label="筛选字段">${fieldOptions}</select><select class="filter-operation" aria-label="比较方式">${operationOptions}</select><div class="condition-values"></div><button class="remove-condition" type="button" aria-label="移除此条件">移除</button>`;
    $("#filter-conditions").append(row);
    renderConditionValues(row);
  };

  const readRowFilter = (page) => {
    const filters = [];
    for (const row of $("#filter-conditions").querySelectorAll(".filter-condition")) {
      const field = row.querySelector(".filter-field").value;
      const op = row.querySelector(".filter-operation").value;
      const filter = { field, op };
      if (op === "range" || op === "date_range") {
        const min = row.querySelector(".condition-min").value.trim();
        const max = row.querySelector(".condition-max").value.trim();
        if (!min || !max) throw new Error("范围条件需要同时填写起始值和结束值。");
        filter.min = min;
        filter.max = max;
      } else if (op !== "is_null" && op !== "not_null") {
        const value = row.querySelector(".condition-value").value;
        if (op === "contains" && !value.trim()) throw new Error("请填写筛选条件的匹配值。");
        filter.value = value;
      }
      filters.push(filter);
    }
    const columns = Array.from($("#filter-columns").querySelectorAll("input:checked"), (input) => input.value);
    if (!columns.length) throw new Error("请至少选择一个展示列。");
    const columnOrder = Array.from($("#filter-columns").querySelectorAll("input"), (input) => input.value);
    return {
      table: activeTable,
      filters,
      search: $("#table-search-keyword").value.trim(),
      columns,
      column_order: columnOrder,
      sort_by: $("#filter-sort-column").value || null,
      descending: $("#filter-sort-direction").value === "desc",
      page,
      page_size: 25,
    };
  };

  const showFilterSql = (payload) => {
    $("#filter-sql-text").textContent = payload.sql || "";
    $("#filter-sql-params").textContent = `参数：${JSON.stringify(payload.params || [])}`;
    $("#filter-sql").classList.remove("hidden");
  };

  const restoreRowFilter = (state) => {
    $("#table-search-keyword").value = state.search || "";
    $("#filter-sort-column").value = state.sort_by || "";
    $("#filter-sort-direction").value = state.descending ? "desc" : "asc";
    const columnList = $("#filter-columns");
    const columnRows = new Map([...columnList.children].map((row) => [row.querySelector("input").value, row]));
    const savedColumns = Array.isArray(state.columns)
      ? [...new Set(state.columns.filter((column) => typeof column === "string" && columnRows.has(column)))]
      : [];
    const selectedColumns = new Set(savedColumns.length ? savedColumns : filterFields);
    const savedOrder = Array.isArray(state.column_order)
      ? [...new Set(state.column_order.filter((column) => typeof column === "string" && columnRows.has(column)))]
      : savedColumns;
    const orderedColumns = [
      ...savedOrder,
      ...filterFields.filter((column) => !savedOrder.includes(column)),
    ];
    orderedColumns.forEach((column) => columnList.append(columnRows.get(column)));
    columnList.querySelectorAll("input").forEach((input) => {
      input.checked = selectedColumns.has(input.value);
    });
    updateColumnOrderControls();
    $("#filter-conditions").innerHTML = "";
    for (const filter of state.filters || []) {
      addFilterCondition();
      const row = $("#filter-conditions").lastElementChild;
      row.querySelector(".filter-field").value = filter.field;
      row.querySelector(".filter-operation").value = filter.op;
      renderConditionValues(row);
      if (filter.op === "range" || filter.op === "date_range") {
        row.querySelector(".condition-min").value = filter.min;
        row.querySelector(".condition-max").value = filter.max;
      } else if (filter.op !== "is_null" && filter.op !== "not_null") {
        row.querySelector(".condition-value").value = filter.value;
      }
    }
  };

  const fetchFilteredRows = async (page = 1) => {
    const body = readRowFilter(page);
    showNotice("正在按条件筛选…");
    const response = await fetch("/api/table-browser", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    });
    const payload = await response.json();
    if (!response.ok) throw new Error(payload.error || "筛选失败");
    filterMode = true;
    appliedRowFilter = { ...body, page: payload.page };
    activePage = payload.page;
    activePages = payload.pages;
    renderDataTable(dataTable, payload.columns || [], payload.rows || [], payload.record_keys || [], "没有符合条件的记录。", true, true, activeForeignKeys);
    tableChartSlot.replaceChildren(renderQueryChart(payload, payload.rows || [], {
      idPrefix: "table-",
      title: "筛选结果图表",
      sourceLabel: "筛选结果",
      returnTarget: "#data-table",
      returnLabel: "返回筛选结果表",
    }));
    $("#page-label").textContent = `第 ${payload.page} / ${activePages} 页`;
    $("#pager").classList.toggle("hidden", activePages <= 1);
    $("#prev-page").disabled = payload.page <= 1;
    $("#next-page").disabled = payload.page >= activePages;
    $("#table-meta").textContent = `符合条件 ${payload.total} 行 · 每页 ${payload.page_size} 行`;
    $("#filter-sql").classList.add("hidden");
    currentView = {
      kind: "table",
      table: activeTable,
      page: payload.page,
      filterState: { ...body, page: payload.page },
    };
    showNotice(`筛选完成，共 ${payload.total} 行。`, "success");
  };

  const downloadFilteredCsv = async () => {
    let body;
    try {
      body = appliedRowFilter ? { ...appliedRowFilter } : readRowFilter(activePage);
    } catch (error) {
      showNotice(error.message, "error");
      return;
    }
    showNotice("正在导出全部筛选结果…");
    try {
      const response = await fetch("/api/table-browser.csv", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(body),
      });
      if (!response.ok) {
        const error = await response.json();
        throw new Error(error.error || "CSV 导出失败");
      }
      const blob = await response.blob();
      const link = document.createElement("a");
      link.href = URL.createObjectURL(blob);
      link.download = "sqlite-scout-filter.csv";
      link.click();
      URL.revokeObjectURL(link.href);
      showNotice("当前筛选结果已导出为 CSV。", "success");
    } catch (error) {
      showNotice(error.message, "error");
    }
  };

  const snapshotCurrentView = () => ({ view: currentView, scrollY: window.scrollY });

  const clearChangeSqlPreview = () => {
    latestChangeSqlRequest += 1;
    $("#change-sql-preview").classList.add("hidden");
    $("#change-sql-diff").classList.add("hidden");
    $("#change-sql-diff-body").innerHTML = "";
    $("#change-sql-output").value = "";
    return latestChangeSqlRequest;
  };

  const clearRecordUpdatePreview = () => {
    latestRecordUpdateRequest += 1;
    pendingRecordUpdateChanges = null;
    $("#record-update-preview").classList.add("hidden");
    $("#record-update-diff-body").innerHTML = "";
    return latestRecordUpdateRequest;
  };

  const setRecordEditMode = (editing) => {
    $("#record-editor").classList.toggle("hidden", !editing);
    $("#start-record-edit").classList.toggle("hidden", editing);
    if (!editing) clearRecordUpdatePreview();
  };

  const recordUrl = (table, key) => `/api/record/${encodeURIComponent(table)}?key=${encodeURIComponent(JSON.stringify(key))}`;

  const openRecord = async (table, key) => {
    const previous = snapshotCurrentView();
    viewHistory.push(previous);
    showNotice("正在读取记录详情…");
    try {
      const response = await fetch(recordUrl(table, key));
      const payload = await response.json();
      if (!response.ok) throw new Error(payload.error || "读取记录详情失败");
      await loadManualRelationChoices(table);
      currentView = { kind: "record", table, key, payload };
      renderRecord(currentView);
      showPanel("record");
      showNotice("已加载记录详情。", "success");
      window.scrollTo(0, 0);
    } catch (error) {
      viewHistory.pop();
      showNotice(error.message, "error");
    }
  };

  const renderRecord = (view) => {
    const payload = view.payload;
    $("#confirm-record-update").disabled = false;
    $("#record-title").textContent = `${payload.table} · 记录详情`;
    const previousKind = viewHistory.at(-1)?.view.kind;
    $("#record-back").textContent = previousKind === "related" ? "返回关联记录列表" : "返回表数据";
    const fields = (payload.columns || []).map((name, index) => {
      const value = Array.isArray(payload.values) ? payload.values[index] : (payload.values || {})[name];
      return `<div class="record-field"><dt>${escapeHtml(name)}</dt><dd>${escapeHtml(valueText(value))}</dd></div>`;
    });
    $("#record-fields").innerHTML = fields.length ? fields.join("") : `<div class="empty">该记录没有可展示的字段。</div>`;
    setRecordEditMode(false);
    $("#record-editor-box").classList.toggle("hidden", !payload.can_edit);

    const values = payload.values || {};
    const editableColumns = payload.writable_columns || payload.columns || Object.keys(values);
    $("#record-edit-fields").innerHTML = editableColumns.length
      ? editableColumns.map((name) => {
        const value = values[name];
        let inputValue;
        if (value === null || value === undefined) inputValue = "NULL";
        else if (typeof value === "object" && value.base64 !== undefined) inputValue = `BLOB:${value.base64}`;
        else if (typeof value === "string") inputValue = `TEXT:${value}`;
        else if (typeof value === "boolean") inputValue = `BOOLEAN:${value}`;
        else inputValue = String(value);
        return `<label class="change-field"><span>${escapeHtml(name)}</span><textarea data-column="${escapeAttribute(name)}" rows="2" spellcheck="false">${escapeHtml(inputValue)}</textarea><small>文本使用 TEXT: 前缀；数值可直接填写；输入 NULL 表示空值，BOOLEAN:true/false 表示布尔值。</small></label>`;
      }).join("")
      : `<p class="empty">此记录没有可编辑字段。</p>`;
    clearChangeSqlPreview();
    $("#insert-sql-preview").classList.add("hidden");
    $("#insert-sql-output").value = "";

    manualFieldNames = payload.columns || Object.keys(payload.values || {});
    const relationships = payload.relationships || [];
    const isManualRelationship = (relationship) => ["manual", "user"].includes(relationship.source);
    const databaseRelationships = relationships.filter((relationship) => !isManualRelationship(relationship));
    const manualRelationships = relationships.filter(isManualRelationship);
    const renderRelationship = (relationship, index) => {
        const incoming = relationship.direction === "in" || relationship.direction === "incoming";
        const isManual = isManualRelationship(relationship);
        const source = isManual ? "本机手动配置" : "数据库外键";
        const mapping = (relationship.columns || []).map((column) => `${column.record_column} → ${column.related_column}`).join(" · ");
        const count = Number(relationship.count || 0);
        const countLabel = count === 0 ? "0 条记录" : `${count} 条记录`;
        return `<button class="relationship-link" type="button" data-relation-index="${index}">
          <span class="relationship-direction">${incoming ? "引用当前记录" : "当前记录引用"}</span>
          <strong>${escapeHtml(relationship.table)}</strong>
          <small>${escapeHtml(mapping || relationship.label || "已声明的外键关系")}</small>
          <span class="relationship-source ${isManual ? "manual" : "database"}">${source}</span>
          <span class="relationship-count">${countLabel}</span>
          <span class="relationship-action">查看 ›</span>
        </button>`;
    };
    const renderRelationshipGroup = (heading, matches, emptyMessage) => `<section class="relationship-group">
      <h4>${heading}</h4>
      <div class="relationship-list">${matches.length
        ? matches.map(({ relationship, index }) => renderRelationship(relationship, index)).join("")
        : `<p class="empty relationship-empty">${emptyMessage}</p>`}
      </div>
    </section>`;
    const databaseRelations = databaseRelationships.map((relationship) => ({
      relationship,
      index: relationships.indexOf(relationship),
    }));
    const outgoing = databaseRelations.filter(({ relationship }) => !["in", "incoming"].includes(relationship.direction));
    const incoming = databaseRelations.filter(({ relationship }) => ["in", "incoming"].includes(relationship.direction));
    const noDeclaredRelations = databaseRelationships.length === 0
      ? `<p class="empty relationship-empty relationship-no-foreign-keys">SQLite 数据库未声明与此记录相关的外键；不会根据同名字段推断关系。</p>`
      : "";
    const databaseGroups = databaseRelationships.length
      ? `${renderRelationshipGroup("当前记录引用的记录", outgoing, "此记录没有向外引用的已声明外键。")}
        ${renderRelationshipGroup("引用当前记录的记录", incoming, "没有已声明的外键指向此记录。")}`
      : "";
    const manualGroup = manualRelationships.length
      ? renderRelationshipGroup("本机手动配置", manualRelationships.map((relationship) => ({
        relationship,
        index: relationships.indexOf(relationship),
      })), "没有手动配置的关系。")
      : "";
    $("#record-relations").innerHTML = `${noDeclaredRelations}${databaseGroups}${manualGroup}`;
  };

  const requestChangeSql = async (action, changes = null) => {
    if (!currentView || currentView.kind !== "record") throw new Error("请先打开一条记录。");
    const body = { action, key: currentView.key };
    if (changes) body.changes = changes;
    const response = await fetch(`/api/change-sql/record/${encodeURIComponent(currentView.table)}`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    });
    const payload = await response.json();
    if (!response.ok) throw new Error(payload.error || "生成 SQL 失败");
    return payload;
  };

  const requestRecordUpdate = async (view, changes) => {
    if (!view || view.kind !== "record") throw new Error("请先打开一条记录。");
    const response = await fetch(`/api/record/${encodeURIComponent(view.table)}/update`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ key: view.key, changes }),
    });
    const payload = await response.json();
    if (!response.ok) throw new Error(payload.error || "更新记录失败");
    return payload;
  };

  const editorChanges = () => {
    const changes = Object.create(null);
    $("#record-edit-fields").querySelectorAll("textarea[data-column]").forEach((field) => {
      changes[field.dataset.column] = field.value;
    });
    return changes;
  };

  const renderRecordUpdatePreview = (payload, changes) => {
    const differences = payload.differences || [];
    pendingRecordUpdateChanges = changes;
    $("#record-update-diff-body").innerHTML = differences.map((difference) =>
      `<tr><th>${escapeHtml(difference.column)}</th><td>${escapeHtml(valueText(difference.before))}</td><td>${escapeHtml(valueText(difference.after))}</td></tr>`
    ).join("");
    $("#record-update-preview").classList.remove("hidden");
  };

  const renderChangeSql = (payload, showDiff) => {
    $("#change-sql-output").value = payload.sql;
    $("#change-sql-preview").classList.remove("hidden");
    const differences = payload.differences || [];
    $("#change-sql-diff-body").innerHTML = differences.map((difference) =>
      `<tr><th>${escapeHtml(difference.column)}</th><td>${escapeHtml(valueText(difference.before))}</td><td>${escapeHtml(valueText(difference.after))}</td></tr>`
    ).join("");
    $("#change-sql-diff").classList.toggle("hidden", !showDiff || !differences.length);
  };

  const copySql = async (textarea) => {
    if (!textarea.value) throw new Error("请先生成 SQL。");
    try {
      await navigator.clipboard.writeText(textarea.value);
    } catch (_error) {
      textarea.focus();
      textarea.select();
      if (!document.execCommand("copy")) throw new Error("复制失败，请手动选择并复制 SQL。");
    }
    showNotice("SQL 已复制，可粘贴到 SQLite 客户端执行。", "success");
  };

  const fieldOptions = (fields, selected = "") => fields.map((field) =>
    `<option value="${escapeHtml(field)}" ${field === selected ? "selected" : ""}>${escapeHtml(field)}</option>`
  ).join("");

  const addFieldPair = () => {
    const container = $("#manual-field-pairs");
    const left = `<select class="record-field-choice" aria-label="当前记录字段" required><option value="">当前记录字段…</option>${fieldOptions(manualFieldNames)}</select>`;
    const right = `<select class="related-field-choice" aria-label="关联表字段" required><option value="">关联表字段…</option>${fieldOptions(manualRelatedFieldNames)}</select>`;
    container.insertAdjacentHTML("beforeend", `<div class="manual-field-pair">${left}<span aria-hidden="true">→</span>${right}<button class="remove-field-pair" type="button" aria-label="移除字段对应">移除</button></div>`);
  };

  const loadManualRelationChoices = async (table) => {
    const select = $("#manual-related-table");
    const response = await fetch("/api/tables");
    const payload = await response.json();
    if (!response.ok) throw new Error(payload.error || "读取数据表失败");
    const tables = (payload.tables || []).filter((item) => item.type === "table");
    select.innerHTML = `<option value="">选择数据表…</option>${tables.map((item) => `<option value="${escapeHtml(item.name)}">${escapeHtml(item.name)}</option>`).join("")}`;
    select.value = "";
    manualRelatedFieldNames = [];
    $("#manual-field-pairs").innerHTML = "";
    $("#manual-relation-form").dataset.table = table;
  };

  const loadRelatedTableFields = async (table) => {
    manualRelatedFieldNames = [];
    $("#manual-field-pairs").innerHTML = "";
    if (!table) return;
    const response = await fetch(`/api/table/${encodeURIComponent(table)}?page=1&page_size=1`);
    const payload = await response.json();
    if (!response.ok) throw new Error(payload.error || "读取关联表字段失败");
    manualRelatedFieldNames = (payload.fields || []).map((field) => field.name);
    if (manualFieldNames.length && manualRelatedFieldNames.length) addFieldPair();
  };

  const saveManualRelation = async (event) => {
    event.preventDefault();
    const table = $("#manual-relation-form").dataset.table;
    const relatedTable = $("#manual-related-table").value;
    const columns = [...document.querySelectorAll(".manual-field-pair")].map((pair) => ({
      record_column: pair.querySelector(".record-field-choice").value,
      related_column: pair.querySelector(".related-field-choice").value,
    }));
    if (!relatedTable || !columns.length || columns.some((column) => !column.record_column || !column.related_column)) {
      showNotice("请选择关联表，并为每一行选择两个对应字段。", "error");
      return;
    }
    try {
      const response = await fetch("/api/related/config", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ table, related_table: relatedTable, columns }),
      });
      const payload = await response.json();
      if (!response.ok) throw new Error(payload.error || "保存关联失败");
      const refresh = await fetch(recordUrl(currentView.table, currentView.key));
      const record = await refresh.json();
      if (!refresh.ok) throw new Error(record.error || "读取记录详情失败");
      currentView.payload = record;
      renderRecord(currentView);
      await loadManualRelationChoices(table);
      showNotice("手动关联已保存在本机配置中。", "success");
    } catch (error) {
      showNotice(error.message, "error");
    }
  };

  const relationDescription = (relationship) => {
    const incoming = relationship.direction === "in" || relationship.direction === "incoming";
    const mapping = (relationship.columns || []).map((column) => `${column.record_column} → ${column.related_column}`).join(" · ");
    return `${incoming ? "引用当前记录" : "当前记录引用"}${mapping ? ` · ${mapping}` : ""}`;
  };

  const relatedUrl = (record, relationship, page) => {
    const params = new URLSearchParams({
      key: JSON.stringify(record.key),
      relation: relationship.id,
      page: String(page),
      page_size: "25",
    });
    return `/api/related/${encodeURIComponent(record.table)}?${params}`;
  };

  const requestRelated = async (record, relationship, page) => {
    const response = await fetch(relatedUrl(record, relationship, page));
    const payload = await response.json();
    if (!response.ok) throw new Error(payload.error || "读取关联记录失败");
    return payload;
  };

  const fetchRelated = async (record, relationship, page) => {
    const payload = await requestRelated(record, relationship, page);
    const view = { kind: "related", record, relationship, page, payload };
    currentView = view;
    renderRelated(view);
    showPanel("related");
    showNotice("已加载关联记录。", "success");
    return view;
  };

  const openForeignKeyRecord = async (button) => {
    const keys = recordKeysByTable.get(dataTable) || [];
    const key = keys[Number(button.dataset.fkRowIndex)];
    if (!key || !activeTable) return;

    const source = { table: activeTable, key };
    const relationship = { id: button.dataset.fkRelation };
    showNotice("正在读取关联记录…");
    try {
      const payload = await requestRelated(source, relationship, 1);
      const targetKey = payload.record_keys?.[0];
      if (targetKey) {
        await openRecord(payload.table, targetKey);
        return;
      }

      viewHistory.push(snapshotCurrentView());
      currentView = {
        kind: "related",
        record: source,
        relationship: payload.relation,
        page: 1,
        payload,
      };
      renderRelated(currentView);
      showPanel("related");
      showNotice(payload.total ? "关联记录没有可用于打开详情的主键。" : "没有匹配的关联记录。", payload.total ? "" : "success");
      window.scrollTo(0, 0);
    } catch (error) {
      showNotice(error.message, "error");
    }
  };

  const openRelated = async (relationship) => {
    const record = currentView;
    const previous = snapshotCurrentView();
    viewHistory.push(previous);
    showNotice("正在读取关联记录…");
    try {
      await fetchRelated(record, relationship, 1);
      window.scrollTo(0, 0);
    } catch (error) {
      viewHistory.pop();
      showNotice(error.message, "error");
    }
  };

  const renderRelated = (view) => {
    const { relationship, payload } = view;
    $("#related-title").textContent = relationship.table;
    $("#related-description").textContent = relationDescription(relationship);
    $("#related-count").textContent = `${payload.total || 0} 条记录`;
    $("#related-meta").textContent = `共 ${payload.total || 0} 条关联记录`;
    renderDataTable(recordTable, payload.columns || [], payload.rows || [], payload.record_keys, "没有匹配的关联记录。");
    const pages = payload.pages || 1;
    $("#related-page-label").textContent = `第 ${payload.page || 1} / ${pages} 页`;
    $("#related-pager").classList.toggle("hidden", pages <= 1);
    $("#related-prev-page").disabled = (payload.page || 1) <= 1;
    $("#related-next-page").disabled = (payload.page || 1) >= pages;
    $("#related-back").textContent = viewHistory.at(-1)?.view.kind === "table" ? "返回表数据" : "返回记录详情";
    const query = payload.query || {};
    const parameters = query.parameters || [];
    $("#related-query-details").textContent = query.sql
      ? `${query.sql}\n\n绑定参数：${JSON.stringify(parameters)}`
      : "此关系没有可显示的查询条件。";
  };

  const loadRelatedPage = async (page) => {
    const view = currentView;
    const requestId = ++latestRelatedPageRequest;
    showNotice("正在读取关联记录…");
    try {
      const payload = await requestRelated(view.record, view.relationship, page);
      if (requestId !== latestRelatedPageRequest || currentView !== view) return;
      const nextView = { ...view, page, payload };
      currentView = nextView;
      renderRelated(nextView);
      showPanel("related");
      showNotice("已加载关联记录。", "success");
      window.scrollTo(0, 0);
    } catch (error) {
      if (requestId === latestRelatedPageRequest && currentView === view) {
        showNotice(error.message, "error");
      }
    }
  };

  const restorePreviousView = async () => {
    const previous = viewHistory.pop();
    if (!previous) return;
    currentView = previous.view;
    if (currentView.kind === "table") {
      const tableView = currentView;
      await loadTable(tableView.table, tableView.page);
      if (tableView.filterState) {
        restoreRowFilter(tableView.filterState);
        await fetchFilteredRows(tableView.filterState.page);
      }
    } else if (currentView.kind === "record") {
      renderRecord(currentView);
      showPanel("record");
      await loadManualRelationChoices(currentView.table);
      showNotice("已返回记录详情。", "success");
    } else if (currentView.kind === "related") {
      renderRelated(currentView);
      showPanel("related");
      showNotice("已返回关联记录列表。", "success");
    }
    window.scrollTo(0, previous.scrollY);
  };

  const numericChartValue = (value) => {
    if (typeof value === "number" && Number.isFinite(value)) return value;
    if (typeof value === "bigint") {
      const number = Number(value);
      return Number.isFinite(number) ? number : null;
    }
    return null;
  };

  const svgElement = (name, attributes = {}, text = null) => {
    const element = document.createElementNS("http://www.w3.org/2000/svg", name);
    for (const [attribute, value] of Object.entries(attributes)) {
      element.setAttribute(attribute, String(value));
    }
    if (text !== null) element.textContent = text;
    return element;
  };

  const drawQueryChart = (preview, columns, rows, categoryField, numericField, chartType, aggregation) => {
    preview.replaceChildren();
    if (!columns.length || categoryField.value === "" || (chartType === "scatter" && numericField.value === "")
      || (chartType !== "scatter" && aggregation !== "count" && numericField.value === "")) {
      const message = document.createElement("p");
      message.className = "query-chart-empty";
      message.textContent = chartType === "scatter"
        ? "散点图需要两个数值字段，请运行包含数字列的查询。"
        : aggregation === "count"
          ? "请选择横轴字段。"
          : "查询结果中没有可用的数值字段。请运行包含数字列的查询。";
      preview.append(message);
      return;
    }

    const categoryIndex = Number(categoryField.value);
    const numericIndex = numericField.value === "" ? -1 : Number(numericField.value);
    const points = [];
    let overflow = false;
    if (chartType === "scatter") {
      for (const row of rows) {
        const x = numericChartValue(Array.isArray(row) ? row[categoryIndex] : row[columns[categoryIndex]]);
        const y = numericChartValue(Array.isArray(row) ? row[numericIndex] : row[columns[numericIndex]]);
        if (x !== null && y !== null) points.push({ x, value: y, label: `(${x}, ${y})` });
      }
    } else {
      const groups = new Map();
      for (const row of rows) {
        const category = Array.isArray(row) ? row[categoryIndex] : row[columns[categoryIndex]];
        if (category === null || category === undefined) continue;
        const rawValue = aggregation === "count"
          ? 1
          : Array.isArray(row) ? row[numericIndex] : row[columns[numericIndex]];
        const value = aggregation === "count" ? 1 : numericChartValue(rawValue);
        if (value === null) continue;
        const categoryKey = typeof category === "bigint" ? `integer:${category}` : JSON.stringify(category);
        const group = groups.get(categoryKey) || { label: valueText(category), total: 0, count: 0 };
        const nextCount = group.count + 1;
        group.total = aggregation === "average"
          ? group.count === 0 ? value : group.total + (value / nextCount - group.total / nextCount)
          : group.total + value;
        if (!Number.isFinite(group.total)) {
          overflow = true;
          break;
        }
        group.count = nextCount;
        groups.set(categoryKey, group);
      }
      for (const group of groups.values()) {
        points.push({
          label: group.label,
          value: group.total,
        });
      }
    }

    if (overflow || !points.length) {
      const message = document.createElement("p");
      message.className = "query-chart-empty";
      message.textContent = overflow
        ? "分类数值超出可绘制范围。请在查询中缩小数值。"
        : chartType === "scatter"
          ? "所选数值字段没有可绘制的数据。"
          : "所选字段没有可绘制的数据，请检查分类字段和数值字段。";
      preview.append(message);
      return;
    }

    const height = 330;
    const margin = { top: 18, right: 24, bottom: 78, left: 68 };
    const width = Math.max(760, Math.min(16000, points.length * 10 + margin.left + margin.right));
    const plotWidth = width - margin.left - margin.right;
    const plotHeight = height - margin.top - margin.bottom;
    const valueScale = Math.max(1, ...points.map((point) => Math.abs(point.value)));
    const minimum = Math.min(0, ...points.map((point) => point.value / valueScale));
    let maximum = Math.max(0, ...points.map((point) => point.value / valueScale));
    if (minimum === maximum) maximum = 1;
    const yPosition = (value) => margin.top + ((maximum - value / valueScale) / (maximum - minimum)) * plotHeight;
    const zeroY = yPosition(0);
    const step = plotWidth / points.length;
    const valueLabel = chartType === "scatter"
      ? columns[numericIndex]
      : aggregation === "count"
        ? "记录数"
        : `${aggregation === "average" ? "平均值" : "合计"}（${columns[numericIndex]}）`;
    const svg = svgElement("svg", {
      class: "query-chart-svg",
      viewBox: `0 0 ${width} ${height}`,
      width,
      height,
      role: "img",
      "aria-label": `${columns[categoryIndex]}与${valueLabel}${chartType === "bar" ? "柱状图" : chartType === "line" ? "折线图" : "散点图"}`,
    });

    for (let tick = 0; tick <= 4; tick += 1) {
      const value = (minimum + ((maximum - minimum) * tick) / 4) * valueScale;
      const y = yPosition(value);
      svg.append(svgElement("line", {
        x1: margin.left,
        x2: width - margin.right,
        y1: y,
        y2: y,
        class: "query-chart-gridline",
      }));
      svg.append(svgElement("text", {
        x: margin.left - 10,
        y: y + 4,
        "text-anchor": "end",
        class: "query-chart-tick",
      }, value.toPrecision(5)));
    }
    svg.append(svgElement("line", {
      x1: margin.left,
      x2: width - margin.right,
      y1: zeroY,
      y2: zeroY,
      class: "query-chart-axis",
    }));

    if (chartType === "bar") {
      points.forEach((point, index) => {
        const center = margin.left + step * (index + 0.5);
        const valueY = yPosition(point.value);
        const bar = svgElement("rect", {
          x: center - Math.max(1, step * 0.68) / 2,
          y: Math.min(valueY, zeroY),
          width: Math.max(1, step * 0.68),
          height: Math.max(1, Math.abs(zeroY - valueY)),
          rx: 2,
          class: "query-chart-bar",
        });
        bar.append(svgElement("title", {}, `${point.label}：${point.value}`));
        svg.append(bar);
      });
    } else if (chartType === "line") {
      const coordinates = points.map((point, index) => ({
        x: margin.left + step * (index + 0.5),
        y: yPosition(point.value),
      }));
      svg.append(svgElement("polyline", {
        points: coordinates.map((point) => `${point.x},${point.y}`).join(" "),
        class: "query-chart-line",
      }));
      coordinates.forEach((coordinate, index) => {
        const point = svgElement("circle", {
          cx: coordinate.x,
          cy: coordinate.y,
          r: points.length > 120 ? 2 : 3.5,
          class: "query-chart-point",
        });
        point.append(svgElement("title", {}, `${points[index].label}：${points[index].value}`));
        svg.append(point);
      });
    } else {
      const xScale = Math.max(1, ...points.map((point) => Math.abs(point.x)));
      const scaledX = points.map((point) => point.x / xScale);
      const xMinimum = Math.min(...scaledX);
      const xMaximum = Math.max(...scaledX);
      const xRange = xMaximum - xMinimum || 1;
      for (let tick = 0; tick <= 4; tick += 1) {
        const fraction = tick / 4;
        const x = margin.left + fraction * plotWidth;
        const value = (xMinimum + fraction * (xMaximum - xMinimum)) * xScale;
        svg.append(svgElement("line", {
          x1: x, x2: x, y1: margin.top, y2: height - margin.bottom, class: "query-chart-gridline",
        }));
        svg.append(svgElement("text", {
          x, y: height - margin.bottom + 22, "text-anchor": "middle", class: "query-chart-category",
        }, value.toPrecision(5)));
      }
      points.forEach((point) => {
        const x = margin.left + ((point.x / xScale - xMinimum) / xRange) * plotWidth;
        const circle = svgElement("circle", {
          cx: x,
          cy: yPosition(point.value),
          r: points.length > 120 ? 2 : 3.5,
          class: "query-chart-point",
        });
        circle.append(svgElement("title", {}, `${columns[categoryIndex]}：${point.x}，${columns[numericIndex]}：${point.value}`));
        svg.append(circle);
      });
    }

    if (chartType !== "scatter") {
      const labelStride = Math.max(1, Math.ceil(points.length / 12));
      points.forEach((point, index) => {
        if (index % labelStride !== 0 && index !== points.length - 1) return;
        const label = point.label.length > 18 ? `${point.label.slice(0, 17)}…` : point.label;
        const text = svgElement("text", {
          x: margin.left + step * (index + 0.5),
          y: height - margin.bottom + 20,
          "text-anchor": "end",
          transform: `rotate(-35 ${margin.left + step * (index + 0.5)} ${height - margin.bottom + 20})`,
          class: "query-chart-category",
        }, label);
        text.append(svgElement("title", {}, point.label));
        svg.append(text);
      });
    }
    svg.append(svgElement("text", {
      x: 16,
      y: height / 2,
      "text-anchor": "middle",
      transform: `rotate(-90 16 ${height / 2})`,
      class: "query-chart-axis-label",
    }, valueLabel));
    svg.append(svgElement("text", {
      x: margin.left + plotWidth / 2,
      y: height - 5,
      "text-anchor": "middle",
      class: "query-chart-axis-label",
    }, columns[categoryIndex]));
    preview.append(svg);
  };

  const renderQueryChart = (payload, rows = payload.rows || [], options = {}) => {
    const idPrefix = options.idPrefix || "";
    const columns = payload.columns || [];
    const numericIndexes = columns.map((_column, index) => index).filter((index) =>
      rows.some((row) => numericChartValue(Array.isArray(row) ? row[index] : row[columns[index]]) !== null)
    );
    const numericIndexSet = new Set(numericIndexes);
    const categoryIndex = columns.findIndex((_column, index) => !numericIndexSet.has(index));
    const numericIndex = numericIndexes[0];

    const section = document.createElement("section");
    section.className = "query-chart";
    const heading = document.createElement("div");
    heading.className = "query-chart-heading";
    const title = document.createElement("h3");
    title.textContent = options.title || "图表预览";
    const description = document.createElement("p");
    const page = Number(payload.page || 1);
    description.textContent = `图表使用${options.sourceLabel || "查询结果"}第 ${page} 页的 ${rows.length} 行，可通过下方分页查看其他行。`;
    heading.append(title, description);

    const controls = document.createElement("div");
    controls.className = "query-chart-controls";
    const makeFieldSelect = (labelText, id, indexes, selectedIndex) => {
      const label = document.createElement("label");
      label.className = "query-chart-control";
      label.append(document.createTextNode(labelText));
      const select = document.createElement("select");
      select.id = id;
      indexes.forEach((index) => {
        const option = document.createElement("option");
        option.value = String(index);
        option.textContent = columns[index];
        select.append(option);
      });
      if (selectedIndex !== undefined) select.value = String(selectedIndex);
      label.append(select);
      controls.append(label);
      return select;
    };
    const categoryIndexes = columns.map((_column, index) => index);
    const fallbackCategory = categoryIndex >= 0
      ? categoryIndex
      : columns.findIndex((_column, index) => index !== numericIndex);
    const categoryField = makeFieldSelect("横轴字段", `${idPrefix}chart-category`, categoryIndexes, fallbackCategory >= 0 ? fallbackCategory : 0);
    const numericField = makeFieldSelect("纵轴字段", `${idPrefix}chart-value`, numericIndexes, numericIndex);
    const typeLabel = document.createElement("label");
    typeLabel.className = "query-chart-control";
    typeLabel.append(document.createTextNode("图表类型"));
    const typeField = document.createElement("select");
    typeField.id = `${idPrefix}chart-type`;
    [["bar", "柱状图"], ["line", "折线图"], ["scatter", "散点图"]].forEach(([value, text]) => {
      const option = document.createElement("option");
      option.value = value;
      option.textContent = text;
      if (value === "scatter" && numericIndexes.length < 2) option.disabled = true;
      typeField.append(option);
    });
    typeLabel.append(typeField);
    controls.append(typeLabel);

    const aggregationLabel = document.createElement("label");
    aggregationLabel.className = "query-chart-control";
    aggregationLabel.append(document.createTextNode("聚合方式"));
    const aggregationField = document.createElement("select");
    aggregationField.id = `${idPrefix}chart-aggregation`;
    [["count", "计数"], ["sum", "求和"], ["average", "平均值"]].forEach(([value, text]) => {
      const option = document.createElement("option");
      option.value = value;
      option.textContent = text;
      aggregationField.append(option);
    });
    aggregationLabel.append(aggregationField);
    controls.append(aggregationLabel);

    const downloadButton = document.createElement("button");
    downloadButton.id = `${idPrefix}download-chart-png`;
    downloadButton.className = "query-chart-action";
    downloadButton.type = "button";
    downloadButton.textContent = "下载 PNG";
    const returnButton = document.createElement("button");
    returnButton.id = `${idPrefix}return-query-table`;
    returnButton.className = "query-chart-action";
    returnButton.type = "button";
    returnButton.textContent = options.returnLabel || "返回原结果表";

    const preview = document.createElement("div");
    preview.id = `${idPrefix}query-chart`;
    preview.className = "query-chart-preview";
    const update = () => {
      const isScatter = typeField.value === "scatter";
      const allowedCategoryIndexes = isScatter ? numericIndexes : categoryIndexes;
      const currentCategory = Number(categoryField.value);
      if (!allowedCategoryIndexes.includes(currentCategory)) categoryField.value = String(allowedCategoryIndexes[0] ?? "");
      numericField.disabled = !numericIndexes.length || (!isScatter && aggregationField.value === "count");
      aggregationField.disabled = isScatter;
      if (isScatter && numericField.value === categoryField.value) {
        numericField.value = String(numericIndexes.find((index) => index !== Number(categoryField.value)) ?? numericIndexes[0] ?? "");
      }
      drawQueryChart(preview, columns, rows, categoryField, numericField, typeField.value, aggregationField.value);
    };
    categoryField.addEventListener("change", update);
    numericField.addEventListener("change", update);
    typeField.addEventListener("change", update);
    aggregationField.addEventListener("change", update);
    downloadButton.addEventListener("click", async () => {
      const svg = preview.querySelector("svg");
      if (!svg) {
        showNotice("当前没有可下载的图表。", "error");
        return;
      }
      try {
        const copy = svg.cloneNode(true);
        copy.setAttribute("xmlns", "http://www.w3.org/2000/svg");
        const styles = svgElement("style", {}, ".query-chart-svg text{font-family:Arial,sans-serif}.query-chart-gridline{stroke:#dfe7ee;stroke-width:1}.query-chart-axis{stroke:#91a4b3;stroke-width:1}.query-chart-tick,.query-chart-category{fill:#526a7d;font-size:11px}.query-chart-axis-label{fill:#43586a;font-size:11px;font-weight:600}.query-chart-bar,.query-chart-point{fill:#1767a8}.query-chart-line{fill:none;stroke:#1767a8;stroke-width:2;stroke-linejoin:round}");
        copy.insertBefore(styles, copy.firstChild);
        const dimensions = copy.viewBox.baseVal;
        const canvas = document.createElement("canvas");
        canvas.width = Math.max(1, Math.ceil(dimensions.width || Number(copy.getAttribute("width"))));
        canvas.height = Math.max(1, Math.ceil(dimensions.height || Number(copy.getAttribute("height"))));
        const context = canvas.getContext("2d");
        if (!context) throw new Error("无法创建图片画布。");
        context.fillStyle = "#ffffff";
        context.fillRect(0, 0, canvas.width, canvas.height);
        const svgUrl = URL.createObjectURL(new Blob([new XMLSerializer().serializeToString(copy)], { type: "image/svg+xml;charset=utf-8" }));
        try {
          const image = new Image();
          await new Promise((resolve, reject) => {
            image.onload = resolve;
            image.onerror = () => reject(new Error("图表转图片失败。"));
            image.src = svgUrl;
          });
          context.drawImage(image, 0, 0, canvas.width, canvas.height);
        } finally {
          URL.revokeObjectURL(svgUrl);
        }
        const png = await new Promise((resolve, reject) => canvas.toBlob((blob) => {
          if (blob) resolve(blob);
          else reject(new Error("PNG 图片生成失败。"));
        }, "image/png"));
        const link = document.createElement("a");
        const pngUrl = URL.createObjectURL(png);
        link.href = pngUrl;
        link.download = "sqlite-scout-chart.png";
        document.body.append(link);
        link.click();
        link.remove();
        window.setTimeout(() => URL.revokeObjectURL(pngUrl), 1000);
      } catch (error) {
        showNotice(error.message || "PNG 导出失败。", "error");
      }
    });
    returnButton.addEventListener("click", () => document.querySelector(options.returnTarget || "#query-result-table")?.scrollIntoView({ behavior: "smooth", block: "start" }));

    const actions = document.createElement("div");
    actions.className = "query-chart-actions";
    actions.append(downloadButton, returnButton);
    section.append(heading, controls, actions, preview);
    update();
    return section;
  };

  const renderQuery = (payload) => {
    const columns = payload.columns || [];
    const rows = (payload.rows || []).map((row) => [...row]);
    for (const [rowIndex, columnIndex, value] of payload.integer_cells || []) {
      rows[rowIndex][columnIndex] = BigInt(value);
    }
    if (payload.query_plan) renderQueryPlan(payload.query_plan, payload.sql || latestSql);
    else if (Number(payload.page || 1) === 1) clearQueryPlan();
    queryResult.innerHTML = `
      <div class="data-wrap"><table id="query-result-table" class="data-table query-table">
        <thead><tr>${columns.map((column) => `<th>${escapeHtml(column)}</th>`).join("")}</tr></thead>
        <tbody>${rows.length
          ? rows.map((row) => `<tr>${row.map((value) => `<td>${escapeHtml(valueText(value))}</td>`).join("")}</tr>`).join("")
          : `<tr><td class="empty" colspan="${Math.max(columns.length, 1)}">查询没有返回数据。</td></tr>`}</tbody>
      </table></div>`;
    const tableWrap = queryResult.querySelector(".data-wrap");
    queryResult.insertBefore(renderQueryChart(payload, rows), tableWrap);
    const page = Number(payload.page || 1);
    const pageSize = Number(payload.page_size || queryPageSize);
    const elapsed = Number(payload.elapsed_ms || 0).toFixed(3);
    const meta = $("#query-result-meta");
    meta.textContent = `第 ${page} 页 · 本页 ${rows.length} 行 · 每页 ${pageSize} 行 · 执行 ${elapsed} 毫秒`;
    meta.classList.remove("hidden");
    queryPage = page;
    queryPageSize = pageSize;
    queryHasMore = Boolean(payload.has_more);
    $("#query-pager").classList.toggle("hidden", page === 1 && !queryHasMore);
    $("#query-page-label").textContent = `第 ${page} 页${queryHasMore ? "，还有更多结果" : "，已到末页"}`;
    $("#query-prev-page").disabled = page <= 1;
    $("#query-next-page").disabled = !queryHasMore;
  };

  const renderQueryPlan = (queryPlan, sql = "") => {
    const summary = queryPlan.summary || {};
    const steps = queryPlan.steps || [];
    const indicators = [];
    if (summary.full_scan) indicators.push(
      `<div class="plan-indicator plan-scan"><strong>全表扫描</strong><span>${(summary.scanned_tables || []).map(escapeHtml).join("、")}</span></div>`,
    );
    if (summary.uses_index) indicators.push(
      `<div class="plan-indicator plan-index"><strong>使用索引</strong><span>${(summary.indexes || []).map(escapeHtml).join("、")}</span></div>`,
    );
    const temporarySteps = steps.filter((step) => /^USE TEMP B-TREE\b/i.test(step.detail || ""));
    if (temporarySteps.length) indicators.push(
      `<div class="plan-indicator plan-temp"><strong>临时排序或分组</strong><span>${temporarySteps.length} 个步骤</span></div>`,
    );

    const nodesById = new Map(steps.map((step) => [Number(step.id), { ...step, children: [] }]));
    const roots = [];
    for (const step of steps) {
      const node = nodesById.get(Number(step.id));
      const parentId = Number(step.parent);
      const parent = parentId === Number(step.id) ? null : nodesById.get(parentId);
      if (parent) parent.children.push(node);
      else roots.push(node);
    }
    const renderNodes = (nodes) => nodes.map((step) => {
      const temporary = /^USE TEMP B-TREE\b/i.test(step.detail || "");
      const kind = temporary ? "plan-step-temp" : step.full_scan ? "plan-step-scan" : step.uses_index ? "plan-step-index" : "";
      const children = step.children.length
        ? `<ol class="query-plan-children">${renderNodes(step.children)}</ol>`
        : "";
      return `<li class="plan-step ${kind}"><div>${escapeHtml(step.summary || step.detail)}</div><details class="plan-raw"><summary>查看原始计划文本</summary><code>${escapeHtml(step.detail)}</code></details>${children}</li>`;
    }).join("");
    const explanationLines = [
      "SQLite 查询计划说明",
      `SQL：${sql}`,
      `总体：${summary.headline || "执行计划"}`,
    ];
    if (summary.scanned_tables?.length) explanationLines.push(`全表扫描：${summary.scanned_tables.join("、")}`);
    if (summary.indexes?.length) explanationLines.push(`使用索引：${summary.indexes.join("、")}`);
    explanationLines.push("计划步骤：");
    const describeNodes = (nodes, depth = 0) => {
      for (const step of nodes) {
        explanationLines.push(`${"  ".repeat(depth)}- ${step.summary || step.detail}（${step.detail}）`);
        describeNodes(step.children, depth + 1);
      }
    };
    describeNodes(roots);

    queryPlanView.innerHTML = `<section class="query-plan" aria-label="SQLite 查询计划">
      <div class="query-plan-heading"><h3>SQLite 查询计划</h3><span>${escapeHtml(summary.headline || "执行计划")}</span></div>
      ${indicators.length ? `<div class="plan-indicators">${indicators.join("")}</div>` : ""}
      <div class="query-plan-actions"><button class="query-plan-copy" type="button">复制计划说明</button></div>
      <ol class="query-plan-steps">${renderNodes(roots) || '<li class="plan-step">SQLite 未返回计划步骤。</li>'}</ol>
    </section>`;
    queryPlanView.querySelector(".query-plan-copy").addEventListener("click", async () => {
      const text = explanationLines.join("\n");
      try {
        if (navigator.clipboard?.writeText) {
          try {
            await navigator.clipboard.writeText(text);
          } catch {
            copyPlanTextFallback(text);
          }
        } else {
          copyPlanTextFallback(text);
        }
        showNotice("查询计划说明已复制。", "success");
      } catch (error) {
        showNotice(error.message || "复制计划说明失败。", "error");
      }
    });
    queryPlanView.classList.remove("hidden");
  };

  const copyPlanTextFallback = (text) => {
    const textarea = document.createElement("textarea");
    textarea.value = text;
    textarea.setAttribute("readonly", "");
    textarea.style.position = "fixed";
    textarea.style.opacity = "0";
    document.body.append(textarea);
    try {
      textarea.select();
      if (!document.execCommand("copy")) throw new Error("浏览器未能复制计划说明。");
    } finally {
      textarea.remove();
    }
  };

  const clearQueryPlan = () => {
    queryPlanView.replaceChildren();
    queryPlanView.classList.add("hidden");
  };

  const invalidateQueryPlan = () => {
    latestQueryPlanRequest += 1;
    clearQueryPlan();
    $("#show-query-plan").disabled = false;
  };

  const showQueryPlan = async () => {
    const request = ++latestQueryPlanRequest;
    const sql = editor.value.trim();
    const parameters = collectQueryParameters();
    const button = $("#show-query-plan");
    if (!sql) {
      showNotice("请输入 SQL 查询。", "error");
      return;
    }
    clearQueryError();
    queryPlanView.innerHTML = '<div class="plan-loading">正在读取 SQLite 查询计划…</div>';
    queryPlanView.classList.remove("hidden");
    button.disabled = true;
    showNotice("正在分析查询计划…");
    try {
      const response = await fetch("/api/query-plan", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ sql, parameters }),
      });
      const payload = await response.json();
      if (request !== latestQueryPlanRequest) return;
      if (!response.ok) {
        clearQueryPlan();
        showQueryError(payload, { kind: "plan", sql, parameters: { ...parameters } });
        throw new Error(payload.error || "读取查询计划失败");
      }
      renderQueryPlan(payload, sql);
      showNotice("查询计划已读取。", "success");
    } catch (error) {
      if (request === latestQueryPlanRequest) {
        clearQueryPlan();
        showNotice(error.message, "error");
      }
    } finally {
      if (request === latestQueryPlanRequest) button.disabled = false;
    }
  };

  const clearQueryError = () => {
    queryError.classList.add("hidden");
    queryError.replaceChildren();
  };

  const normalizeSqlLineEndings = (sql) => {
    const characters = [];
    const normalizedToOriginalOffsets = [0];
    for (let index = 0; index < sql.length; index += 1) {
      if (sql[index] === "\r") {
        if (sql[index + 1] === "\n") index += 1;
        characters.push("\n");
      } else {
        characters.push(sql[index]);
      }
      normalizedToOriginalOffsets.push(index + 1);
    }
    return { sql: characters.join(""), normalizedToOriginalOffsets };
  };

  const appendQueryAttemptDetails = (parent, summaryText, attempt) => {
    if (!attempt) return;
    const details = document.createElement("details");
    details.className = "query-attempt-details";
    const summary = document.createElement("summary");
    summary.textContent = summaryText;
    const sql = document.createElement("pre");
    sql.textContent = attempt.sql;
    details.append(summary, sql);
    if (Object.keys(attempt.parameters || {}).length) {
      const parameters = document.createElement("pre");
      parameters.textContent = JSON.stringify(attempt.parameters, null, 2);
      details.append(parameters);
    }
    parent.append(details);
  };

  const updateQueryResultStatus = (state) => {
    queryResultStatus.replaceChildren();
    const heading = document.createElement("strong");
    if (state === "running") {
      heading.textContent = lastSuccessfulQuery
        ? "正在执行新查询；下方暂时仍是上一次成功结果。"
        : "正在执行查询；目前还没有成功结果。";
    } else {
      heading.textContent = lastSuccessfulQuery
        ? "最近一次查询执行失败；下方保留的是上一次成功结果，并非本次结果。"
        : "最近一次查询执行失败；目前没有可显示的成功结果。";
    }
    queryResultStatus.append(heading);
    if (lastSuccessfulQuery) {
      appendQueryAttemptDetails(queryResultStatus, "查看上一次成功查询的 SQL 与参数", lastSuccessfulQuery);
    }
    queryResultStatus.classList.remove("hidden");
  };

  const showQueryError = (payload, attempt = null) => {
    const message = typeof payload === "string" ? payload : payload?.error || "查询失败";
    if (attempt?.kind === "validation") {
      queryError.textContent = message;
      queryError.classList.remove("hidden");
      return;
    }
    const position = typeof payload === "object" && payload
      ? payload.location && typeof payload.location === "object" ? payload.location : payload
      : null;
    const line = Number.isInteger(position?.line) && position.line > 0 ? position.line : 0;
    const column = Number.isInteger(position?.column) && position.column > 0 ? position.column : 0;
    queryError.replaceChildren();
    const content = document.createElement("div");
    content.className = "query-error-content";
    const heading = document.createElement("strong");
    heading.textContent = attempt?.kind === "plan" ? "查询计划读取失败" : "最近一次查询执行失败";
    const detail = document.createElement("span");
    detail.textContent = line && column
      ? `${message}（后端报告第 ${line} 行，第 ${column} 列）`
      : message;
    content.append(heading, detail);
    queryError.append(content);
    if (line > 0 && column > 0) {
      const attemptSql = typeof attempt?.sql === "string" ? attempt.sql : "";
      const normalizedAttempt = normalizeSqlLineEndings(attemptSql).sql;
      const sqlLines = attemptSql ? normalizedAttempt.split("\n") : [];
      const targetLine = sqlLines[line - 1];
      const targetCodePoints = targetLine === undefined ? [] : Array.from(targetLine);
      const canLocate = targetLine !== undefined && column - 1 <= targetCodePoints.length;
      const jump = document.createElement("button");
      jump.type = "button";
      jump.textContent = canLocate ? "定位到后端报告的位置" : "位置超出失败 SQL 范围";
      jump.disabled = !canLocate;
      jump.addEventListener("click", () => {
        const editorOffsetMap = normalizeSqlLineEndings(editor.value);
        if (!canLocate || !attemptSql || editorOffsetMap.sql.trim() !== normalizedAttempt) {
          jump.disabled = true;
          jump.textContent = "编辑器已变化，位置仅对应失败时的 SQL";
          return;
        }
        const startOffset = editorOffsetMap.sql.indexOf(normalizedAttempt);
        if (startOffset < 0) return;
        const lineOffset = targetCodePoints.slice(0, column - 1).join("").length;
        const normalizedOffset = startOffset
          + sqlLines.slice(0, line - 1).reduce((total, value) => total + value.length + 1, 0)
          + lineOffset;
        const offset = editorOffsetMap.normalizedToOriginalOffsets[normalizedOffset];
        if (!Number.isInteger(offset)) return;
        editor.focus();
        editor.setSelectionRange(offset, offset);
      });
      queryError.append(jump);
    }
    appendQueryAttemptDetails(content, "查看失败时提交的 SQL 与参数", attempt);
    queryError.classList.remove("hidden");
  };

  const runQuery = async (requestedPage = 1, requestedSql = null, requestedParameters = null) => {
    const request = ++latestQueryRequest;
    const sql = (requestedSql == null ? editor.value : requestedSql).trim();
    const parameters = requestedParameters == null ? collectQueryParameters() : requestedParameters;
    if (!sql) {
      const message = "请输入 SQL 查询。";
      const attempt = { sql, parameters: { ...parameters }, kind: "validation" };
      showQueryError({ error: message }, attempt);
      showNotice(message, "error");
      return;
    }
    clearQueryError();
    if (requestedParameters == null) {
      const missingParameters = [...queryParameterFields.querySelectorAll("[data-query-parameter]")]
        .filter((input) => input.value === "")
        .map((input) => input.dataset.queryParameter);
      if (missingParameters.length) {
        const message = `请填写查询参数：${missingParameters.join(", ")}`;
        const attempt = { sql, parameters: { ...parameters }, kind: "validation" };
        showQueryError({ error: message }, attempt);
        queryParameterFields.querySelector("[data-query-parameter]")?.focus();
        showNotice(message, "error");
        return;
      }
    }
    const attempt = { sql, parameters: { ...parameters }, kind: "query" };
    updateQueryResultStatus("running");
    showNotice("正在执行只读查询…");
    try {
      const response = await fetch("/api/query", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ sql, parameters, page: requestedPage, page_size: queryPageSize }),
      });
      const payload = await response.json();
      if (request !== latestQueryRequest) return;
      if (!response.ok) {
        const message = payload.error || "查询失败";
        showQueryError(payload, attempt);
        updateQueryResultStatus("failed");
        showNotice(message, "error");
        return;
      }
      latestSql = payload.sql || sql;
      latestQueryParameters = { ...parameters };
      lastSuccessfulQuery = { sql: latestSql, parameters: { ...parameters } };
      latestQueryResultRevision += 1;
      ["#download-csv", "#download-json", "#download-markdown", "#download-html"].forEach((selector) => {
        $(selector).disabled = false;
      });
      closeQueryExportPreview();
      renderQuery(payload);
      queryResultStatus.replaceChildren();
      queryResultStatus.classList.add("hidden");
      showNotice("查询完成。", "success");
      void loadQueryHistory();
    } catch (error) {
      if (request === latestQueryRequest) {
        showQueryError({ error: error.message || "查询失败" }, attempt);
        updateQueryResultStatus("failed");
        showNotice(error.message || "查询失败", "error");
      }
    }
  };

  const queryExportFormatName = (format) => ({ csv: "CSV", json: "JSON", markdown: "Markdown", html: "离线 HTML 数据页" })[format] || format;

  const updateQueryExportSelection = () => {
    const columns = [...queryExportColumns.querySelectorAll("input")];
    const selected = columns.filter((input) => input.checked).map((input) => Number(input.value));
    queryExportSelection.value = JSON.stringify(selected);
    queryExportSelectAll.checked = selected.length === columns.length;
    queryExportSelectAll.indeterminate = selected.length > 0 && !queryExportSelectAll.checked;
    $("#query-export-confirm").disabled = !selected.length || Boolean(pendingQueryExport?.downloading);
    if (pendingQueryExport?.downloading) return;
    $("#query-export-status").textContent = selected.length
      ? `已选 ${selected.length} / ${columns.length} 列。文件包含明文数据，分享前请取消勾选敏感列。`
      : "请至少选择一列。";
  };

  const closeQueryExportPreview = () => {
    latestQueryExportRequest += 1;
    pendingQueryExport = null;
    queryExportPreview.classList.add("hidden");
    $("#query-export-confirm").disabled = false;
    $("#query-export-status").textContent = "";
  };

  const downloadQuery = async (format) => {
    if (!latestSql) {
      showNotice("请先运行一条查询，再选择导出格式。", "error");
      return;
    }
    const request = ++latestQueryExportRequest;
    const revision = latestQueryResultRevision;
    const sql = latestSql;
    const parameters = { ...latestQueryParameters };
    const formatName = queryExportFormatName(format);
    queryExportPreview.classList.remove("hidden");
    pendingQueryExport = null;
    $("#query-export-summary").textContent = `正在统计完整查询结果，将导出为 ${formatName}。`;
    $("#query-export-row-count").textContent = "正在统计…";
    $("#query-export-generated-at").textContent = "";
    $("#query-export-filename").textContent = "";
    $("#query-export-location").textContent = "";
    queryExportColumns.replaceChildren();
    $("#query-export-options").classList.add("hidden");
    $("#query-export-all").classList.add("hidden");
    queryExportTitle.disabled = true;
    queryExportSelection.disabled = true;
    $("#query-export-sql").textContent = sql;
    const parameterDetails = $("#query-export-parameters");
    if (Object.keys(parameters).length) {
      parameterDetails.textContent = `查询参数：${JSON.stringify(parameters, null, 2)}`;
      parameterDetails.classList.remove("hidden");
    } else {
      parameterDetails.textContent = "查询参数：无";
      parameterDetails.classList.remove("hidden");
    }
    $("#query-export-confirm").disabled = true;
    $("#query-export-status").textContent = "请等待行数统计完成。";
    try {
      const response = await fetch("/api/query/export-preview", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ sql, parameters, format }),
      });
      const preview = await response.json();
      if (request !== latestQueryExportRequest) return;
      if (!response.ok) {
        throw new Error(preview.error || `${formatName} 导出预览失败`);
      }
      if (revision !== latestQueryResultRevision) {
        closeQueryExportPreview();
        return;
      }
      pendingQueryExport = { ...preview, sql, parameters, format, revision };
      $("#query-export-summary").textContent = `下载时将重新执行最近一次成功运行的查询，导出全部结果为${formatName}，不受当前分页或未运行的修改影响。`;
      $("#query-export-row-count").textContent = `${preview.row_count} 行`;
      $("#query-export-generated-at").textContent = preview.generated_at
        ? new Date(preview.generated_at).toLocaleString()
        : "";
      $("#query-export-filename").textContent = preview.filename || `query.${format === "markdown" ? "md" : format}`;
      $("#query-export-location").textContent = preview.location || `浏览器下载目录/${preview.filename || `query.${format}`}`;
      if (format === "html") {
        $("#query-export-options").classList.remove("hidden");
        $("#query-export-all").classList.remove("hidden");
        queryExportTitle.disabled = false;
        queryExportTitle.value = "查询结果";
        queryExportSelection.disabled = false;
        preview.columns.forEach((name, index) => {
          const label = document.createElement("label");
          const input = document.createElement("input");
          input.type = "checkbox";
          input.value = index;
          input.checked = true;
          label.append(input, name);
          queryExportColumns.append(label);
        });
        updateQueryExportSelection();
      } else {
        queryExportColumns.textContent = preview.columns.join(" · ");
        $("#query-export-confirm").disabled = false;
        $("#query-export-status").textContent = "确认后将通过浏览器下载保存完整结果。";
      }
      queryExportPreview.scrollIntoView({ block: "nearest" });
      clearQueryError();
    } catch (error) {
      if (request === latestQueryExportRequest) {
        $("#query-export-status").textContent = error.message;
        $("#query-export-confirm").disabled = true;
        showNotice(error.message, "error");
      }
    }
  };

  const watchQueryExport = (pending, downloadToken) => {
    const cookieName = `sqlite_scout_query_export_${downloadToken}`;
    const started = Date.now();
    const timer = window.setInterval(() => {
      const receipt = document.cookie.split("; ").find((cookie) => cookie.startsWith(`${cookieName}=`));
      if (receipt) {
        window.clearInterval(timer);
        document.cookie = `${cookieName}=; Max-Age=0; Path=/; SameSite=Strict`;
        const receiptValue = receipt.slice(cookieName.length + 1);
        if (pending !== pendingQueryExport) return;
        pending.downloading = false;
        if (receiptValue === "error" || !/^\d+$/.test(receiptValue)) {
          const message = "导出失败，查询结果可能已失效，请重试。";
          $("#query-export-status").textContent = message;
          $("#query-export-confirm").disabled = pending.format === "html"
            && !queryExportColumns.querySelector("input:checked");
          showNotice(message, "error");
          return;
        }
        const rowCount = receiptValue;
        $("#query-export-row-count").textContent = `${rowCount} 行`;
        $("#query-export-status").textContent = `已导出 ${rowCount} 行：${pending.filename}。文件已交给浏览器下载。`;
        showNotice(`${queryExportFormatName(pending.format)} 已导出 ${rowCount} 行。`, "success");
      } else if (pending !== pendingQueryExport || Date.now() - started > 600000) {
        window.clearInterval(timer);
        if (pending === pendingQueryExport) {
          pending.downloading = false;
          $("#query-export-status").textContent = "尚未收到导出结果，请检查浏览器下载列表后重试。";
          $("#query-export-confirm").disabled = pending.format === "html"
            && !queryExportColumns.querySelector("input:checked");
        }
      }
    }, 250);
  };

  const confirmQueryExport = (event) => {
    const pending = pendingQueryExport;
    if (!pending || pending.revision !== latestQueryResultRevision) {
      event.preventDefault();
      closeQueryExportPreview();
      return;
    }
    if (pending.downloading) {
      event.preventDefault();
      return;
    }
    const suffix = pending.format === "markdown" ? "md" : pending.format;
    const action = pending.download_url || `/query.${suffix}`;
    queryExportForm.action = action;
    queryExportForm.elements.namedItem("sql").value = pending.sql;
    queryExportForm.elements.namedItem("parameters").value = JSON.stringify(pending.parameters);
    queryExportForm.elements.namedItem("filename").value = pending.filename || `query.${suffix}`;
    const downloadToken = Array.from(crypto.getRandomValues(new Uint8Array(16)), (value) => value.toString(16).padStart(2, "0")).join("");
    queryExportForm.elements.namedItem("download_token").value = downloadToken;
    pending.downloading = true;
    $("#query-export-confirm").disabled = true;
    $("#query-export-status").textContent = "正在生成完整结果，完成后显示实际导出行数。";
    showNotice(`正在导出 ${queryExportFormatName(pending.format)}…`);
    watchQueryExport(pending, downloadToken);
  };

  const loadQueryHistory = async () => {
    try {
      const response = await fetch("/api/query/history");
      const payload = await response.json();
      if (!response.ok) throw new Error(payload.error || "读取查询历史失败");
      queryHistoryById.clear();
      const queries = payload.queries || [];
      queryHistorySelect.replaceChildren();
      const placeholder = document.createElement("option");
      placeholder.value = "";
      placeholder.textContent = queries.length ? "选择历史查询" : "暂无历史查询";
      queryHistorySelect.append(placeholder);
      for (const query of queries) {
        queryHistoryById.set(String(query.id), query);
        const option = document.createElement("option");
        option.value = String(query.id);
        const created = query.created_at ? new Date(query.created_at).toLocaleString() : "";
        option.textContent = `${created} · ${query.sql.replace(/\s+/g, " ").slice(0, 100)}`;
        queryHistorySelect.append(option);
      }
      $("#reopen-query").disabled = !queries.length || !queryHistorySelect.value;
    } catch (error) {
      queryHistorySelect.replaceChildren(new Option("读取查询历史失败", ""));
      $("#reopen-query").disabled = true;
    }
  };

  const queryBookmarkRequest = async (method = "GET", bookmarkId = "", body) => {
    const options = { method, headers: {} };
    if (body !== undefined) {
      options.headers["Content-Type"] = "application/json";
      options.body = JSON.stringify(body);
    }
    const suffix = bookmarkId ? `/${encodeURIComponent(bookmarkId)}` : "";
    const response = await fetch(`/query-notebook/api/query-notebook${suffix}`, options);
    const payload = await response.json();
    if (!response.ok) throw new Error(payload.error || "查询保存操作失败");
    return payload;
  };

  const updateQueryBookmarkControls = () => {
    const selected = Boolean(queryBookmarkSelect.value);
    $("#run-query-bookmark").disabled = !selected;
    $("#delete-query-bookmark").disabled = !selected;
    const updating = activeSavedQueryId && queryBookmarkSelect.value === activeSavedQueryId;
    $("#save-query-bookmark").textContent = updating ? "保存更改" : "保存查询";
  };

  const queryParametersInSql = (sql) => {
    const names = [];
    const found = new Set();
    const placeholders = new Map();
    let positional = false;
    let index = 0;
    while (index < sql.length) {
      const char = sql[index];
      const following = sql[index + 1] || "";
      if (char === "-" && following === "-") {
        const newline = sql.indexOf("\n", index + 2);
        index = newline < 0 ? sql.length : newline + 1;
        continue;
      }
      if (char === "/" && following === "*") {
        const closing = sql.indexOf("*/", index + 2);
        index = closing < 0 ? sql.length : closing + 2;
        continue;
      }
      if (["'", '"', "`", "["].includes(char)) {
        const closing = char === "[" ? "]" : char;
        index += 1;
        while (index < sql.length) {
          if (sql[index] === closing) {
            if (closing !== "]" && sql[index + 1] === closing) {
              index += 2;
              continue;
            }
            index += 1;
            break;
          }
          index += 1;
        }
        continue;
      }
      if (char === "?") {
        positional = true;
        index += 1;
        continue;
      }
      const isNameCharacter = (value) => value === "_" || value === "$"
        || value.charCodeAt(0) >= 0x80 || /[A-Za-z0-9]/.test(value);
      const isIdentifierStart = (value) => value === "_"
        || value.charCodeAt(0) >= 0x80 || /[A-Za-z]/.test(value);
      if (isIdentifierStart(char)) {
        index += 1;
        while (index < sql.length && isNameCharacter(sql[index])) index += 1;
        continue;
      }
      if ([":", "@", "$"].includes(char)) {
        let end = index + 1;
        let hasNameCharacter = false;
        while (end < sql.length) {
          if (isNameCharacter(sql[end])) {
            hasNameCharacter = true;
            end += 1;
          } else if (sql.startsWith("::", end)) {
            end += 2;
          } else {
            break;
          }
        }
        if (!hasNameCharacter) {
          index = end;
          continue;
        }
        if (sql[end] === "(") {
          let suffixEnd = end + 1;
          while (suffixEnd < sql.length && !" \t\n\v\f\r)".includes(sql[suffixEnd])) suffixEnd += 1;
          if (sql[suffixEnd] === ")") end = suffixEnd + 1;
        }
        const name = sql.slice(index + 1, end);
        const placeholder = sql.slice(index, end);
        const parameterPlaceholders = placeholders.get(name) || [];
        if (!parameterPlaceholders.includes(placeholder)) parameterPlaceholders.push(placeholder);
        placeholders.set(name, parameterPlaceholders);
        if (!found.has(name)) {
          names.push(name);
          found.add(name);
        }
        index = end;
        continue;
      }
      index += 1;
    }
    return { names, positional, placeholders };
  };

  const collectQueryParameters = () => Object.fromEntries(
    [...queryParameterFields.querySelectorAll("[data-query-parameter]")]
      .map((input) => [input.dataset.queryParameter, input.value]),
  );

  const collectQueryParameterDescriptions = () => Object.fromEntries(
    [...queryParameterDescriptions.querySelectorAll("[data-parameter-description]")]
      .map((input) => [input.dataset.parameterDescription, input.value.trim()]),
  );

  const renderQueryParameterFields = (descriptions = null, preserveValues = true, values = null) => {
    const previousDescriptions = new Map(
      [...queryParameterDescriptions.querySelectorAll("[data-parameter-description]")]
        .map((input) => [input.dataset.parameterDescription, input.value]),
    );
    const previousValues = values ?? (preserveValues ? collectQueryParameters() : {});
    const { names, positional, placeholders } = queryParametersInSql(editor.value);
    queryParameterDescriptions.replaceChildren();
    queryParameterFields.replaceChildren();
    queryParameterDescriptions.classList.toggle("hidden", names.length === 0);
    queryParameterFields.classList.toggle("hidden", names.length === 0 && !positional);
    if (positional) {
      const warning = document.createElement("p");
      warning.className = "query-bookmark-hint";
      warning.textContent = "请使用命名参数（例如 :customer_id），不支持 ? 占位符。";
      queryParameterFields.append(warning);
    }
    if (positional && names.length === 0) {
      return;
    }
    names.forEach((name, index) => {
      const placeholderLabel = placeholders.get(name).join(" / ");
      const descriptionLabel = document.createElement("label");
      descriptionLabel.htmlFor = `query-parameter-description-${index}`;
      descriptionLabel.textContent = `参数说明 ${placeholderLabel}`;
      const descriptionInput = document.createElement("input");
      descriptionInput.id = descriptionLabel.htmlFor;
      descriptionInput.type = "text";
      descriptionInput.maxLength = 500;
      descriptionInput.dataset.parameterDescription = name;
      descriptionInput.value = descriptions?.[name] ?? previousDescriptions.get(name) ?? "";
      descriptionInput.placeholder = "可选，例如开始日期";
      queryParameterDescriptions.append(descriptionLabel, descriptionInput);

      const parameterLabel = document.createElement("label");
      parameterLabel.htmlFor = `query-parameter-${index}`;
      parameterLabel.textContent = descriptionInput.value
        ? `${descriptionInput.value}（${placeholderLabel}）`
        : placeholderLabel;
      const parameterInput = document.createElement("input");
      parameterInput.id = parameterLabel.htmlFor;
      parameterInput.type = "text";
      parameterInput.autocomplete = "off";
      parameterInput.required = true;
      parameterInput.dataset.queryParameter = name;
      const previousValue = previousValues[name];
      parameterInput.value = Object.prototype.hasOwnProperty.call(previousValues, name)
        ? previousValue == null ? "" : String(previousValue)
        : "";
      parameterInput.placeholder = "填写参数值";
      queryParameterFields.append(parameterLabel, parameterInput);
      descriptionInput.addEventListener("input", () => {
        parameterLabel.textContent = descriptionInput.value
          ? `${descriptionInput.value}（${placeholderLabel}）`
          : placeholderLabel;
      });
    });
  };

  const refreshQueryBookmarks = async (selectedId = queryBookmarkSelect.value, silent = false) => {
    try {
      const payload = await queryBookmarkRequest();
      const queries = Array.isArray(payload.queries) ? payload.queries : [];
      queryBookmarksById.clear();
      queryBookmarkSelect.replaceChildren();
      const placeholder = document.createElement("option");
      placeholder.value = "";
      placeholder.textContent = queries.length ? "选择已保存的查询" : "暂无已保存的查询";
      queryBookmarkSelect.append(placeholder);
      for (const query of queries) {
        queryBookmarksById.set(String(query.id), query);
        const option = document.createElement("option");
        option.value = String(query.id);
        option.textContent = `${query.name} · ${query.parameter_names.length} 个参数`;
        queryBookmarkSelect.append(option);
      }
      if (selectedId && queryBookmarksById.has(String(selectedId))) {
        queryBookmarkSelect.value = String(selectedId);
      } else {
        queryBookmarkSelect.value = "";
      }
      updateQueryBookmarkControls();
    } catch (error) {
      queryBookmarkSelect.replaceChildren(new Option("读取查询失败", ""));
      updateQueryBookmarkControls();
      if (!silent) showNotice(error.message, "error");
    }
  };

  const openQueryBookmark = async () => {
    const bookmarkId = queryBookmarkSelect.value;
    if (!bookmarkId) return;
    try {
      const result = await queryBookmarkRequest("GET", bookmarkId);
      const query = result.query;
      activeSavedQueryId = String(query.id);
      queryBookmarksById.set(activeSavedQueryId, query);
      $("#query-bookmark-name").value = query.name;
      editor.value = query.sql;
      invalidateQueryPlan();
      renderQueryParameterFields(query.parameter_descriptions, false);
      updateQueryBookmarkControls();
      showNotice(`已打开查询“${query.name}”。`, "success");
    } catch (error) {
      showNotice(error.message, "error");
    }
  };

  const saveQueryBookmark = async () => {
    const bookmarkId = activeSavedQueryId && queryBookmarkSelect.value === activeSavedQueryId
      ? activeSavedQueryId
      : "";
    const name = $("#query-bookmark-name").value.trim();
    const sql = editor.value.trim();
    try {
      const payload = {
        name,
        sql,
        parameter_descriptions: collectQueryParameterDescriptions(),
      };
      const result = await queryBookmarkRequest(bookmarkId ? "PUT" : "POST", bookmarkId, payload);
      const query = result.query;
      activeSavedQueryId = String(query.id);
      await refreshQueryBookmarks(query.id, true);
      $("#query-bookmark-name").value = query.name;
      editor.value = query.sql;
      invalidateQueryPlan();
      renderQueryParameterFields(query.parameter_descriptions, true);
      updateQueryBookmarkControls();
      showNotice(`已${bookmarkId ? "更新" : "保存"}查询“${query.name}”。`, "success");
    } catch (error) {
      showNotice(error.message, "error");
    }
  };

  const deleteQueryBookmark = async () => {
    const bookmarkId = queryBookmarkSelect.value;
    const query = queryBookmarksById.get(bookmarkId);
    if (!bookmarkId || !query) return;
    try {
      await queryBookmarkRequest("DELETE", bookmarkId);
      if (activeSavedQueryId === bookmarkId) activeSavedQueryId = null;
      queryBookmarkSelect.value = "";
      await refreshQueryBookmarks("", true);
      updateQueryBookmarkControls();
      showNotice(`已删除查询“${query.name}”。`, "success");
    } catch (error) {
      showNotice(error.message, "error");
    }
  };

  const loadQuerySourceFields = async (table) => {
    const request = ++querySourceFieldsRequest;
    const container = $("#query-source-fields");
    container.textContent = "正在读取字段…";
    try {
      const response = await fetch(`/api/table/${encodeURIComponent(table)}?page=1&page_size=1`);
      const payload = await response.json();
      if (!response.ok) throw new Error(payload.error || "读取字段失败");
      if (request !== querySourceFieldsRequest) return;
      const fields = payload.fields || [];
      container.replaceChildren();
      for (const field of fields) {
        const label = document.createElement("label");
        const input = document.createElement("input");
        input.type = "checkbox";
        input.value = field.name;
        const name = document.createElement("span");
        name.textContent = field.name;
        label.append(input, name);
        container.append(label);
      }
      if (!fields.length) container.textContent = "该表没有字段。";
    } catch (error) {
      if (request === querySourceFieldsRequest) container.textContent = error.message;
    }
  };

  const generateQueryFromTable = async () => {
    const table = $("#query-source-table").value;
    const columns = [...$("#query-source-fields").querySelectorAll("input:checked")].map((input) => input.value);
    if (!table) return;
    try {
      const response = await fetch("/api/query-from-table", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ table, columns }),
      });
      const payload = await response.json();
      if (!response.ok) throw new Error(payload.error || "生成查询失败");
      editor.value = payload.sql;
      invalidateQueryPlan();
      clearQueryError();
      editor.focus();
      showNotice("SQL 已生成，可以编辑后运行。", "success");
    } catch (error) {
      showNotice(error.message, "error");
    }
  };

  const openTableRow = async (table, event) => {
    const foreignKeyButton = event.target.closest("[data-fk-relation]");
    if (table === dataTable && foreignKeyButton) {
      await openForeignKeyRecord(foreignKeyButton);
      return;
    }
    const button = event.target.closest("[data-record-index]");
    if (!button) return;
    const keys = recordKeysByTable.get(table) || [];
    const key = keys[Number(button.dataset.recordIndex)];
    if (key) await openRecord(table === dataTable ? activeTable : currentView.relationship.table, key);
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

  document.querySelectorAll(".table-item").forEach((button) => button.addEventListener("click", () => {
    viewHistory.length = 0;
    activeSavedViewId = null;
    renderSavedViews();
    loadTable(button.dataset.table);
  }));
  $("#saved-view-list").addEventListener("click", async (event) => {
    const item = event.target.closest(".saved-view-item");
    if (!item) return;
    const id = item.dataset.savedViewId;
    const view = savedViews.find((savedView) => String(savedView.id) === String(id));
    if (!view) return;
    if (event.target.closest("[data-saved-view-rename]")) {
      const name = window.prompt("修改视图名称：", view.name);
      if (name === null) return;
      if (!name.trim()) {
        showNotice("视图名称不能为空。", "error");
        return;
      }
      try {
        await savedViewRequest(`/api/saved-views/${encodeURIComponent(id)}`, "PATCH", { name: name.trim() });
        await refreshSavedViews();
        showNotice("视图名称已更新。", "success");
      } catch (error) {
        showNotice(error.message, "error");
      }
      return;
    }
    if (event.target.closest("[data-saved-view-delete]")) {
      if (!window.confirm(`删除视图“${view.name}”？`)) return;
      try {
        await savedViewRequest(`/api/saved-views/${encodeURIComponent(id)}`, "DELETE");
        if (String(activeSavedViewId) === String(id)) activeSavedViewId = null;
        await refreshSavedViews();
        showNotice("视图已删除。", "success");
      } catch (error) {
        showNotice(error.message, "error");
      }
      return;
    }
    if (event.target.closest(".saved-view-open")) await openSavedView(id);
  });
  $("#open-group-summary").addEventListener("click", () => {
    groupSummaryPanel.classList.remove("hidden");
    groupSummaryPanel.scrollIntoView({ behavior: "smooth", block: "start" });
  });
  $("#close-group-summary").addEventListener("click", () => groupSummaryPanel.classList.add("hidden"));
  $("#open-profile").addEventListener("click", openProfile);
  $("#close-profile").addEventListener("click", () => profilePanel.classList.add("hidden"));
  $("#analyze-profile").addEventListener("click", loadProfile);
  $("#profile-column").addEventListener("change", () => resetProfile());
  $("#profile-top").addEventListener("input", () => resetProfile());
  $("#download-profile").addEventListener("click", async () => {
    if (!activeTable || $("#open-profile").hidden) return;
    try {
      const response = await fetch(`/profile.csv?table=${encodeURIComponent(activeTable)}`);
      if (!response.ok) {
        const payload = await response.json();
        throw new Error(payload.error || "CSV 导出失败");
      }
      const link = document.createElement("a");
      link.href = URL.createObjectURL(await response.blob());
      link.download = "sqlite-scout-profile.csv";
      document.body.append(link);
      link.click();
      link.remove();
      window.setTimeout(() => URL.revokeObjectURL(link.href), 1000);
      showNotice("字段分析 CSV 已下载。", "success");
    } catch (error) {
      showNotice(error.message, "error");
    }
  });
  summaryGroup1.addEventListener("change", markSummaryDirty);
  summaryGroup2.addEventListener("change", markSummaryDirty);
  $("#add-summary-measure").addEventListener("click", addSummaryMeasure);
  $("#run-group-summary").addEventListener("click", runGroupSummary);
  $("#download-group-summary").addEventListener("click", downloadGroupSummary);
  $("#group-summary-results").addEventListener("click", (event) => {
    const button = event.target.closest("[data-summary-sort]");
    if (!button) return;
    const column = Number(button.dataset.summarySort);
    summarySort = {
      column,
      direction: summarySort.column === column ? -summarySort.direction : 1,
    };
    if (latestGroupSummaryPayload) renderGroupSummary(latestGroupSummaryPayload);
  });
  $("#copy-group-summary-sql").addEventListener("click", async () => {
    const sqlField = $("#group-summary-sql");
    try {
      if (navigator.clipboard?.writeText) {
        await navigator.clipboard.writeText(latestGroupSummarySql);
      } else {
        sqlField.focus();
        sqlField.select();
        if (!document.execCommand("copy")) throw new Error("无法复制 SQL");
      }
      showNotice("SQL 已复制。", "success");
    } catch (error) {
      showNotice("复制失败，请手动选择并复制 SQL。", "error");
    }
  });
  $("#open-group-summary-sql").addEventListener("click", () => {
    editor.value = latestGroupSummarySql;
    invalidateQueryPlan();
    queryPanel.scrollIntoView({ behavior: "smooth", block: "start" });
    editor.focus();
  });
  $("#prev-page").addEventListener("click", () => {
    if (!activeTable || activePage <= 1) return;
    if (filterMode) fetchFilteredRows(activePage - 1, appliedRowFilter).catch((error) => showNotice(error.message, "error"));
    else loadTable(activeTable, activePage - 1);
  });
  $("#next-page").addEventListener("click", () => {
    if (!activeTable || activePage >= activePages) return;
    if (filterMode) fetchFilteredRows(activePage + 1, appliedRowFilter).catch((error) => showNotice(error.message, "error"));
    else loadTable(activeTable, activePage + 1);
  });
  $("#add-filter-condition").addEventListener("click", addFilterCondition);
  $("#filter-conditions").addEventListener("change", (event) => {
    clearActiveSavedView();
    if (event.target.matches(".filter-operation")) renderConditionValues(event.target.closest(".filter-condition"));
  });
  $("#filter-conditions").addEventListener("input", clearActiveSavedView);
  $("#filter-conditions").addEventListener("click", (event) => {
    if (event.target.matches(".remove-condition")) {
      event.target.closest(".filter-condition").remove();
      clearActiveSavedView();
    }
  });
  $("#add-filter-condition").addEventListener("click", clearActiveSavedView);
  $("#filter-columns").addEventListener("change", clearActiveSavedView);
  $("#filter-columns").addEventListener("click", (event) => {
    const button = event.target.closest("[data-column-move]");
    if (!button || button.disabled) return;
    const row = button.closest(".filter-column");
    if (button.dataset.columnMove === "up") row.previousElementSibling.before(row);
    else row.nextElementSibling.after(row);
    updateColumnOrderControls();
    clearActiveSavedView();
  });
  $("#table-search-keyword").addEventListener("input", clearActiveSavedView);
  $("#filter-sort-column").addEventListener("change", clearActiveSavedView);
  $("#filter-sort-direction").addEventListener("change", clearActiveSavedView);
  $("#apply-row-filter").addEventListener("click", () => fetchFilteredRows(1).catch((error) => showNotice(error.message, "error")));
  $("#save-current-view").addEventListener("click", saveCurrentView);
  $("#table-search-keyword").addEventListener("keydown", (event) => {
    if (event.key === "Enter") fetchFilteredRows(1).catch((error) => showNotice(error.message, "error"));
  });
  dataTable.querySelector("thead").addEventListener("click", (event) => {
    const button = event.target.closest("[data-sort-field]");
    if (!button) return;
    const sortColumn = $("#filter-sort-column");
    const sortDirection = $("#filter-sort-direction");
    const sameColumn = sortColumn.value === button.dataset.sortField;
    sortColumn.value = button.dataset.sortField;
    sortDirection.value = sameColumn && sortDirection.value === "asc" ? "desc" : "asc";
    clearActiveSavedView();
    fetchFilteredRows(1).catch((error) => showNotice(error.message, "error"));
  });
  $("#reset-row-filter").addEventListener("click", () => {
    clearActiveSavedView();
    $("#filter-conditions").innerHTML = "";
    $("#table-search-keyword").value = "";
    $("#filter-sort-column").value = "";
    $("#filter-sort-direction").value = "asc";
    $("#filter-columns").querySelectorAll("input").forEach((input) => { input.checked = true; });
    if (activeTable) fetchFilteredRows(1).catch((error) => showNotice(error.message, "error"));
  });
  $("#download-filter-csv").addEventListener("click", downloadFilteredCsv);
  dataTable.querySelector("tbody").addEventListener("click", (event) => openTableRow(dataTable, event));
  recordTable.querySelector("tbody").addEventListener("click", (event) => openTableRow(recordTable, event));
  $("#record-relations").addEventListener("click", (event) => {
    const button = event.target.closest("[data-relation-index]");
    if (!button) return;
    const relationship = currentView.payload.relationships[Number(button.dataset.relationIndex)];
    if (relationship) openRelated(relationship);
  });
  $("#manual-related-table").addEventListener("change", async (event) => {
    try {
      await loadRelatedTableFields(event.target.value);
    } catch (error) {
      showNotice(error.message, "error");
    }
  });
  $("#add-field-pair").addEventListener("click", addFieldPair);
  $("#manual-field-pairs").addEventListener("click", (event) => {
    const remove = event.target.closest(".remove-field-pair");
    if (remove) remove.closest(".manual-field-pair").remove();
  });
  $("#manual-relation-form").addEventListener("submit", saveManualRelation);
  $("#record-back").addEventListener("click", restorePreviousView);
  $("#record-edit-fields").addEventListener("input", () => {
    clearChangeSqlPreview();
    clearRecordUpdatePreview();
  });
  $("#start-record-edit").addEventListener("click", () => setRecordEditMode(true));
  $("#cancel-record-edit").addEventListener("click", () => {
    if (currentView && currentView.kind === "record") renderRecord(currentView);
  });
  $("#preview-record-update").addEventListener("click", async () => {
    const view = currentView;
    if (!view || view.kind !== "record") return;
    const requestId = clearRecordUpdatePreview();
    const changes = editorChanges();
    try {
      const payload = await requestChangeSql("update", changes);
      if (requestId !== latestRecordUpdateRequest || currentView !== view) return;
      renderRecordUpdatePreview(payload, changes);
      showNotice(`已预览 ${payload.differences.length} 个字段的变更。`, "success");
    } catch (error) {
      if (requestId === latestRecordUpdateRequest && currentView === view) {
        showNotice(error.message, "error");
      }
    }
  });
  $("#confirm-record-update").addEventListener("click", async () => {
    const view = currentView;
    const changes = pendingRecordUpdateChanges;
    if (!view || view.kind !== "record" || !changes) return;
    const requestId = ++latestRecordUpdateRequest;
    pendingRecordUpdateChanges = null;
    const fields = $("#record-edit-fields").querySelectorAll("textarea[data-column]");
    fields.forEach((field) => { field.disabled = true; });
    $("#confirm-record-update").disabled = true;
    try {
      const result = await requestRecordUpdate(view, changes);
      if (requestId !== latestRecordUpdateRequest || currentView !== view) return;
      currentView = {
        ...view,
        key: result.record.record_key,
        payload: result.record,
      };
      renderRecord(currentView);
      showNotice(`已更新 ${result.affected_rows} 条记录。`, "success");
    } catch (error) {
      if (requestId === latestRecordUpdateRequest && currentView === view) {
        fields.forEach((field) => { field.disabled = false; });
        $("#confirm-record-update").disabled = false;
        showNotice(error.message, "error");
      }
    }
  });
  $("#revise-record-update").addEventListener("click", () => {
    clearRecordUpdatePreview();
    $("#record-edit-fields").querySelector("textarea[data-column]")?.focus();
  });
  $("#build-update-sql").addEventListener("click", async () => {
    const requestId = clearChangeSqlPreview();
    try {
      const changes = Object.create(null);
      $("#record-edit-fields").querySelectorAll("textarea[data-column]").forEach((field) => {
        changes[field.dataset.column] = field.value;
      });
      const payload = await requestChangeSql("update", changes);
      if (requestId !== latestChangeSqlRequest) return;
      renderChangeSql(payload, true);
      showNotice("UPDATE SQL 已生成；请检查差异后再复制到数据库客户端执行。", "success");
    } catch (error) {
      if (requestId === latestChangeSqlRequest) showNotice(error.message, "error");
    }
  });
  $("#build-delete-sql").addEventListener("click", async () => {
    const requestId = clearChangeSqlPreview();
    try {
      const payload = await requestChangeSql("delete");
      if (requestId !== latestChangeSqlRequest) return;
      renderChangeSql(payload, false);
      showNotice("DELETE SQL 已生成；工具没有删除记录。", "success");
    } catch (error) {
      if (requestId === latestChangeSqlRequest) showNotice(error.message, "error");
    }
  });
  $("#copy-change-sql").addEventListener("click", () => copySql($("#change-sql-output")).catch((error) => showNotice(error.message, "error")));
  $("#build-insert-sql").addEventListener("click", async () => {
    if (!currentView || currentView.kind !== "record") return;
    const view = currentView;
    try {
      const response = await fetch(`/api/change-sql/insert/${encodeURIComponent(view.table)}`);
      const payload = await response.json();
      if (!response.ok) throw new Error(payload.error || "生成 INSERT 模板失败");
      if (currentView !== view) return;
      $("#insert-sql-output").value = payload.sql;
      $("#insert-sql-preview").classList.remove("hidden");
      showNotice("INSERT 模板已生成；请按需填写字段值后再执行。", "success");
    } catch (error) {
      showNotice(error.message, "error");
    }
  });
  $("#copy-insert-sql").addEventListener("click", () => copySql($("#insert-sql-output")).catch((error) => showNotice(error.message, "error")));
  $("#related-back").addEventListener("click", restorePreviousView);
  $("#related-prev-page").addEventListener("click", () => currentView.kind === "related" && currentView.page > 1 && loadRelatedPage(currentView.page - 1));
  $("#related-next-page").addEventListener("click", () => currentView.kind === "related" && currentView.page < (currentView.payload.pages || 1) && loadRelatedPage(currentView.page + 1));
  $("#run-query").addEventListener("click", () => runQuery());
  $("#show-query-plan").addEventListener("click", showQueryPlan);
  queryBookmarkSelect.addEventListener("change", updateQueryBookmarkControls);
  $("#run-query-bookmark").addEventListener("click", openQueryBookmark);
  $("#new-query-bookmark").addEventListener("click", () => {
    activeSavedQueryId = null;
    queryBookmarkSelect.value = "";
    $("#query-bookmark-name").value = "";
    renderQueryParameterFields({}, false);
    updateQueryBookmarkControls();
    $("#query-bookmark-name").focus();
  });
  $("#save-query-bookmark").addEventListener("click", saveQueryBookmark);
  $("#delete-query-bookmark").addEventListener("click", deleteQueryBookmark);
  $("#download-csv").addEventListener("click", () => downloadQuery("csv"));
  $("#download-json").addEventListener("click", () => downloadQuery("json"));
  $("#download-markdown").addEventListener("click", () => downloadQuery("markdown"));
  $("#download-html").addEventListener("click", () => downloadQuery("html"));
  queryExportColumns.addEventListener("change", updateQueryExportSelection);
  queryExportTitle.addEventListener("input", updateQueryExportSelection);
  queryExportSelectAll.addEventListener("change", () => {
    queryExportColumns.querySelectorAll("input").forEach((input) => { input.checked = queryExportSelectAll.checked; });
    updateQueryExportSelection();
  });
  queryExportForm.addEventListener("submit", confirmQueryExport);
  $("#query-export-cancel").addEventListener("click", closeQueryExportPreview);
  $("#query-prev-page").addEventListener("click", () => queryPage > 1 && runQuery(queryPage - 1, latestSql, latestQueryParameters));
  $("#query-next-page").addEventListener("click", () => queryHasMore && runQuery(queryPage + 1, latestSql, latestQueryParameters));
  $("#query-source-table").addEventListener("change", (event) => loadQuerySourceFields(event.target.value));
  $("#generate-query").addEventListener("click", generateQueryFromTable);
  queryHistorySelect.addEventListener("change", () => {
    $("#reopen-query").disabled = !queryHistorySelect.value;
  });
  $("#reopen-query").addEventListener("click", () => {
    const query = queryHistoryById.get(queryHistorySelect.value);
    if (!query) return;
    editor.value = query.sql;
    invalidateQueryPlan();
    const parameters = query.parameters || {};
    renderQueryParameterFields({}, false, parameters);
    editor.focus();
    runQuery(1, query.sql, parameters);
  });
  document.querySelectorAll("[data-sql]").forEach((button) => button.addEventListener("click", () => {
    editor.value = button.dataset.sql;
    invalidateQueryPlan();
    renderQueryParameterFields(null, false);
    runQuery();
  }));
  editor.addEventListener("input", () => {
    invalidateQueryPlan();
    renderQueryParameterFields();
    updateQueryBookmarkControls();
  });
  queryParameterFields.addEventListener("input", invalidateQueryPlan);
  editor.addEventListener("keydown", (event) => {
    if ((event.ctrlKey || event.metaKey) && event.key === "Enter") {
      event.preventDefault();
      runQuery();
    }
  });

  const initialTable = document.querySelector(".table-item.active") || document.querySelector(".table-item");
  renderQueryParameterFields({}, false);
  if (initialTable) loadTable(initialTable.dataset.table);
  void refreshSavedViews(true);
  void refreshQueryBookmarks("", true);
  const querySourceTable = $("#query-source-table");
  if (querySourceTable && initialTable) querySourceTable.value = initialTable.dataset.table;
  if (querySourceTable?.value) loadQuerySourceFields(querySourceTable.value);
  if (new URLSearchParams(location.search).has("sql")) {
    requestAnimationFrame(() => {
      queryPanel.scrollIntoView({ block: "start" });
      editor.focus({ preventScroll: true });
    });
  }
  void loadQueryHistory();
})();
