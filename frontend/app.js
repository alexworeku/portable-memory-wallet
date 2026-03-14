/* ── State ──────────────────────────────────────────────────────── */
const state = {
  view: "all",          // "all" | "bucket" | "app" | "health"
  buckets: [],
  apps: [],
  selectedBucket: null,
  selectedApp: null,    // full app object from API
  allItems: [],
  bucketItems: [],
  appItems: [],
  atRiskItems: [],
  dormantItems: [],
  healthData: null,
  // Pending cedar permission edits: { [memory_type]: { [action]: bool } }
  pendingPermissions: {},
  pendingEnabled: null,
  // Memory modal
  memoryEdit: null,   // null = add mode, object = edit mode (contains key, memory_type, plain_text, title)
  deleteTarget: null, // { key, memory_type } pending deletion
};

/* ── DOM refs ───────────────────────────────────────────────────── */
const $ = (id) => document.getElementById(id);

const navAll             = $("navAll");
const navAllCount        = $("navAllCount");
const navHealth          = $("navHealth");
const navHealthAlert     = $("navHealthAlert");
const bucketNav          = $("bucketNav");
const appsNav            = $("appsNav");
const viewAll            = $("viewAll");
const viewBucket         = $("viewBucket");
const viewApp            = $("viewApp");
const viewHealth         = $("viewHealth");
const allMemoryCount     = $("allMemoryCount");
const allMemoryBody      = $("allMemoryBody");
const searchInput        = $("searchInput");
const searchClearBtn     = $("searchClearBtn");
const bucketFilter       = $("bucketFilter");
const exportBtn          = $("exportBtn");
const exportModal        = $("exportModal");
const exportBucketList   = $("exportBucketList");
const exportFilename     = $("exportFilename");
const exportFmtExt       = $("exportFmtExt");
const bucketSearchInput  = $("bucketSearchInput");
const bucketSearchClear  = $("bucketSearchClearBtn");
const breadcrumbBack     = $("breadcrumbBack");
const bucketBreadcrumb   = $("bucketBreadcrumbName");
const bucketDetailIcon   = $("bucketDetailIcon");
const bucketDetailName   = $("bucketDetailName");
const bucketDetailDesc   = $("bucketDetailDesc");
const bucketDetailCount  = $("bucketDetailCount");
const bucketMemoryBody   = $("bucketMemoryBody");
const appBreadcrumbBack  = $("appBreadcrumbBack");
const appBreadcrumbName  = $("appBreadcrumbName");
const appAvatar          = $("appAvatar");
const appDetailName      = $("appDetailName");
const appStatusChip      = $("appStatusChip");
const appDetailMeta      = $("appDetailMeta");
const appEnabledToggle   = $("appEnabledToggle");
const saveAppBtn         = $("saveAppBtn");
const appMemoriesBody    = $("appMemoriesBody");
const appMemorySearch    = $("appMemorySearch");
const appMemorySearchClear = $("appMemorySearchClear");
const cedarPermissions   = $("cedarPermissions");
const accessLogBody      = $("accessLogBody");
const canvasSyncSection  = $("canvasSyncSection");
const canvasSyncBtn      = $("canvasSyncBtn");
const canvasSyncMeta     = $("canvasSyncMeta");
const newBucketBtn       = $("newBucketBtn");
const newBucketModal     = $("newBucketModal");
const closeModalBtn      = $("closeModalBtn");
const cancelModalBtn     = $("cancelModalBtn");
const createBucketBtn    = $("createBucketBtn");
const newBucketName      = $("newBucketName");
const newBucketSlug      = $("newBucketSlug");
const newBucketDescEl    = $("newBucketDesc");
// Memory add/edit modal
const memoryModal        = $("memoryModal");
const memoryModalTitle   = $("memoryModalTitle");
const memoryModalBucket  = $("memoryModalBucket");
const memoryModalText    = $("memoryModalText");
const memoryModalTitleField = $("memoryModalTitleField");
const memoryModalError   = $("memoryModalError");
// Delete confirm modal
const deleteConfirmModal   = $("deleteConfirmModal");
const deleteConfirmPreview = $("deleteConfirmPreview");

/* ── Boot ───────────────────────────────────────────────────────── */
async function boot() {
  bindEvents();
  await refreshAll();
}

function bindEvents() {
  navAll.addEventListener("click", () => switchView("all"));
  navHealth.addEventListener("click", () => switchView("health"));

  // All memory
  searchInput.addEventListener("input", () => { syncClear(searchInput, searchClearBtn); debounce("all", runAllSearch); });
  searchInput.addEventListener("keydown", (e) => e.key === "Enter" && runAllSearch());
  searchClearBtn.addEventListener("click", () => { searchInput.value = ""; state.searchQuery = ""; syncClear(searchInput, searchClearBtn); loadAll(); });
  bucketFilter.addEventListener("change", () => { searchInput.value = ""; syncClear(searchInput, searchClearBtn); loadAll(); });
  exportBtn.addEventListener("click", () => openExportModal("all"));
  $("exportModalClose").addEventListener("click", closeExportModal);
  $("exportModalCancel").addEventListener("click", closeExportModal);
  $("exportModalDo").addEventListener("click", runExport);
  exportModal.addEventListener("click", (e) => { if (e.target === exportModal) closeExportModal(); });
  document.querySelectorAll('input[name="exportFmt"]').forEach(r =>
    r.addEventListener("change", () => { exportFmtExt.textContent = "." + r.value; })
  );

  // Bucket detail
  breadcrumbBack.addEventListener("click", () => switchView("all"));
  $("bucketExportBtn").addEventListener("click", () => openExportModal("bucket"));
  bucketSearchInput.addEventListener("input", () => { syncClear(bucketSearchInput, bucketSearchClear); debounce("bucket", runBucketSearch); });
  bucketSearchInput.addEventListener("keydown", (e) => e.key === "Enter" && runBucketSearch());
  bucketSearchClear.addEventListener("click", () => { bucketSearchInput.value = ""; syncClear(bucketSearchInput, bucketSearchClear); renderBucketTable(state.bucketItems); });
  // bucket export handled via dropdown below

  // App detail
  appBreadcrumbBack.addEventListener("click", () => switchView("all"));
  appEnabledToggle.addEventListener("change", () => { state.pendingEnabled = appEnabledToggle.checked; });
  saveAppBtn.addEventListener("click", saveAppChanges);
  appMemorySearch.addEventListener("input", () => { syncClear(appMemorySearch, appMemorySearchClear); debounce("appsearch", runAppMemorySearch); });
  appMemorySearch.addEventListener("keydown", (e) => e.key === "Enter" && runAppMemorySearch());
  appMemorySearchClear.addEventListener("click", () => { appMemorySearch.value = ""; syncClear(appMemorySearch, appMemorySearchClear); renderAppMemoryTable(state.appItems); });

  // Add Memory buttons
  $("addMemoryAllBtn").addEventListener("click", () => openMemoryModal(null, null));
  $("addMemoryBucketBtn").addEventListener("click", () => openMemoryModal(null, state.selectedBucket?.memory_type || null));
  $("addMemoryAppBtn").addEventListener("click", () => openMemoryModal(null, null));

  // Memory modal
  $("memoryModalClose").addEventListener("click", closeMemoryModal);
  $("memoryModalCancel").addEventListener("click", closeMemoryModal);
  $("memoryModalSave").addEventListener("click", saveMemory);
  memoryModal.addEventListener("click", (e) => { if (e.target === memoryModal) closeMemoryModal(); });

  // Delete confirm modal
  $("deleteConfirmClose").addEventListener("click", closeDeleteConfirm);
  $("deleteConfirmCancel").addEventListener("click", closeDeleteConfirm);
  $("deleteConfirmDo").addEventListener("click", doDeleteMemory);
  deleteConfirmModal.addEventListener("click", (e) => { if (e.target === deleteConfirmModal) closeDeleteConfirm(); });

  // Memory health view
  if ($("refreshHealthBtn")) $("refreshHealthBtn").addEventListener("click", loadHealthView);
  if ($("healthPanelClose")) $("healthPanelClose").addEventListener("click", () => $("memoryHealthPanel").classList.add("hidden"));

  // Canvas sync
  canvasSyncBtn.addEventListener("click", syncCanvas);

  // Access Log collapsible
  $("accessLogToggleBtn").addEventListener("click", () => {
    const btn = $("accessLogToggleBtn");
    const body = $("accessLogCollapsible");
    const expanded = btn.getAttribute("aria-expanded") === "true";
    btn.setAttribute("aria-expanded", String(!expanded));
    body.classList.toggle("hidden", expanded);
    if (!expanded && state.selectedApp) loadAppAccessLog(state.selectedApp.app_id);
  });

  // Bucket Access collapsible
  $("cedarToggleBtn").addEventListener("click", () => {
    const btn = $("cedarToggleBtn");
    const body = $("cedarCollapsible");
    const expanded = btn.getAttribute("aria-expanded") === "true";
    btn.setAttribute("aria-expanded", String(!expanded));
    body.classList.toggle("hidden", expanded);
  });

  // Modal
  newBucketBtn.addEventListener("click", openModal);
  closeModalBtn.addEventListener("click", closeModal);
  cancelModalBtn.addEventListener("click", closeModal);
  createBucketBtn.addEventListener("click", createBucket);
  newBucketModal.addEventListener("click", (e) => { if (e.target === newBucketModal) closeModal(); });
  document.addEventListener("keydown", (e) => { if (e.key === "Escape") { closeModal(); closeExportModal(); closeMemoryModal(); closeDeleteConfirm(); } });
}

/* ── Debounce helper ────────────────────────────────────────────── */
const _timers = {};
function debounce(key, fn, ms = 300) {
  clearTimeout(_timers[key]);
  _timers[key] = setTimeout(fn, ms);
}

/* ── View switching ─────────────────────────────────────────────── */
function switchView(view, payload = null) {
  state.view = view;

  viewAll.classList.toggle("hidden", view !== "all");
  viewBucket.classList.toggle("hidden", view !== "bucket");
  viewApp.classList.toggle("hidden", view !== "app");
  viewHealth.classList.toggle("hidden", view !== "health");

  navAll.classList.toggle("active", view === "all");
  navHealth.classList.toggle("active", view === "health");
  renderBucketNav();
  renderAppsNav();

  if (view === "all") {
    loadAll();
  } else if (view === "bucket") {
    state.selectedBucket = payload;
    loadBucket(payload);
  } else if (view === "app") {
    state.selectedApp = payload;
    loadApp(payload);
  } else if (view === "health") {
    loadHealthView();
  }
}

/* ── Initial load ───────────────────────────────────────────────── */
async function refreshAll() {
  const [overview, appsPayload] = await Promise.all([
    api("/api/wallet/overview"),
    api("/api/wallet/apps"),
  ]);

  state.buckets = Array.isArray(overview.buckets) ? overview.buckets : [];
  state.apps    = Array.isArray(appsPayload.apps) ? appsPayload.apps : [];

  navAllCount.textContent = overview.total_objects ?? "";

  renderBucketNav();
  renderAppsNav();
  renderBucketFilterOptions();
  await loadAll();

  // Background: load health data to update sidebar badge
  api("/api/wallet/memory/health").then(h => {
    state.healthData = h;
    const atRisk = (h.overall?.at_risk ?? 0) + (h.overall?.dormant ?? 0);
    if (atRisk > 0) {
      navHealthAlert.textContent = atRisk;
      navHealthAlert.classList.remove("hidden");
    } else {
      navHealthAlert.classList.add("hidden");
    }
  }).catch(() => {});
}

/* ── All Memory ─────────────────────────────────────────────────── */
async function loadAll() {
  const bucket = bucketFilter.value.trim();
  const query  = searchInput.value.trim();
  if (query) { await runAllSearch(); return; }

  const path = bucket
    ? `/api/wallet/latest?bucket=${enc(bucket)}&limit=60`
    : "/api/wallet/latest?limit=60";

  skeleton(allMemoryBody, 4, true);
  const payload = await api(path);
  state.allItems = payload.items || [];
  renderAllTable(state.allItems);
}

async function runAllSearch() {
  const query  = searchInput.value.trim();
  const bucket = bucketFilter.value.trim();
  if (!query) { return loadAll(); }

  skeleton(allMemoryBody, 4, true);
  const result = await api("/api/wallet/search", {
    method: "POST",
    body: JSON.stringify({ query, limit: 60, buckets: bucket ? [bucket] : undefined }),
  });
  state.allItems = result.results || [];
  renderAllTable(state.allItems);
}

function renderAllTable(items) {
  allMemoryBody.innerHTML = "";
  allMemoryCount.textContent = items.length;
  if (!items.length) { allMemoryBody.appendChild(emptyRow(6)); return; }

  for (const item of items) {
    const slug = item.memory_type || item.bucket || "";
    const row  = document.createElement("tr");
    row.innerHTML = `
      <td class="col-text"><span class="cell-text">${esc(trunc(item.plain_text || item.short_summary || "", 200))}</span></td>
      <td class="col-strength">${strengthCell(item.memory)}</td>
      <td class="col-bucket">${bucketTag(slug)}</td>
      <td class="col-by">${updatedBy(item.changed_by)}</td>
      <td class="col-date"><span class="cell-date">${relDate(item.updated_at)}</span></td>
      <td class="col-actions">${rowActions(item)}</td>`;
    wireRowActions(row, item);
    allMemoryBody.appendChild(row);
  }
}

/* ── Bucket detail ──────────────────────────────────────────────── */
async function loadBucket(bucket) {
  const slug = bucket.memory_type;
  bucketBreadcrumb.textContent = bucket.name || slug;
  bucketDetailName.textContent = bucket.name || slug;
  bucketDetailDesc.textContent = bucket.description || "";
  bucketDetailIcon.style.background = bucketColor(slug);
  bucketDetailCount.textContent = "";
  bucketSearchInput.value = "";
  syncClear(bucketSearchInput, bucketSearchClear);

  skeleton(bucketMemoryBody, 4, false);
  const payload = await api(`/api/wallet/latest?bucket=${enc(slug)}&limit=60`);
  state.bucketItems = payload.items || [];
  renderBucketTable(state.bucketItems);
  bucketDetailCount.textContent = state.bucketItems.length;
}

async function runBucketSearch() {
  const query = bucketSearchInput.value.trim();
  if (!query) { return renderBucketTable(state.bucketItems); }
  const slug = state.selectedBucket?.memory_type;
  if (!slug) return;

  skeleton(bucketMemoryBody, 4, false);
  const result = await api("/api/wallet/search", {
    method: "POST",
    body: JSON.stringify({ query, limit: 60, buckets: [slug] }),
  });
  renderBucketTable(result.results || []);
}

function renderBucketTable(items) {
  bucketMemoryBody.innerHTML = "";
  if (!items.length) { bucketMemoryBody.appendChild(emptyRow(5)); return; }

  for (const item of items) {
    const row = document.createElement("tr");
    row.innerHTML = `
      <td class="col-text"><span class="cell-text">${esc(trunc(item.plain_text || item.short_summary || "", 240))}</span></td>
      <td class="col-strength">${strengthCell(item.memory)}</td>
      <td class="col-by">${updatedBy(item.changed_by)}</td>
      <td class="col-date"><span class="cell-date">${relDate(item.updated_at)}</span></td>
      <td class="col-actions">${rowActions(item)}</td>`;
    wireRowActions(row, item);
    bucketMemoryBody.appendChild(row);
  }
}

/* ── App detail ─────────────────────────────────────────────────── */
async function loadApp(appData) {
  // Fetch full app info with permissions
  const payload = await api(`/api/wallet/apps/${enc(appData.app_id)}`);
  const app = payload.app || appData;
  state.selectedApp = app;
  state.pendingPermissions = {};
  state.pendingEnabled = null;

  // Breadcrumb + header
  appBreadcrumbName.textContent = app.app_name || app.app_id;
  appDetailName.textContent     = app.app_name || app.app_id;
  appDetailMeta.textContent     = app.connected_on
    ? `Connected ${relDate(app.connected_on)}`
    : "Connected app";

  // Avatar initials
  const initials = (app.app_name || "?").split(/\s+/).map(w => w[0]).join("").slice(0, 2).toUpperCase();
  appAvatar.textContent = initials;

  // Status chip
  const expired  = app.is_expired;
  const enabled  = app.enabled && !expired;
  appStatusChip.className = `status-chip ${expired ? "expired" : enabled ? "enabled" : "disabled"}`;
  appStatusChip.textContent = expired ? "Expired" : enabled ? "Enabled" : "Disabled";

  // Toggle
  appEnabledToggle.checked = Boolean(app.enabled);

  // Load memories
  state.appItems = [];
  appMemorySearch.value = "";
  syncClear(appMemorySearch, appMemorySearchClear);
  skeleton(appMemoriesBody, 3, false);

  const memPayload = await api(`/api/wallet/apps/${enc(app.app_id)}/memories?limit=40`);
  state.appItems = memPayload.items || [];
  renderAppMemoryTable(state.appItems);

  // Canvas sync section
  const isCanvas = app.app_id === "canvas-lms";
  canvasSyncSection.classList.toggle("hidden", !isCanvas);
  if (isCanvas) {
    const lastSync = app.last_memory_access_at;
    canvasSyncMeta.textContent = lastSync
      ? `Last synced ${relDate(lastSync)}`
      : "Never synced";
  }

  // Access log — reset to collapsed state
  $("accessLogToggleBtn").setAttribute("aria-expanded", "false");
  $("accessLogCollapsible").classList.add("hidden");
  accessLogBody.innerHTML = "";

  // Cedar permissions — reset to collapsed state
  const cedarToggleBtn = $("cedarToggleBtn");
  const cedarCollapsible = $("cedarCollapsible");
  cedarToggleBtn.setAttribute("aria-expanded", "false");
  cedarCollapsible.classList.add("hidden");
  renderCedarPermissions(app);
}

async function runAppMemorySearch() {
  const query = appMemorySearch.value.trim();
  if (!query) { return renderAppMemoryTable(state.appItems); }
  const appId = state.selectedApp?.app_id;
  if (!appId) return;

  skeleton(appMemoriesBody, 3, false);
  const result = await api(`/api/wallet/apps/${enc(appId)}/memories?limit=40&query=${enc(query)}`);
  renderAppMemoryTable(result.items || []);
}

function renderAppMemoryTable(items) {
  appMemoriesBody.innerHTML = "";
  if (!items.length) { appMemoriesBody.appendChild(emptyRow(4)); return; }

  for (const item of items) {
    const slug = item.memory_type || item.bucket || "";
    const row  = document.createElement("tr");
    row.innerHTML = `
      <td class="col-text"><span class="cell-text">${esc(trunc(item.plain_text || item.short_summary || "", 220))}</span></td>
      <td class="col-bucket">${bucketTag(slug)}</td>
      <td class="col-date"><span class="cell-date">${relDate(item.updated_at)}</span></td>
      <td class="col-actions">${rowActions()}</td>`;
    wireRowActions(row, item);
    appMemoriesBody.appendChild(row);
  }
}

/* ── Row action helpers ─────────────────────────────────────────── */
function rowActions(item) {
  const mem = item?.memory || {};
  const isDormant = mem.consolidation_state === "dormant";
  const isFading  = mem.strength_label === "fading" || mem.strength_label === "weak" || isDormant;
  const recallTitle = isDormant ? "Reactivate this memory" : "Recall to strengthen memory";
  return `<div class="row-actions">
    ${isFading ? `<button class="btn-row btn-row-recall" title="${recallTitle}" type="button" aria-label="Reinforce">
      <svg width="14" height="14" viewBox="0 0 14 14" fill="none">
        <path d="M11.5 2.5A5 5 0 1 0 12 6" stroke="currentColor" stroke-width="1.4" stroke-linecap="round" stroke-linejoin="round"/>
        <path d="M12 2.5V5.5H9" stroke="currentColor" stroke-width="1.4" stroke-linecap="round" stroke-linejoin="round"/>
      </svg>
    </button>` : ""}
    <button class="btn-row btn-row-edit" title="Edit memory" type="button" aria-label="Edit">
      <svg width="14" height="14" viewBox="0 0 14 14" fill="none">
        <path d="M9.5 2.5l2 2L4 12H2v-2L9.5 2.5z" stroke="currentColor" stroke-width="1.4" stroke-linecap="round" stroke-linejoin="round"/>
      </svg>
    </button>
    <button class="btn-row btn-row-delete" title="Forget memory" type="button" aria-label="Forget">
      <svg width="14" height="14" viewBox="0 0 14 14" fill="none">
        <path d="M2 3.5h10M5.5 3.5V2h3v1.5M5.5 6v4.5M8.5 6v4.5M3 3.5l.5 8a1 1 0 001 .9h5a1 1 0 001-.9l.5-8" stroke="currentColor" stroke-width="1.4" stroke-linecap="round" stroke-linejoin="round"/>
      </svg>
    </button>
  </div>`;
}

function wireRowActions(row, item) {
  const recallBtn = row.querySelector(".btn-row-recall");
  if (recallBtn) {
    recallBtn.addEventListener("click", (e) => {
      e.stopPropagation();
      recallMemory(item, recallBtn);
    });
  }
  row.querySelector(".btn-row-edit").addEventListener("click", (e) => {
    e.stopPropagation();
    openMemoryModal(item, null);
  });
  row.querySelector(".btn-row-delete").addEventListener("click", (e) => {
    e.stopPropagation();
    openDeleteConfirm(item);
  });
}

/* ── Human memory: recall / reinforce ──────────────────────────── */
async function recallMemory(item, btn) {
  const bucket = item.memory_type || item.bucket;
  const key    = item.key;
  if (!bucket || !key) return;

  if (btn) { btn.disabled = true; }
  try {
    const result = await api("/api/wallet/memory/recall", {
      method: "POST",
      body: JSON.stringify({ bucket, key }),
    });
    // Update the item's memory fields in place and re-render
    if (result.object?.memory) {
      item.memory = result.object.memory;
      // Update the row's strength cell
      const td = btn?.closest("tr")?.querySelector(".col-strength");
      if (td) td.innerHTML = strengthCell(item.memory);
      // Remove recall button if now strong enough
      const mem = item.memory;
      if (mem.strength_label !== "fading" && mem.strength_label !== "weak" && mem.consolidation_state !== "dormant") {
        btn?.closest(".row-actions")?.querySelector(".btn-row-recall")?.remove();
      }
    }
  } catch (err) {
    showError(err);
  } finally {
    if (btn) btn.disabled = false;
  }
}

/* ── Memory Health View ─────────────────────────────────────────── */
async function loadHealthView() {
  $("healthRingArc").style.strokeDashoffset = "201";
  $("healthRingLabel").textContent = "…";
  $("atRiskBody").innerHTML = `<tr><td colspan="5"><span class="skeleton" style="width:200px"></span></td></tr>`;
  $("dormantBody").innerHTML = `<tr><td colspan="4"><span class="skeleton" style="width:200px"></span></td></tr>`;

  try {
    const [health, atRisk, dormant] = await Promise.all([
      api("/api/wallet/memory/health"),
      api("/api/wallet/memory/at-risk?limit=30"),
      api("/api/wallet/memory/dormant?limit=30"),
    ]);

    state.healthData  = health;
    state.atRiskItems = atRisk.items || [];
    state.dormantItems = dormant.items || [];

    const overall = health.overall || {};
    const score   = overall.overall_score ?? 0;

    // Update sidebar badge
    const alertCount = (overall.at_risk ?? 0) + (overall.dormant ?? 0);
    navHealthAlert.textContent = alertCount;
    navHealthAlert.classList.toggle("hidden", alertCount === 0);

    // Ring arc
    const circumference = 201;
    const offset = circumference - (score / 100) * circumference;
    $("healthRingArc").style.strokeDashoffset = offset;
    const ringColor = score >= 75 ? "var(--green)" : score >= 45 ? "var(--gold)" : "var(--red)";
    $("healthRingArc").style.stroke = ringColor;
    $("healthRingLabel").textContent = `${Math.round(score)}%`;
    $("healthOverallScore").textContent = `${Math.round(score)}% health`;

    // Stat counts
    ["strong","moderate","fading","weak","dormant"].forEach(k => {
      const el = $(`hsStat-${k}`);
      if (el) el.textContent = overall[k] ?? 0;
    });

    // Per-bucket bars
    const barsEl = $("healthBucketBars");
    barsEl.innerHTML = "";
    const buckets = health.buckets || [];
    for (const b of buckets) {
      const s = b.overall_score ?? 0;
      const barColor = s >= 75 ? "var(--green)" : s >= 45 ? "var(--gold)" : "var(--red)";
      const bar = document.createElement("div");
      bar.className = "bucket-health-bar-row";
      bar.innerHTML = `
        <div class="bhb-label">
          <span class="bucket-dot" data-bucket="${esc(knownBuckets.has(b.bucket) ? b.bucket : "default")}"></span>
          <span>${esc(b.bucket_name || b.bucket)}</span>
          <span class="bhb-score" style="color:${barColor}">${Math.round(s)}%</span>
        </div>
        <div class="bhb-track">
          <div class="bhb-fill" style="width:${s}%;background:${barColor}"></div>
        </div>
        <div class="bhb-counts">
          <span class="hs-dot hs-strong" style="margin-right:3px"></span>${b.strong ?? 0} strong &nbsp;
          <span class="hs-dot hs-fading" style="margin-right:3px"></span>${(b.fading ?? 0) + (b.weak ?? 0)} fading &nbsp;
          <span class="hs-dot hs-dormant" style="margin-right:3px"></span>${b.dormant ?? 0} dormant
        </div>`;
      barsEl.appendChild(bar);
    }

    // At-risk table
    const atRiskCount = $("atRiskCount");
    atRiskCount.textContent = state.atRiskItems.length;
    renderHealthTable($("atRiskBody"), state.atRiskItems, true);

    // Dormant table
    const dormantCount = $("dormantCount");
    dormantCount.textContent = state.dormantItems.length;
    renderHealthTable($("dormantBody"), state.dormantItems, false);

  } catch (err) {
    showError(err);
  }
}

function renderHealthTable(tbody, items, showDate) {
  tbody.innerHTML = "";
  const cols = showDate ? 5 : 4;
  if (!items.length) { tbody.appendChild(emptyRow(cols)); return; }
  for (const item of items) {
    const slug = item.memory_type || "";
    const row  = document.createElement("tr");
    const dateCell = showDate
      ? `<td class="col-date"><span class="cell-date">${relDate((item.memory || {}).last_recalled_at || item.updated_at)}</span></td>`
      : "";
    row.innerHTML = `
      <td class="col-text"><span class="cell-text">${esc(trunc(item.plain_text || item.short_summary || "", 200))}</span></td>
      <td class="col-strength">${strengthCell(item.memory)}</td>
      <td class="col-bucket">${bucketTag(slug)}</td>
      ${dateCell}
      <td class="col-actions">${rowActions(item)}</td>`;
    wireRowActions(row, item);
    tbody.appendChild(row);
  }
}

/* ── Memory add / edit modal ────────────────────────────────────── */
function openMemoryModal(item, defaultBucket) {
  // item = existing item for edit mode, null for add mode
  state.memoryEdit = item || null;

  // Populate bucket dropdown from known buckets
  memoryModalBucket.innerHTML = "";
  for (const b of state.buckets) {
    const opt = document.createElement("option");
    opt.value = b.memory_type;
    opt.textContent = b.name || b.memory_type;
    memoryModalBucket.appendChild(opt);
  }

  if (item) {
    memoryModalTitle.textContent = "Edit Memory";
    $("memoryModalSave").textContent = "Save Changes";
    memoryModalBucket.value = item.memory_type || item.bucket || "";
    memoryModalText.value = item.plain_text || "";
    memoryModalTitleField.value = item.title || "";
    // Don't allow changing bucket on edit (key is bucket-scoped)
    memoryModalBucket.disabled = true;
  } else {
    memoryModalTitle.textContent = "Add Memory";
    $("memoryModalSave").textContent = "Save Memory";
    memoryModalText.value = "";
    memoryModalTitleField.value = "";
    memoryModalBucket.disabled = false;
    if (defaultBucket) memoryModalBucket.value = defaultBucket;
  }

  memoryModalError.textContent = "";
  memoryModalError.classList.add("hidden");
  memoryModal.classList.remove("hidden");
  memoryModalText.focus();
}

function closeMemoryModal() {
  memoryModal.classList.add("hidden");
  state.memoryEdit = null;
}

async function saveMemory() {
  const text = memoryModalText.value.trim();
  if (!text) {
    memoryModalError.textContent = "Content is required.";
    memoryModalError.classList.remove("hidden");
    memoryModalText.focus();
    return;
  }
  const bucket = memoryModalBucket.value;
  const title  = memoryModalTitleField.value.trim() || undefined;
  const key    = state.memoryEdit?.key || undefined;

  const saveBtn = $("memoryModalSave");
  saveBtn.disabled = true;
  saveBtn.textContent = "Saving…";
  memoryModalError.classList.add("hidden");

  try {
    const method = key ? "PUT" : "POST";
    await api("/api/wallet/object", {
      method,
      body: JSON.stringify({ bucket, text, key, title }),
    });
    closeMemoryModal();
    await refreshCurrentView();
  } catch (err) {
    memoryModalError.textContent = err instanceof Error ? err.message : String(err);
    memoryModalError.classList.remove("hidden");
  } finally {
    saveBtn.disabled = false;
    saveBtn.textContent = state.memoryEdit ? "Save Changes" : "Save Memory";
  }
}

/* ── Delete confirm modal ───────────────────────────────────────── */
function openDeleteConfirm(item) {
  state.deleteTarget = item;
  deleteConfirmPreview.textContent = trunc(item.plain_text || item.short_summary || "This memory record", 160);
  deleteConfirmModal.classList.remove("hidden");
}

function closeDeleteConfirm() {
  deleteConfirmModal.classList.add("hidden");
  state.deleteTarget = null;
}

async function doDeleteMemory() {
  const item = state.deleteTarget;
  if (!item) return;
  const bucket = item.memory_type || item.bucket;
  const key    = item.key;
  if (!bucket || !key) { closeDeleteConfirm(); return; }

  const doBtn = $("deleteConfirmDo");
  doBtn.disabled = true;
  doBtn.textContent = "Forgetting…";

  try {
    await api(`/api/wallet/object?bucket=${enc(bucket)}&key=${enc(key)}`, { method: "DELETE" });
    closeDeleteConfirm();
    await refreshCurrentView();
  } catch (err) {
    alert(`Could not delete: ${err instanceof Error ? err.message : String(err)}`);
  } finally {
    doBtn.disabled = false;
    doBtn.textContent = "Forget";
  }
}

async function refreshCurrentView() {
  if (state.view === "all") {
    await loadAll();
  } else if (state.view === "bucket" && state.selectedBucket) {
    await loadBucket(state.selectedBucket);
  } else if (state.view === "app" && state.selectedApp) {
    await loadApp(state.selectedApp);
  }
}

/* ── Cedar permissions UI ───────────────────────────────────────── */
const ACTION_LABELS = {
  ListBucket:   { label: "List",   desc: "See items in bucket" },
  GetObject:    { label: "Read",   desc: "Open memory records" },
  PutObject:    { label: "Write",  desc: "Save new memories" },
  DeleteObject: { label: "Delete", desc: "Remove memories" },
};

function renderCedarPermissions(app) {
  cedarPermissions.innerHTML = "";

  // Group permissions by memory_type
  const perms = app.cedar_permissions || [];
  const byBucket = {};
  for (const p of perms) {
    if (!byBucket[p.memory_type]) byBucket[p.memory_type] = {};
    byBucket[p.memory_type][p.action] = p.allowed;
  }

  if (!Object.keys(byBucket).length) {
    cedarPermissions.innerHTML = `<p style="color:var(--muted);font-size:13.5px;">No permission data available.</p>`;
    return;
  }

  for (const [memType, actions] of Object.entries(byBucket)) {
    const slug   = memType;
    const label  = bucketLabel(memType);
    const row    = document.createElement("div");
    row.className = "perm-row";

    row.innerHTML = `
      <div class="perm-bucket-name">
        <span class="bucket-dot" data-bucket="${esc(knownBuckets.has(slug) ? slug : "default")}"></span>
        ${esc(label)}
      </div>
      <div class="perm-actions" id="perm-actions-${esc(slug)}"></div>`;

    cedarPermissions.appendChild(row);

    const actionsEl = row.querySelector(`#perm-actions-${CSS.escape(slug)}`);

    for (const [action, meta] of Object.entries(ACTION_LABELS)) {
      const allowed  = actions[action] ?? false;
      const actionEl = document.createElement("label");
      actionEl.className = "perm-action";

      const checkId = `perm-${slug}-${action}`;
      actionEl.innerHTML = `
        <span class="perm-action-toggle">
          <div class="toggle-wrap">
            <input id="${esc(checkId)}" type="checkbox" class="toggle-input" ${allowed ? "checked" : ""} />
            <span class="toggle-track"><span class="toggle-thumb"></span></span>
          </div>
        </span>
        <span class="perm-action-label">
          ${esc(meta.label)}
          <span class="perm-action-desc" style="display:block">${esc(meta.desc)}</span>
        </span>`;

      const checkbox = actionEl.querySelector("input");
      checkbox.addEventListener("change", () => {
        if (!state.pendingPermissions[slug]) state.pendingPermissions[slug] = { ...actions };
        state.pendingPermissions[slug][action] = checkbox.checked;
      });

      actionsEl.appendChild(actionEl);
    }
  }
}

async function saveAppChanges() {
  const app = state.selectedApp;
  if (!app) return;

  saveAppBtn.disabled = true;
  saveAppBtn.textContent = "Saving…";

  try {
    const body = {};

    if (state.pendingEnabled !== null) {
      body.enabled = state.pendingEnabled;
    }

    if (Object.keys(state.pendingPermissions).length > 0) {
      // Build full cedar_permissions object
      const perms = app.cedar_permissions || [];
      const byBucket = {};
      for (const p of perms) {
        if (!byBucket[p.memory_type]) byBucket[p.memory_type] = {};
        byBucket[p.memory_type][p.action] = p.allowed;
      }
      // Apply pending edits
      for (const [slug, actions] of Object.entries(state.pendingPermissions)) {
        byBucket[slug] = { ...(byBucket[slug] || {}), ...actions };
      }
      body.cedar_permissions = byBucket;
    }

    if (!Object.keys(body).length) {
      saveAppBtn.disabled = false;
      saveAppBtn.textContent = "Save changes";
      return;
    }

    const result = await api(`/api/wallet/apps/${enc(app.app_id)}`, {
      method: "PATCH",
      body: JSON.stringify(body),
    });

    state.pendingPermissions = {};
    state.pendingEnabled     = null;

    // Re-render with updated data
    if (result.app) {
      state.selectedApp = result.app;
      renderCedarPermissions(result.app);

      const enabled = result.app.enabled && !result.app.is_expired;
      const expired = result.app.is_expired;
      appStatusChip.className = `status-chip ${expired ? "expired" : enabled ? "enabled" : "disabled"}`;
      appStatusChip.textContent = expired ? "Expired" : enabled ? "Enabled" : "Disabled";
      appEnabledToggle.checked = Boolean(result.app.enabled);

      // Update sidebar dot
      const idx = state.apps.findIndex(a => a.app_id === app.app_id);
      if (idx >= 0) { state.apps[idx] = result.app; renderAppsNav(); }
    }
  } catch (err) {
    showError(err);
  } finally {
    saveAppBtn.disabled = false;
    saveAppBtn.textContent = "Save changes";
  }
}

/* ── Canvas sync ────────────────────────────────────────────────── */
async function syncCanvas() {
  canvasSyncBtn.disabled = true;
  const icon = $("canvasSyncIcon");
  icon.style.animation = "spin 1s linear infinite";
  canvasSyncMeta.textContent = "Syncing…";

  try {
    const result = await api("/api/integrations/canvas/sync", { method: "POST", body: JSON.stringify({}) });
    const sync = result.sync || {};
    const saved   = sync.saved   ?? 0;
    const skipped = sync.skipped ?? 0;
    const errors  = sync.errors  ?? 0;
    canvasSyncMeta.textContent = `Synced just now · ${saved} saved, ${skipped} skipped${errors ? `, ${errors} errors` : ""}`;

    // Reload app memories to show new data
    const app = state.selectedApp;
    if (app) {
      skeleton(appMemoriesBody, 3, false);
      const memPayload = await api(`/api/wallet/apps/${enc(app.app_id)}/memories?limit=40`);
      state.appItems = memPayload.items || [];
      renderAppMemoryTable(state.appItems);
    }
    // Refresh sidebar counts and bucket nav
    const [overview] = await Promise.all([api("/api/wallet/overview")]);
    state.buckets = Array.isArray(overview.buckets) ? overview.buckets : [];
    navAllCount.textContent = overview.total_objects ?? "";
    renderBucketNav();
    renderBucketFilterOptions();
  } catch (err) {
    canvasSyncMeta.textContent = `Sync failed: ${err instanceof Error ? err.message : String(err)}`;
  } finally {
    icon.style.animation = "";
    canvasSyncBtn.disabled = false;
  }
}

/* ── Sidebar renders ────────────────────────────────────────────── */
function renderBucketNav() {
  bucketNav.innerHTML = "";
  for (const b of state.buckets) {
    const slug    = b.memory_type;
    const isActive = state.view === "bucket" && state.selectedBucket?.memory_type === slug;
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = `bucket-nav-item${isActive ? " active" : ""}`;
    btn.innerHTML = `
      <span class="bucket-dot" data-bucket="${esc(knownBuckets.has(slug) ? slug : "default")}"></span>
      <span class="bucket-nav-label">${esc(b.name || slug)}</span>
      <span class="nav-badge">${b.item_count ?? 0}</span>`;
    btn.addEventListener("click", () => switchView("bucket", b));
    bucketNav.appendChild(btn);
  }
}

function renderAppsNav() {
  appsNav.innerHTML = "";
  if (!state.apps.length) {
    appsNav.innerHTML = `<p style="padding:4px 10px;font-size:12.5px;color:var(--muted-2)">No connected apps</p>`;
    return;
  }
  for (const app of state.apps) {
    const isActive  = state.view === "app" && state.selectedApp?.app_id === app.app_id;
    const isEnabled = app.enabled && !app.is_expired;
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = `app-nav-item${isActive ? " active" : ""}`;
    btn.innerHTML = `
      <span class="app-nav-dot${isEnabled ? "" : " disabled"}"></span>
      <span class="app-nav-label">${esc(app.app_name || app.app_id)}</span>`;
    btn.addEventListener("click", () => switchView("app", app));
    appsNav.appendChild(btn);
  }
}

function renderBucketFilterOptions() {
  const prev = bucketFilter.value;
  bucketFilter.innerHTML = `<option value="">All buckets</option>`;
  for (const b of state.buckets) {
    const opt = document.createElement("option");
    opt.value = b.memory_type;
    opt.textContent = b.name || b.memory_type;
    bucketFilter.appendChild(opt);
  }
  if (state.buckets.some(b => b.memory_type === prev)) bucketFilter.value = prev;
}

/* ── Create bucket ──────────────────────────────────────────────── */
function openModal() {
  newBucketName.value = "";
  newBucketSlug.value = "";
  newBucketDescEl.value = "";
  newBucketModal.classList.remove("hidden");
  setTimeout(() => newBucketName.focus(), 50);
}

function closeModal() { newBucketModal.classList.add("hidden"); }

async function createBucket() {
  const name = newBucketName.value.trim();
  if (!name) { newBucketName.focus(); return; }

  createBucketBtn.disabled = true;
  createBucketBtn.textContent = "Creating…";
  try {
    await api("/api/wallet/buckets", {
      method: "POST",
      body: JSON.stringify({
        name,
        slug: newBucketSlug.value.trim() || undefined,
        description: newBucketDescEl.value.trim() || undefined,
      }),
    });
    closeModal();
    await refreshAll();
  } catch (err) {
    showError(err);
  } finally {
    createBucketBtn.disabled = false;
    createBucketBtn.textContent = "Create Bucket";
  }
}

/* ── Export modal ────────────────────────────────────────────────── */
let _exportScope = "all";  // "all" | "bucket"

function openExportModal(scope) {
  _exportScope = scope;
  exportModal.classList.remove("hidden");

  // Reset format to JSON
  document.querySelector('input[name="exportFmt"][value="json"]').checked = true;
  exportFmtExt.textContent = ".json";

  // Default filename
  const defaultName = scope === "bucket"
    ? (state.selectedBucket?.memory_type || "bucket")
    : "memory-export";
  exportFilename.value = defaultName;

  // Build bucket checkboxes
  exportBucketList.innerHTML = "";
  const bucketSection = $("exportBucketSection");

  if (scope === "bucket") {
    // Bucket view: only this bucket, no selection needed
    bucketSection.style.display = "none";
  } else {
    bucketSection.style.display = "";

    // "All buckets" master chip
    const allChip = _bucketChip("All buckets", null);
    allChip.addEventListener("click", () => {
      const nowChecked = !allChip.classList.contains("checked");
      allChip.classList.toggle("checked", nowChecked);
      exportBucketList.querySelectorAll(".export-bucket-chip[data-bucket]").forEach(c =>
        c.classList.toggle("checked", nowChecked)
      );
    });
    exportBucketList.appendChild(allChip);

    for (const b of state.buckets) {
      const chip = _bucketChip(b.name || b.memory_type, b.memory_type);
      chip.addEventListener("click", () => {
        chip.classList.toggle("checked");
        const total   = exportBucketList.querySelectorAll(".export-bucket-chip[data-bucket]").length;
        const checked = exportBucketList.querySelectorAll(".export-bucket-chip[data-bucket].checked").length;
        allChip.classList.toggle("checked", checked === total);
      });
      exportBucketList.appendChild(chip);
    }

    // Start with everything checked
    allChip.classList.add("checked");
    exportBucketList.querySelectorAll(".export-bucket-chip[data-bucket]").forEach(c => c.classList.add("checked"));
  }

  setTimeout(() => exportFilename.focus(), 50);
}

function _bucketChip(label, bucketSlug) {
  const chip = document.createElement("div");
  chip.className = "export-bucket-chip";
  if (bucketSlug) chip.dataset.bucket = bucketSlug;
  const color = bucketSlug ? (BUCKET_COLORS[bucketSlug] || "#9ca3af") : "#8C1D40";
  chip.innerHTML = `<span class="export-bucket-chip-dot" style="background:${color}"></span>${esc(label)}`;
  chip.style.cursor = "pointer";
  return chip;
}

function closeExportModal() {
  exportModal.classList.add("hidden");
}

function runExport() {
  const fmt      = document.querySelector('input[name="exportFmt"]:checked')?.value || "json";
  const filename = exportFilename.value.trim() || "memory-export";

  let items;
  if (_exportScope === "bucket") {
    items = state.bucketItems;
  } else {
    // Collect selected buckets
    const chips = [...exportBucketList.querySelectorAll(".export-bucket-chip[data-bucket]")];
    const selected = chips.filter(c => c.classList.contains("checked")).map(c => c.dataset.bucket);
    const allSelected = selected.length === chips.length;
    items = allSelected
      ? state.allItems
      : state.allItems.filter(i => selected.includes(i.memory_type || i.bucket || ""));
  }

  closeExportModal();

  let content, mime, ext;
  if (fmt === "csv") {
    const cols = ["plain_text", "memory_type", "changed_by", "updated_at", "entry_id"];
    const header = cols.join(",");
    const rows = items.map(item =>
      cols.map(c => `"${String(item[c] ?? "").replace(/"/g, '""')}"`).join(",")
    );
    content = [header, ...rows].join("\n");
    mime = "text/csv"; ext = "csv";
  } else {
    content = JSON.stringify(items, null, 2);
    mime = "application/json"; ext = "json";
  }

  const safe = filename.replace(/[^a-zA-Z0-9_\-]/g, "_") || "export";
  const blob = new Blob([content], { type: mime });
  const url  = URL.createObjectURL(blob);
  const a    = document.createElement("a");
  a.href = url; a.download = `${safe}.${ext}`; a.click();
  URL.revokeObjectURL(url);
}

/* ── Access log ─────────────────────────────────────────────────── */
async function loadAppAccessLog(appId) {
  accessLogBody.innerHTML = `<tr><td colspan="4"><span class="skeleton" style="width:240px"></span></td></tr>`;
  try {
    const payload = await api(`/api/wallet/apps/${enc(appId)}/access-log?limit=50`);
    const entries = payload.entries || [];
    accessLogBody.innerHTML = "";
    if (!entries.length) {
      accessLogBody.appendChild(emptyRow(4));
      return;
    }
    for (const e of entries) {
      const row = document.createElement("tr");
      row.innerHTML = `
        <td class="col-date"><span class="cell-date">${relDate(e.logged_at)}</span></td>
        <td>${actionTag(e.action)}</td>
        <td>${e.bucket_slug ? bucketTag(e.bucket_slug) : '<span style="color:var(--muted-2)">—</span>'}</td>
        <td style="font-size:12.5px;color:var(--muted)">${esc(e.details || '—')}</td>`;
      accessLogBody.appendChild(row);
    }
  } catch (err) {
    accessLogBody.innerHTML = `<tr><td colspan="4" style="color:var(--muted);font-size:13px;padding:16px">Could not load access log.</td></tr>`;
  }
}

function actionTag(action) {
  const map = {
    write:         { label: "Write",  cls: "action-write" },
    read:          { label: "Read",   cls: "action-read" },
    list_memories: { label: "List",   cls: "action-list" },
    sync:          { label: "Sync",   cls: "action-sync" },
    delete:        { label: "Delete", cls: "action-delete" },
  };
  const m = map[action] || { label: action, cls: "action-read" };
  return `<span class="action-tag ${m.cls}">${esc(m.label)}</span>`;
}

/* ── Memory strength cell ───────────────────────────────────────── */
function strengthCell(mem) {
  if (!mem) return `<span class="strength-bar-wrap"><span class="strength-bar-track"><span class="strength-bar-fill strength-strong" style="width:100%"></span></span></span>`;
  const s     = mem.effective_strength ?? 1.0;
  const label = mem.strength_label || "strong";
  const state_label = mem.consolidation_state || "long_term";
  const pct   = Math.round(s * 100);
  const dormIn = mem.days_until_dormant;
  const title  = `${pct}% strength · ${state_label.replace("_"," ")}${dormIn != null ? ` · forgotten in ~${Math.round(dormIn)}d` : ""}`;
  return `<div class="strength-bar-wrap" title="${esc(title)}">
    <span class="strength-bar-track">
      <span class="strength-bar-fill ${esc(mem.strength_color || "strength-strong")}" style="width:${pct}%"></span>
    </span>
    <span class="strength-label ${esc(label)}">${pct}%</span>
  </div>`;
}

/* ── Helpers ────────────────────────────────────────────────────── */
async function api(path, opts = {}) {
  const res  = await fetch(path, { headers: { "Content-Type": "application/json" }, ...opts });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(data.error || `Request failed (${res.status})`);
  return data;
}

function skeleton(tbody, count, includeBucket) {
  tbody.innerHTML = "";
  const cols = includeBucket ? 4 : 3;
  for (let i = 0; i < count; i++) {
    const row = document.createElement("tr");
    row.innerHTML = Array.from({ length: cols }, (_, j) => {
      const w = j === 0 ? "65%" : j === cols - 1 ? "60px" : "80px";
      return `<td><span class="skeleton" style="width:${w}"></span></td>`;
    }).join("");
    tbody.appendChild(row);
  }
}

function emptyRow(cols) {
  const row = document.createElement("tr");
  row.className = "empty-row";
  row.innerHTML = `<td colspan="${cols}"><div class="empty-state">
    <div class="empty-state-icon">
      <svg width="18" height="18" viewBox="0 0 18 18" fill="none">
        <rect x="2" y="2" width="14" height="14" rx="3" stroke="#9ca3af" stroke-width="1.4"/>
        <path d="M6 9h6M9 6v6" stroke="#9ca3af" stroke-width="1.4" stroke-linecap="round"/>
      </svg>
    </div>
    <p>No memories found</p>
  </div></td>`;
  return row;
}

const BUCKET_COLORS = {
  profile:        "#8C1D40",
  goals:          "#d4a017",
  progress:       "#3b82f6",
  performance:    "#10b981",
  knowledge_gaps: "#ef4444",
  mastery:        "#22c55e",
  preferences:    "#f97316",
  schedule:       "#06b6d4",
};
const BUCKET_LABELS = {
  profile:        "Learner Profile",
  goals:          "Learning Goals",
  progress:       "Learning Progress",
  performance:    "Performance History",
  knowledge_gaps: "Knowledge Gaps",
  mastery:        "Mastery Levels",
  preferences:    "Preferences",
  schedule:       "Schedule & Deadlines",
};
const knownBuckets = new Set(Object.keys(BUCKET_COLORS));

function bucketColor(slug) { return BUCKET_COLORS[slug] || "#9ca3af"; }
function bucketLabel(slug) { return BUCKET_LABELS[slug] || slug.replace(/_/g, " ").replace(/\b\w/g, c => c.toUpperCase()); }

function bucketTag(slug) {
  const key = knownBuckets.has(slug) ? slug : "default";
  return `<span class="bucket-tag" data-bucket="${esc(key)}"><span class="bucket-tag-dot"></span>${esc(slug || "unknown")}</span>`;
}

function updatedBy(changedBy) {
  const raw   = changedBy || "manual";
  const isApp = raw !== "manual" && raw !== "user";
  return `<span class="cell-by"><span class="cell-by-dot ${isApp ? "app" : "manual"}"></span>${esc(raw)}</span>`;
}

function syncClear(input, btn) {
  btn.classList.toggle("hidden", !input.value.trim());
}


function relDate(value) {
  if (!value) return "—";
  const d = new Date(value);
  if (isNaN(d)) return String(value);
  const diff  = Date.now() - d.getTime();
  const secs  = Math.floor(diff / 1000);
  const mins  = Math.floor(secs / 60);
  const hours = Math.floor(mins / 60);
  const days  = Math.floor(hours / 24);
  if (secs < 60)  return "just now";
  if (mins < 60)  return `${mins}m ago`;
  if (hours < 24) return `${hours}h ago`;
  if (days === 1) return "yesterday";
  if (days < 7)   return `${days}d ago`;
  return d.toLocaleDateString(undefined, { month: "short", day: "numeric", year: d.getFullYear() !== new Date().getFullYear() ? "numeric" : undefined });
}

function trunc(str, max) {
  const s = String(str || "");
  return s.length <= max ? s : s.slice(0, max - 1).trimEnd() + "…";
}

function esc(str) {
  return String(str ?? "").replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;").replace(/"/g, "&quot;");
}

function enc(str) { return encodeURIComponent(str); }

function showError(err) {
  console.error(err);
  alert(err instanceof Error ? err.message : String(err));
}

/* ── Start ──────────────────────────────────────────────────────── */
boot();
