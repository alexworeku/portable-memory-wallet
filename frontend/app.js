/* ── State ──────────────────────────────────────────────────────── */
const state = {
  view: "health",
  domains: [],
  apps: [],
  selectedDomain: null,
  selectedApp: null,
  selectedState: null,
  stateItems: [],
  domainItems: [],
  appItems: [],
  atRiskItems: [],
  dormantItems: [],
  healthData: null,
  memoryEdit: null,
  deleteTarget: null,
  pendingPermissions: {},
  pendingEnabled: null,
};

/* ── DOM refs ───────────────────────────────────────────────────── */
const $ = (id) => document.getElementById(id);

/* ── Boot ───────────────────────────────────────────────────────── */
async function boot() {
  bindEvents();
  await refreshAll();
}

function bindEvents() {
  $("navHealth").addEventListener("click", () => switchView("health"));

  // By-state nav buttons
  ["navLongTerm","navShortTerm","navWorking","navDormant"].forEach(id => {
    $(id).addEventListener("click", () => {
      const btn = $(id);
      switchView("state", btn.dataset.state);
    });
  });

  // State view controls
  $("stateSearchInput").addEventListener("input", () => {
    syncClear($("stateSearchInput"), $("stateSearchClear"));
    debounce("stateSearch", runStateSearch);
  });
  $("stateSearchClear").addEventListener("click", () => {
    $("stateSearchInput").value = "";
    syncClear($("stateSearchInput"), $("stateSearchClear"));
    renderStateTable(state.stateItems);
  });
  $("stateDomainFilter").addEventListener("change", () => renderStateTable(filterStateItems()));

  // Domain view controls
  $("domainBreadcrumbBack").addEventListener("click", () => switchView("health"));
  $("domainSearchInput").addEventListener("input", () => {
    syncClear($("domainSearchInput"), $("domainSearchClear"));
    debounce("domainSearch", runDomainSearch);
  });
  $("domainSearchClear").addEventListener("click", () => {
    $("domainSearchInput").value = "";
    syncClear($("domainSearchInput"), $("domainSearchClear"));
    renderDomainTable(state.domainItems);
  });

  // App view
  $("appBreadcrumbBack").addEventListener("click", () => switchView("health"));
  $("appEnabledToggle").addEventListener("change", () => { state.pendingEnabled = $("appEnabledToggle").checked; });
  $("saveAppBtn").addEventListener("click", saveAppChanges);
  $("appMemorySearch").addEventListener("input", () => {
    syncClear($("appMemorySearch"), $("appMemorySearchClear"));
    debounce("appSearch", runAppMemorySearch);
  });
  $("appMemorySearchClear").addEventListener("click", () => {
    $("appMemorySearch").value = "";
    syncClear($("appMemorySearch"), $("appMemorySearchClear"));
    renderAppMemoryTable(state.appItems);
  });

  // Add memory buttons
  $("newMemoryBtn").addEventListener("click", () => openMemoryModal(null, null));
  $("addMemoryStateBtn").addEventListener("click", () => openMemoryModal(null, null));
  $("addMemoryDomainBtn").addEventListener("click", () => openMemoryModal(null, state.selectedDomain?.memory_type || null));

  // Memory modal
  $("memoryModalClose").addEventListener("click", closeMemoryModal);
  $("memoryModalCancel").addEventListener("click", closeMemoryModal);
  $("memoryModalSave").addEventListener("click", saveMemory);
  $("memoryModal").addEventListener("click", (e) => { if (e.target === $("memoryModal")) closeMemoryModal(); });

  // Delete confirm modal
  $("deleteConfirmClose").addEventListener("click", closeDeleteConfirm);
  $("deleteConfirmCancel").addEventListener("click", closeDeleteConfirm);
  $("deleteConfirmDo").addEventListener("click", doDeleteMemory);
  $("deleteConfirmModal").addEventListener("click", (e) => { if (e.target === $("deleteConfirmModal")) closeDeleteConfirm(); });

  // Health view
  $("refreshHealthBtn").addEventListener("click", loadHealthView);

  // App collapsibles
  $("accessLogToggleBtn").addEventListener("click", () => {
    const btn = $("accessLogToggleBtn");
    const body = $("accessLogCollapsible");
    const expanded = btn.getAttribute("aria-expanded") === "true";
    btn.setAttribute("aria-expanded", String(!expanded));
    body.classList.toggle("hidden", expanded);
    if (!expanded && state.selectedApp) loadAppAccessLog(state.selectedApp.app_id);
  });
  $("cedarToggleBtn").addEventListener("click", () => {
    const btn = $("cedarToggleBtn");
    const expanded = btn.getAttribute("aria-expanded") === "true";
    btn.setAttribute("aria-expanded", String(!expanded));
    $("cedarCollapsible").classList.toggle("hidden", expanded);
  });

  // Canvas sync
  $("canvasSyncBtn").addEventListener("click", syncCanvas);

  // Escape key
  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape") { closeMemoryModal(); closeDeleteConfirm(); }
  });
}

/* ── Debounce ───────────────────────────────────────────────────── */
const _timers = {};
function debounce(key, fn, ms = 300) {
  clearTimeout(_timers[key]);
  _timers[key] = setTimeout(fn, ms);
}

/* ── View switching ─────────────────────────────────────────────── */
function switchView(view, payload = null) {
  state.view = view;
  $("viewHealth").classList.toggle("hidden", view !== "health");
  $("viewState").classList.toggle("hidden", view !== "state");
  $("viewDomain").classList.toggle("hidden", view !== "domain");
  $("viewApp").classList.toggle("hidden", view !== "app");

  $("navHealth").classList.toggle("active", view === "health");
  ["navLongTerm","navShortTerm","navWorking","navDormant"].forEach(id => {
    const btn = $(id);
    btn.classList.toggle("active", view === "state" && btn.dataset.state === payload);
  });

  renderDomainNav();
  renderAppsNav();

  if (view === "health") {
    loadHealthView();
  } else if (view === "state") {
    state.selectedState = payload;
    loadStateView(payload);
  } else if (view === "domain") {
    state.selectedDomain = payload;
    loadDomainView(payload);
  } else if (view === "app") {
    state.selectedApp = payload;
    loadAppView(payload);
  }
}

/* ── Initial refresh ────────────────────────────────────────────── */
async function refreshAll() {
  const [overview, appsPayload] = await Promise.all([
    api("/api/wallet/overview"),
    api("/api/wallet/apps"),
  ]);
  state.domains = Array.isArray(overview.buckets) ? overview.buckets : [];
  state.apps = Array.isArray(appsPayload.apps) ? appsPayload.apps : [];
  renderDomainNav();
  renderAppsNav();
  await loadHealthView();
}

/* ── Health View ────────────────────────────────────────────────── */
async function loadHealthView() {
  try {
    const [health, atRisk, dormant] = await Promise.all([
      api("/api/wallet/memory/health"),
      api("/api/wallet/memory/at-risk?limit=30"),
      api("/api/wallet/memory/dormant?limit=30"),
    ]);

    state.healthData = health;
    state.atRiskItems = atRisk.items || [];
    state.dormantItems = dormant.items || [];

    const overall = health.overall || {};
    const score = overall.overall_score ?? 0;
    const total = overall.total ?? 0;

    // Update sidebar badges
    const alertCount = (overall.at_risk ?? 0) + (overall.dormant ?? 0);
    $("navHealthBadge").textContent = alertCount;
    $("navHealthBadge").classList.toggle("hidden", alertCount === 0);

    // State counts in sidebar
    const longTerm  = overall.long_term  ?? 0;
    const shortTerm = overall.short_term ?? 0;
    const working   = overall.working    ?? 0;
    const dormantN  = overall.dormant    ?? 0;
    $("countLongTerm").textContent  = longTerm;
    $("countShortTerm").textContent = shortTerm;
    $("countWorking").textContent   = working;
    $("countDormant").textContent   = dormantN || "";
    $("countDormant").classList.toggle("hidden", dormantN === 0);
    $("navDormant").querySelector(".nav-badge").classList.toggle("hidden", dormantN === 0);

    // Ring
    const circumference = 201;
    const offset = circumference - (score / 100) * circumference;
    const arc = $("healthRingArc");
    arc.style.strokeDashoffset = offset;
    arc.style.stroke = score >= 75 ? "var(--green)" : score >= 45 ? "var(--gold)" : "var(--red)";
    $("healthRingLabel").textContent = `${Math.round(score)}%`;
    $("healthScoreChip").textContent = `${Math.round(score)}% health`;

    // Stats
    $("hs-total").textContent    = total;
    $("hs-strong").textContent   = overall.strong   ?? 0;
    $("hs-moderate").textContent = overall.moderate ?? 0;
    $("hs-fading").textContent   = overall.fading   ?? 0;
    $("hs-weak").textContent     = overall.weak     ?? 0;
    $("hs-dormant").textContent  = overall.dormant  ?? 0;

    // State summary chips
    renderStateSummary(overall);

    // Domain health bars
    const barsEl = $("domainHealthBars");
    barsEl.innerHTML = "";
    const buckets = health.buckets || [];
    for (const b of buckets) {
      const s = b.overall_score ?? 0;
      const color = s >= 75 ? "var(--green)" : s >= 45 ? "var(--gold)" : "var(--red)";
      const row = document.createElement("div");
      row.className = "dhb-row";
      row.innerHTML = `
        <div class="dhb-label">
          <span class="bucket-dot" data-bucket="${esc(knownDomains.has(b.bucket) ? b.bucket : "default")}"></span>
          <span class="dhb-name">${esc(b.bucket_name || b.bucket)}</span>
          <span class="dhb-score" style="color:${color}">${Math.round(s)}%</span>
          <span class="dhb-counts">${b.strong ?? 0} strong · ${(b.fading ?? 0) + (b.weak ?? 0)} fading · ${b.dormant ?? 0} dormant</span>
        </div>
        <div class="dhb-track"><div class="dhb-fill" style="width:${s}%;background:${color}"></div></div>`;
      row.style.cursor = "pointer";
      const domainData = state.domains.find(d => d.memory_type === b.bucket);
      if (domainData) row.addEventListener("click", () => switchView("domain", domainData));
      barsEl.appendChild(row);
    }

    // At-risk table
    $("atRiskCount").textContent = state.atRiskItems.length;
    renderHealthTable($("atRiskBody"), state.atRiskItems, true);

    // Dormant table
    $("dormantCount").textContent = state.dormantItems.length;
    renderHealthTable($("dormantBody"), state.dormantItems, false);

  } catch (err) {
    showError(err);
  }
}

function renderStateSummary(overall) {
  const el = $("stateSummary");
  el.innerHTML = "";
  const states = [
    { key: "long_term",  label: "Long-term",  cls: "chip-long",    nav: "long_term" },
    { key: "short_term", label: "Short-term", cls: "chip-short",   nav: "short_term" },
    { key: "working",    label: "Working",    cls: "chip-working", nav: "working" },
    { key: "dormant",    label: "Dormant",    cls: "chip-dormant", nav: "dormant" },
  ];
  for (const s of states) {
    const count = overall[s.key] ?? 0;
    const chip = document.createElement("button");
    chip.type = "button";
    chip.className = `state-chip ${s.cls}`;
    chip.innerHTML = `<span class="sc-count">${count}</span><span class="sc-label">${s.label}</span>`;
    chip.addEventListener("click", () => switchView("state", s.nav));
    el.appendChild(chip);
  }
}

function renderHealthTable(tbody, items, showDate) {
  tbody.innerHTML = "";
  const cols = showDate ? 5 : 4;
  if (!items.length) { tbody.appendChild(emptyRow(cols)); return; }
  for (const item of items) {
    const slug = item.memory_type || "";
    const row = document.createElement("tr");
    const dateCell = showDate
      ? `<td class="col-date"><span class="cell-date">${relDate((item.memory || {}).last_recalled_at || item.updated_at)}</span></td>`
      : "";
    row.innerHTML = `
      <td class="col-text"><span class="cell-text">${esc(trunc(item.plain_text || item.short_summary || "", 200))}</span></td>
      <td class="col-strength">${strengthCell(item.memory)}</td>
      <td class="col-bucket">${domainTag(slug)}</td>
      ${dateCell}
      <td class="col-actions">${rowActions(item)}</td>`;
    wireRowActions(row, item);
    tbody.appendChild(row);
  }
}

/* ── State View ─────────────────────────────────────────────────── */
const STATE_META = {
  long_term:  { label: "Long-term Memory",  sub: "Well-consolidated memories with high durability.", color: "var(--green)" },
  short_term: { label: "Short-term Memory", sub: "Recalled a few times — still consolidating.", color: "#84cc16" },
  working:    { label: "Working Memory",    sub: "Just encoded in the past 24 hours — fragile.", color: "var(--gold)" },
  dormant:    { label: "Dormant Memory",    sub: "Effectively forgotten — recall to reactivate.", color: "var(--red)" },
};

async function loadStateView(stateKey) {
  const meta = STATE_META[stateKey] || { label: stateKey, sub: "", color: "var(--muted)" };
  const icon = $("stateIcon");
  icon.style.background = meta.color;
  icon.style.width = "12px";
  icon.style.height = "12px";
  icon.style.borderRadius = "50%";
  icon.style.display = "inline-block";
  icon.style.flexShrink = "0";
  $("stateTitle").textContent = meta.label;
  $("stateSubtitle").textContent = meta.sub;
  $("stateCount").textContent = "";
  $("stateSearchInput").value = "";

  // Populate domain filter
  const sf = $("stateDomainFilter");
  sf.innerHTML = `<option value="">All domains</option>`;
  for (const d of state.domains) {
    const opt = document.createElement("option");
    opt.value = d.memory_type;
    opt.textContent = d.name || d.memory_type;
    sf.appendChild(opt);
  }

  skeleton($("stateBody"), 5, true);
  try {
    const payload = await api(`/api/wallet/memory/state?state=${enc(stateKey)}&limit=100`);
    state.stateItems = payload.items || [];
    $("stateCount").textContent = state.stateItems.length;
    renderStateTable(state.stateItems);
  } catch (err) {
    showError(err);
  }
}

function filterStateItems() {
  const domain = $("stateDomainFilter").value;
  if (!domain) return state.stateItems;
  return state.stateItems.filter(i => i.memory_type === domain);
}

function runStateSearch() {
  const q = $("stateSearchInput").value.trim().toLowerCase();
  if (!q) { renderStateTable(filterStateItems()); return; }
  const base = filterStateItems();
  renderStateTable(base.filter(i => {
    const hay = `${i.plain_text || ""} ${i.title || ""}`.toLowerCase();
    return hay.includes(q);
  }));
}

function renderStateTable(items) {
  const tbody = $("stateBody");
  tbody.innerHTML = "";
  if (!items.length) { tbody.appendChild(emptyRow(5)); return; }
  for (const item of items) {
    const slug = item.memory_type || "";
    const row = document.createElement("tr");
    row.innerHTML = `
      <td class="col-text"><span class="cell-text">${esc(trunc(item.plain_text || item.short_summary || "", 220))}</span></td>
      <td class="col-strength">${strengthCell(item.memory)}</td>
      <td class="col-bucket">${domainTag(slug)}</td>
      <td class="col-date"><span class="cell-date">${relDate((item.memory || {}).last_recalled_at || item.updated_at)}</span></td>
      <td class="col-actions">${rowActions(item)}</td>`;
    wireRowActions(row, item);
    tbody.appendChild(row);
  }
}

/* ── Domain View ────────────────────────────────────────────────── */
async function loadDomainView(domain) {
  const slug = domain.memory_type;
  $("domainBreadcrumbName").textContent = domain.name || slug;
  $("domainDetailName").textContent = domain.name || slug;
  $("domainDetailDesc").textContent = domain.description || "";
  $("domainDetailIcon").style.background = domainColor(slug);
  $("domainDetailCount").textContent = "";
  $("domainHealthScore").textContent = "";
  $("domainSearchInput").value = "";
  syncClear($("domainSearchInput"), $("domainSearchClear"));

  // Mini health bar
  const miniHealth = $("domainMiniHealth");
  miniHealth.innerHTML = "";
  if (state.healthData) {
    const bh = (state.healthData.buckets || []).find(b => b.bucket === slug);
    if (bh) {
      const s = bh.overall_score ?? 0;
      const color = s >= 75 ? "var(--green)" : s >= 45 ? "var(--gold)" : "var(--red)";
      $("domainHealthScore").textContent = `${Math.round(s)}% health`;
      $("domainHealthScore").style.color = color;
      miniHealth.innerHTML = `
        <div class="domain-mini-stats">
          <span class="dms-item"><span class="hs-dot hs-strong"></span> ${bh.strong ?? 0} strong</span>
          <span class="dms-item"><span class="hs-dot hs-fading"></span> ${(bh.fading ?? 0) + (bh.weak ?? 0)} fading</span>
          <span class="dms-item"><span class="hs-dot hs-dormant"></span> ${bh.dormant ?? 0} dormant</span>
          <span class="dms-item" style="color:var(--muted)">avg ${bh.avg_recall_count ?? 0} recalls</span>
        </div>`;
    }
  }

  skeleton($("domainBody"), 5, false);
  try {
    const payload = await api(`/api/wallet/latest?bucket=${enc(slug)}&limit=100`);
    state.domainItems = payload.items || [];
    $("domainDetailCount").textContent = state.domainItems.length;
    renderDomainTable(state.domainItems);
  } catch (err) {
    showError(err);
  }
}

function runDomainSearch() {
  const q = $("domainSearchInput").value.trim().toLowerCase();
  if (!q) { renderDomainTable(state.domainItems); return; }
  renderDomainTable(state.domainItems.filter(i => {
    const hay = `${i.plain_text || ""} ${i.title || ""}`.toLowerCase();
    return hay.includes(q);
  }));
}

function renderDomainTable(items) {
  const tbody = $("domainBody");
  tbody.innerHTML = "";
  if (!items.length) { tbody.appendChild(emptyRow(5)); return; }
  for (const item of items) {
    const mem = item.memory || {};
    const stateLabel = mem.consolidation_state ? stateBadge(mem.consolidation_state) : "";
    const row = document.createElement("tr");
    row.innerHTML = `
      <td class="col-text"><span class="cell-text">${esc(trunc(item.plain_text || item.short_summary || "", 220))}</span></td>
      <td class="col-strength">${strengthCell(mem)}</td>
      <td class="col-state">${stateLabel}</td>
      <td class="col-date"><span class="cell-date">${relDate(mem.last_recalled_at || item.updated_at)}</span></td>
      <td class="col-actions">${rowActions(item)}</td>`;
    wireRowActions(row, item);
    tbody.appendChild(row);
  }
}

/* ── App View ───────────────────────────────────────────────────── */
async function loadAppView(appData) {
  const payload = await api(`/api/wallet/apps/${enc(appData.app_id)}`);
  const app = payload.app || appData;
  state.selectedApp = app;
  state.pendingPermissions = {};
  state.pendingEnabled = null;

  $("appBreadcrumbName").textContent = app.app_name || app.app_id;
  $("appDetailName").textContent = app.app_name || app.app_id;
  $("appDetailMeta").textContent = app.connected_on ? `Connected ${relDate(app.connected_on)}` : "Connected app";

  const initials = (app.app_name || "?").split(/\s+/).map(w => w[0]).join("").slice(0, 2).toUpperCase();
  $("appAvatar").textContent = initials;

  const expired = app.is_expired;
  const enabled = app.enabled && !expired;
  $("appStatusChip").className = `status-chip ${expired ? "expired" : enabled ? "enabled" : "disabled"}`;
  $("appStatusChip").textContent = expired ? "Expired" : enabled ? "Enabled" : "Disabled";
  $("appEnabledToggle").checked = Boolean(app.enabled);

  $("appMemorySearch").value = "";
  syncClear($("appMemorySearch"), $("appMemorySearchClear"));
  skeleton($("appMemoriesBody"), 3, true);

  const memPayload = await api(`/api/wallet/apps/${enc(app.app_id)}/memories?limit=40`);
  state.appItems = memPayload.items || [];
  renderAppMemoryTable(state.appItems);

  const isCanvas = app.app_id === "canvas-lms";
  $("canvasSyncSection").classList.toggle("hidden", !isCanvas);
  if (isCanvas) {
    $("canvasSyncMeta").textContent = app.last_memory_access_at
      ? `Last synced ${relDate(app.last_memory_access_at)}`
      : "Never synced";
  }

  $("accessLogToggleBtn").setAttribute("aria-expanded", "false");
  $("accessLogCollapsible").classList.add("hidden");
  $("accessLogBody").innerHTML = "";
  $("cedarToggleBtn").setAttribute("aria-expanded", "false");
  $("cedarCollapsible").classList.add("hidden");
  renderCedarPermissions(app);
}

async function runAppMemorySearch() {
  const query = $("appMemorySearch").value.trim();
  if (!query) { renderAppMemoryTable(state.appItems); return; }
  const appId = state.selectedApp?.app_id;
  if (!appId) return;
  skeleton($("appMemoriesBody"), 3, true);
  const result = await api(`/api/wallet/apps/${enc(appId)}/memories?limit=40&query=${enc(query)}`);
  renderAppMemoryTable(result.items || []);
}

function renderAppMemoryTable(items) {
  const tbody = $("appMemoriesBody");
  tbody.innerHTML = "";
  if (!items.length) { tbody.appendChild(emptyRow(5)); return; }
  for (const item of items) {
    const slug = item.memory_type || "";
    const row = document.createElement("tr");
    row.innerHTML = `
      <td class="col-text"><span class="cell-text">${esc(trunc(item.plain_text || item.short_summary || "", 200))}</span></td>
      <td class="col-strength">${strengthCell(item.memory)}</td>
      <td class="col-bucket">${domainTag(slug)}</td>
      <td class="col-date"><span class="cell-date">${relDate(item.updated_at)}</span></td>
      <td class="col-actions">${rowActions(item)}</td>`;
    wireRowActions(row, item);
    tbody.appendChild(row);
  }
}

/* ── Row actions ────────────────────────────────────────────────── */
function rowActions(item) {
  const mem = item?.memory || {};
  const needsRecall = mem.strength_label === "fading" || mem.strength_label === "weak"
    || mem.consolidation_state === "dormant";
  return `<div class="row-actions">
    ${needsRecall ? `<button class="btn-row btn-row-recall" title="Recall to strengthen" type="button">
      <svg width="14" height="14" viewBox="0 0 14 14" fill="none">
        <path d="M11.5 2.5A5 5 0 1 0 12 6" stroke="currentColor" stroke-width="1.4" stroke-linecap="round" stroke-linejoin="round"/>
        <path d="M12 2.5V5.5H9" stroke="currentColor" stroke-width="1.4" stroke-linecap="round" stroke-linejoin="round"/>
      </svg>
    </button>` : ""}
    <button class="btn-row btn-row-edit" title="Edit" type="button">
      <svg width="14" height="14" viewBox="0 0 14 14" fill="none">
        <path d="M9.5 2.5l2 2L4 12H2v-2L9.5 2.5z" stroke="currentColor" stroke-width="1.4" stroke-linecap="round" stroke-linejoin="round"/>
      </svg>
    </button>
    <button class="btn-row btn-row-delete" title="Forget" type="button">
      <svg width="14" height="14" viewBox="0 0 14 14" fill="none">
        <path d="M2 3.5h10M5.5 3.5V2h3v1.5M5.5 6v4.5M8.5 6v4.5M3 3.5l.5 8a1 1 0 001 .9h5a1 1 0 001-.9l.5-8" stroke="currentColor" stroke-width="1.4" stroke-linecap="round" stroke-linejoin="round"/>
      </svg>
    </button>
  </div>`;
}

function wireRowActions(row, item) {
  const recallBtn = row.querySelector(".btn-row-recall");
  if (recallBtn) recallBtn.addEventListener("click", (e) => { e.stopPropagation(); recallMemory(item, recallBtn); });
  row.querySelector(".btn-row-edit").addEventListener("click", (e) => { e.stopPropagation(); openMemoryModal(item, null); });
  row.querySelector(".btn-row-delete").addEventListener("click", (e) => { e.stopPropagation(); openDeleteConfirm(item); });
}

/* ── Recall (reinforce) ─────────────────────────────────────────── */
async function recallMemory(item, btn) {
  const bucket = item.memory_type || item.bucket;
  const key = item.key;
  if (!bucket || !key) return;
  if (btn) btn.disabled = true;
  try {
    const result = await api("/api/wallet/memory/recall", {
      method: "POST",
      body: JSON.stringify({ bucket, key }),
    });
    if (result.object?.memory) {
      item.memory = result.object.memory;
      const td = btn?.closest("tr")?.querySelector(".col-strength");
      if (td) td.innerHTML = strengthCell(item.memory);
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

/* ── Memory modal ───────────────────────────────────────────────── */
function openMemoryModal(item, defaultDomain) {
  state.memoryEdit = item || null;
  const domainSelect = $("memoryModalDomain");
  domainSelect.innerHTML = "";
  for (const d of state.domains) {
    const opt = document.createElement("option");
    opt.value = d.memory_type;
    opt.textContent = d.name || d.memory_type;
    domainSelect.appendChild(opt);
  }
  if (item) {
    $("memoryModalTitle").textContent = "Edit Memory";
    $("memoryModalSave").textContent = "Save Changes";
    domainSelect.value = item.memory_type || item.bucket || "";
    domainSelect.disabled = true;
    $("memoryModalText").value = item.plain_text || "";
    $("memoryModalTitleField").value = item.title || "";
  } else {
    $("memoryModalTitle").textContent = "Add Memory";
    $("memoryModalSave").textContent = "Save Memory";
    $("memoryModalText").value = "";
    $("memoryModalTitleField").value = "";
    domainSelect.disabled = false;
    if (defaultDomain) domainSelect.value = defaultDomain;
  }
  $("memoryModalError").textContent = "";
  $("memoryModalError").classList.add("hidden");
  $("memoryModal").classList.remove("hidden");
  $("memoryModalText").focus();
}

function closeMemoryModal() {
  $("memoryModal").classList.add("hidden");
  state.memoryEdit = null;
}

async function saveMemory() {
  const text = $("memoryModalText").value.trim();
  if (!text) {
    $("memoryModalError").textContent = "Content is required.";
    $("memoryModalError").classList.remove("hidden");
    $("memoryModalText").focus();
    return;
  }
  const bucket = $("memoryModalDomain").value;
  const title = $("memoryModalTitleField").value.trim() || undefined;
  const key = state.memoryEdit?.key || undefined;
  const saveBtn = $("memoryModalSave");
  saveBtn.disabled = true;
  saveBtn.textContent = "Saving…";
  $("memoryModalError").classList.add("hidden");
  try {
    await api("/api/wallet/object", {
      method: key ? "PUT" : "POST",
      body: JSON.stringify({ bucket, text, key, title }),
    });
    closeMemoryModal();
    await refreshCurrentView();
  } catch (err) {
    $("memoryModalError").textContent = err instanceof Error ? err.message : String(err);
    $("memoryModalError").classList.remove("hidden");
  } finally {
    saveBtn.disabled = false;
    saveBtn.textContent = state.memoryEdit ? "Save Changes" : "Save Memory";
  }
}

/* ── Delete ─────────────────────────────────────────────────────── */
function openDeleteConfirm(item) {
  state.deleteTarget = item;
  $("deleteConfirmPreview").textContent = trunc(item.plain_text || item.short_summary || "This memory record", 160);
  $("deleteConfirmModal").classList.remove("hidden");
}

function closeDeleteConfirm() {
  $("deleteConfirmModal").classList.add("hidden");
  state.deleteTarget = null;
}

async function doDeleteMemory() {
  const item = state.deleteTarget;
  if (!item) return;
  const bucket = item.memory_type || item.bucket;
  const key = item.key;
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
  if (state.view === "health") await loadHealthView();
  else if (state.view === "state") await loadStateView(state.selectedState);
  else if (state.view === "domain") await loadDomainView(state.selectedDomain);
  else if (state.view === "app") await loadAppView(state.selectedApp);
}

/* ── Cedar permissions ──────────────────────────────────────────── */
const ACTION_LABELS = {
  ListBucket:   { label: "List",   desc: "See items in domain" },
  GetObject:    { label: "Read",   desc: "Open memory records" },
  PutObject:    { label: "Write",  desc: "Save new memories" },
  DeleteObject: { label: "Delete", desc: "Remove memories" },
};

function renderCedarPermissions(app) {
  const el = $("cedarPermissions");
  el.innerHTML = "";
  const perms = app.cedar_permissions || [];
  const byBucket = {};
  for (const p of perms) {
    if (!byBucket[p.memory_type]) byBucket[p.memory_type] = {};
    byBucket[p.memory_type][p.action] = p.allowed;
  }
  if (!Object.keys(byBucket).length) {
    el.innerHTML = `<p style="color:var(--muted);font-size:13.5px">No permission data.</p>`;
    return;
  }
  for (const [memType, actions] of Object.entries(byBucket)) {
    const label = domainLabel(memType);
    const row = document.createElement("div");
    row.className = "perm-row";
    row.innerHTML = `
      <div class="perm-bucket-name">
        <span class="bucket-dot" data-bucket="${esc(knownDomains.has(memType) ? memType : "default")}"></span>
        ${esc(label)}
      </div>
      <div class="perm-actions" id="perm-actions-${esc(memType)}"></div>`;
    el.appendChild(row);
    const actionsEl = row.querySelector(`#perm-actions-${CSS.escape(memType)}`);
    for (const [action, meta] of Object.entries(ACTION_LABELS)) {
      const allowed = actions[action] ?? false;
      const actionEl = document.createElement("label");
      actionEl.className = "perm-action";
      const checkId = `perm-${memType}-${action}`;
      actionEl.innerHTML = `
        <span class="perm-action-toggle">
          <div class="toggle-wrap">
            <input id="${esc(checkId)}" type="checkbox" class="toggle-input" ${allowed ? "checked" : ""}/>
            <span class="toggle-track"><span class="toggle-thumb"></span></span>
          </div>
        </span>
        <span class="perm-action-label">${esc(meta.label)}<span class="perm-action-desc" style="display:block">${esc(meta.desc)}</span></span>`;
      const checkbox = actionEl.querySelector("input");
      checkbox.addEventListener("change", () => {
        if (!state.pendingPermissions[memType]) state.pendingPermissions[memType] = { ...actions };
        state.pendingPermissions[memType][action] = checkbox.checked;
      });
      actionsEl.appendChild(actionEl);
    }
  }
}

async function saveAppChanges() {
  const app = state.selectedApp;
  if (!app) return;
  $("saveAppBtn").disabled = true;
  $("saveAppBtn").textContent = "Saving…";
  try {
    const body = {};
    if (state.pendingEnabled !== null) body.enabled = state.pendingEnabled;
    if (Object.keys(state.pendingPermissions).length > 0) {
      const perms = app.cedar_permissions || [];
      const byBucket = {};
      for (const p of perms) {
        if (!byBucket[p.memory_type]) byBucket[p.memory_type] = {};
        byBucket[p.memory_type][p.action] = p.allowed;
      }
      for (const [slug, acts] of Object.entries(state.pendingPermissions)) {
        byBucket[slug] = { ...(byBucket[slug] || {}), ...acts };
      }
      body.cedar_permissions = byBucket;
    }
    if (!Object.keys(body).length) { return; }
    const result = await api(`/api/wallet/apps/${enc(app.app_id)}`, { method: "PATCH", body: JSON.stringify(body) });
    state.pendingPermissions = {};
    state.pendingEnabled = null;
    if (result.app) {
      state.selectedApp = result.app;
      renderCedarPermissions(result.app);
      const enabled = result.app.enabled && !result.app.is_expired;
      $("appStatusChip").className = `status-chip ${result.app.is_expired ? "expired" : enabled ? "enabled" : "disabled"}`;
      $("appStatusChip").textContent = result.app.is_expired ? "Expired" : enabled ? "Enabled" : "Disabled";
      $("appEnabledToggle").checked = Boolean(result.app.enabled);
      const idx = state.apps.findIndex(a => a.app_id === app.app_id);
      if (idx >= 0) { state.apps[idx] = result.app; renderAppsNav(); }
    }
  } catch (err) { showError(err); }
  finally {
    $("saveAppBtn").disabled = false;
    $("saveAppBtn").textContent = "Save changes";
  }
}

/* ── Canvas sync ────────────────────────────────────────────────── */
async function syncCanvas() {
  $("canvasSyncBtn").disabled = true;
  const icon = $("canvasSyncIcon");
  icon.style.animation = "spin 1s linear infinite";
  $("canvasSyncMeta").textContent = "Syncing…";
  try {
    const result = await api("/api/integrations/canvas/sync", { method: "POST", body: JSON.stringify({}) });
    const sync = result.sync || {};
    $("canvasSyncMeta").textContent = `Synced · ${sync.saved ?? 0} saved, ${sync.skipped ?? 0} skipped`;
    const app = state.selectedApp;
    if (app) {
      skeleton($("appMemoriesBody"), 3, true);
      const memPayload = await api(`/api/wallet/apps/${enc(app.app_id)}/memories?limit=40`);
      state.appItems = memPayload.items || [];
      renderAppMemoryTable(state.appItems);
    }
    const [overview] = await Promise.all([api("/api/wallet/overview")]);
    state.domains = Array.isArray(overview.buckets) ? overview.buckets : [];
    renderDomainNav();
  } catch (err) {
    $("canvasSyncMeta").textContent = `Sync failed: ${err instanceof Error ? err.message : String(err)}`;
  } finally {
    icon.style.animation = "";
    $("canvasSyncBtn").disabled = false;
  }
}

/* ── Access log ─────────────────────────────────────────────────── */
async function loadAppAccessLog(appId) {
  $("accessLogBody").innerHTML = `<tr><td colspan="4"><span class="skeleton" style="width:240px"></span></td></tr>`;
  try {
    const payload = await api(`/api/wallet/apps/${enc(appId)}/access-log?limit=50`);
    const entries = payload.entries || [];
    $("accessLogBody").innerHTML = "";
    if (!entries.length) { $("accessLogBody").appendChild(emptyRow(4)); return; }
    for (const e of entries) {
      const row = document.createElement("tr");
      row.innerHTML = `
        <td class="col-date"><span class="cell-date">${relDate(e.logged_at)}</span></td>
        <td>${actionTag(e.action)}</td>
        <td>${e.bucket_slug ? domainTag(e.bucket_slug) : '<span style="color:var(--muted-2)">—</span>'}</td>
        <td style="font-size:12.5px;color:var(--muted)">${esc(e.details || "—")}</td>`;
      $("accessLogBody").appendChild(row);
    }
  } catch {
    $("accessLogBody").innerHTML = `<tr><td colspan="4" style="color:var(--muted);padding:16px">Could not load access log.</td></tr>`;
  }
}

function actionTag(action) {
  const map = { write: "action-write", read: "action-read", list_memories: "action-list", sync: "action-sync", delete: "action-delete" };
  const label = { write: "Write", read: "Read", list_memories: "List", sync: "Sync", delete: "Delete" };
  const cls = map[action] || "action-read";
  return `<span class="action-tag ${cls}">${esc(label[action] || action)}</span>`;
}

/* ── Sidebar renders ────────────────────────────────────────────── */
function renderDomainNav() {
  const el = $("domainNav");
  el.innerHTML = "";
  for (const d of state.domains) {
    const slug = d.memory_type;
    const isActive = state.view === "domain" && state.selectedDomain?.memory_type === slug;
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = `bucket-nav-item${isActive ? " active" : ""}`;
    btn.innerHTML = `
      <span class="bucket-dot" data-bucket="${esc(knownDomains.has(slug) ? slug : "default")}"></span>
      <span class="bucket-nav-label">${esc(d.name || slug)}</span>
      <span class="nav-badge">${d.item_count ?? 0}</span>`;
    btn.addEventListener("click", () => switchView("domain", d));
    el.appendChild(btn);
  }
}

function renderAppsNav() {
  const el = $("appsNav");
  el.innerHTML = "";
  if (!state.apps.length) {
    el.innerHTML = `<p style="padding:4px 10px;font-size:12.5px;color:var(--muted-2)">No connected apps</p>`;
    return;
  }
  for (const app of state.apps) {
    const isActive = state.view === "app" && state.selectedApp?.app_id === app.app_id;
    const isEnabled = app.enabled && !app.is_expired;
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = `app-nav-item${isActive ? " active" : ""}`;
    btn.innerHTML = `
      <span class="app-nav-dot${isEnabled ? "" : " disabled"}"></span>
      <span class="app-nav-label">${esc(app.app_name || app.app_id)}</span>`;
    btn.addEventListener("click", () => switchView("app", app));
    el.appendChild(btn);
  }
}

/* ── Helpers ────────────────────────────────────────────────────── */
async function api(path, opts = {}) {
  const res = await fetch(path, { headers: { "Content-Type": "application/json" }, ...opts });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(data.error || `Request failed (${res.status})`);
  return data;
}

function skeleton(tbody, count, wide) {
  tbody.innerHTML = "";
  for (let i = 0; i < count; i++) {
    const row = document.createElement("tr");
    row.innerHTML = `<td><span class="skeleton" style="width:${wide ? "65%" : "55%"}"></span></td><td><span class="skeleton" style="width:60px"></span></td><td><span class="skeleton" style="width:80px"></span></td><td></td><td></td>`;
    tbody.appendChild(row);
  }
}

function emptyRow(cols) {
  const row = document.createElement("tr");
  row.className = "empty-row";
  row.innerHTML = `<td colspan="${cols}"><div class="empty-state">
    <div class="empty-state-icon"><svg width="18" height="18" viewBox="0 0 18 18" fill="none"><rect x="2" y="2" width="14" height="14" rx="3" stroke="#9ca3af" stroke-width="1.4"/><path d="M6 9h6M9 6v6" stroke="#9ca3af" stroke-width="1.4" stroke-linecap="round"/></svg></div>
    <p>No memories found</p>
  </div></td>`;
  return row;
}

function strengthCell(mem) {
  if (!mem) return `<div class="strength-bar-wrap"><span class="strength-bar-track"><span class="strength-bar-fill strength-strong" style="width:100%"></span></span><span class="strength-label strong">100%</span></div>`;
  const s = mem.effective_strength ?? 1.0;
  const pct = Math.round(s * 100);
  const label = mem.strength_label || "strong";
  const color = mem.strength_color || "strength-strong";
  const state_label = (mem.consolidation_state || "long_term").replace(/_/g, " ");
  const dormIn = mem.days_until_dormant;
  const title = `${pct}% strength · ${state_label}${dormIn != null ? ` · ~${Math.round(dormIn)}d until dormant` : ""}`;
  return `<div class="strength-bar-wrap" title="${esc(title)}">
    <span class="strength-bar-track"><span class="strength-bar-fill ${esc(color)}" style="width:${pct}%"></span></span>
    <span class="strength-label ${esc(label)}">${pct}%</span>
  </div>`;
}

function stateBadge(cs) {
  const map = {
    long_term:  { label: "Long-term",  cls: "sb-long" },
    short_term: { label: "Short-term", cls: "sb-short" },
    working:    { label: "Working",    cls: "sb-working" },
    dormant:    { label: "Dormant",    cls: "sb-dormant" },
  };
  const m = map[cs] || { label: cs, cls: "" };
  return `<span class="state-badge ${m.cls}">${m.label}</span>`;
}

const DOMAIN_COLORS = {
  profile:        "#8C1D40",
  goals:          "#d4a017",
  progress:       "#3b82f6",
  performance:    "#10b981",
  knowledge_gaps: "#ef4444",
  mastery:        "#22c55e",
  preferences:    "#f97316",
  schedule:       "#06b6d4",
};
const DOMAIN_LABELS = {
  profile:        "Learner Profile",
  goals:          "Learning Goals",
  progress:       "Learning Progress",
  performance:    "Performance History",
  knowledge_gaps: "Knowledge Gaps",
  mastery:        "Mastery",
  preferences:    "Preferences",
  schedule:       "Schedule",
};
const knownDomains = new Set(Object.keys(DOMAIN_COLORS));

function domainColor(slug) { return DOMAIN_COLORS[slug] || "#9ca3af"; }
function domainLabel(slug) { return DOMAIN_LABELS[slug] || slug.replace(/_/g, " ").replace(/\b\w/g, c => c.toUpperCase()); }

function domainTag(slug) {
  const key = knownDomains.has(slug) ? slug : "default";
  return `<span class="bucket-tag" data-bucket="${esc(key)}"><span class="bucket-tag-dot"></span>${esc(domainLabel(slug) || slug)}</span>`;
}

function syncClear(input, btn) { btn.classList.toggle("hidden", !input.value.trim()); }

function relDate(value) {
  if (!value) return "—";
  const d = new Date(value);
  if (isNaN(d)) return String(value);
  const diff = Date.now() - d.getTime();
  const secs = Math.floor(diff / 1000), mins = Math.floor(secs / 60);
  const hours = Math.floor(mins / 60), days = Math.floor(hours / 24);
  if (secs < 60) return "just now";
  if (mins < 60) return `${mins}m ago`;
  if (hours < 24) return `${hours}h ago`;
  if (days === 1) return "yesterday";
  if (days < 7) return `${days}d ago`;
  return d.toLocaleDateString(undefined, { month: "short", day: "numeric" });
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

boot();
