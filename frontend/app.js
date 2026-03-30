'use strict';

/* ─────────────────────────────────────────────────────────
   API helper
───────────────────────────────────────────────────────── */
async function api(path, opts = {}) {
  const options = { headers: { 'Content-Type': 'application/json' }, ...opts };
  if (opts.body && typeof opts.body === 'object') options.body = JSON.stringify(opts.body);
  const res = await fetch(path, options);
  if (!res.ok) {
    const text = await res.text().catch(() => '');
    throw new Error(`${res.status} — ${text.slice(0, 200)}`);
  }
  return res.json();
}

/* ─────────────────────────────────────────────────────────
   Nav / routing
───────────────────────────────────────────────────────── */
const VIEWS = ['chat', 'dashboard', 'courses', 'memory'];

function switchView(name) {
  VIEWS.forEach(v => {
    document.getElementById('view-' + v)?.classList.toggle('active', v === name);
  });
  document.querySelectorAll('.nav-item[data-view]').forEach(el =>
    el.classList.toggle('active', el.dataset.view === name)
  );

  if (name === 'dashboard' && !_dashLoaded) loadDashboard();
  if (name === 'courses'   && !_coursesLoaded) loadCourses();
  if (name === 'memory')   loadMemory();
}

let _dashLoaded    = false;
let _coursesLoaded = false;
let _memoryLoaded  = false;
let _memTab        = 'signals';  // 'signals' | 'apps'
let _courses       = [];

function switchMemTab(tab) {
  _memTab = tab;
  document.getElementById('tab-signals')?.classList.toggle('active', tab === 'signals');
  document.getElementById('tab-apps')?.classList.toggle('active', tab === 'apps');
  if (tab === 'signals') renderMemory(_allMemory);
  if (tab === 'apps')    renderApps();
}

/* ─────────────────────────────────────────────────────────
   Helpers
───────────────────────────────────────────────────────── */
function daysUntil(iso) {
  if (!iso) return null;
  return Math.ceil((new Date(iso) - Date.now()) / 86400000);
}

function fmtDate(iso) {
  if (!iso) return '';
  return new Date(iso).toLocaleDateString(undefined, { month: 'short', day: 'numeric' });
}

function fmtAgo(iso) {
  if (!iso) return '';
  const diff = Date.now() - new Date(iso);
  const m = Math.floor(diff / 60000);
  if (m < 2)  return 'just now';
  if (m < 60) return `${m} min ago`;
  const h = Math.floor(m / 60);
  if (h < 24) return `${h}h ago`;
  return `${Math.floor(h / 24)}d ago`;
}

function daysPill(iso) {
  const d = daysUntil(iso);
  if (d === null) return `<span class="days-pill later">${fmtDate(iso)}</span>`;
  if (d < 0)   return `<span class="days-pill urgent">Overdue</span>`;
  if (d === 0) return `<span class="days-pill urgent">Today</span>`;
  if (d <= 3)  return `<span class="days-pill urgent">${d}d</span>`;
  if (d <= 7)  return `<span class="days-pill soon">${d}d</span>`;
  return `<span class="days-pill later">${d}d</span>`;
}

const _SOURCE_LABELS = {
  'ask_anything':       'Ask Anything',
  'chat_session':       'Ask Anything',
  'canvas_sync':        'Canvas Sync',
  'canvas':             'Canvas',
  'quiz_result':        'Quiz',
  'instructor_feedback':'Instructor',
  'interaction_agent':  'Ask Anything',
  'external_agent':     'Claude',
  'claude_desktop':     'Claude',
  'manual':             'Manual',
};

function sourceLabel(src) {
  return _SOURCE_LABELS[src] || src || 'Unknown';
}

function sigClass(type) {
  const map = {
    mastery: 'sig-mastery', gap: 'sig-gap', goal: 'sig-goal',
    preference: 'sig-pref', observation: 'sig-obs',
    behavior: 'sig-behavior', feedback: 'sig-feedback', fact: 'sig-fact',
  };
  return map[type] || 'sig-fact';
}

function confClass(c) {
  if (!c) return 'conf-low';
  return c >= 0.75 ? 'conf-high' : c >= 0.5 ? 'conf-mid' : 'conf-low';
}

function e(msg) {
  return `<div class="error-msg">${msg}</div>`;
}

/* ─────────────────────────────────────────────────────────
   DASHBOARD — coming soon
───────────────────────────────────────────────────────── */
function loadDashboard() {
  _dashLoaded = true;
  const el = document.getElementById('dash-content');
  const badge = document.getElementById('dash-week-badge');
  if (badge) badge.textContent = 'Coming soon';
  el.innerHTML = `
    <div class="coming-soon">
      <div class="coming-soon-icon">
        <svg viewBox="0 0 48 48" fill="none" stroke="currentColor" stroke-width="1.5" width="48" height="48">
          <rect x="4" y="4" width="18" height="18" rx="3"/>
          <rect x="26" y="4" width="18" height="18" rx="3"/>
          <rect x="4" y="26" width="18" height="18" rx="3"/>
          <rect x="26" y="26" width="18" height="18" rx="3"/>
        </svg>
      </div>
      <div class="coming-soon-title">Dashboard coming soon</div>
      <div class="coming-soon-sub">Visualise your learning progress, knowledge health, and upcoming deadlines — once Canvas sync is configured.</div>
    </div>
  `;
}

/* ─────────────────────────────────────────────────────────
   COURSES — coming soon
───────────────────────────────────────────────────────── */
function loadCourses() {
  _coursesLoaded = true;
  const el = document.getElementById('courses-content');
  const badge = document.getElementById('courses-badge');
  if (badge) badge.textContent = 'Coming soon';
  el.innerHTML = `
    <div class="coming-soon">
      <div class="coming-soon-icon">
        <svg viewBox="0 0 48 48" fill="none" stroke="currentColor" stroke-width="1.5" width="48" height="48">
          <path d="M6 10l18-6 18 6v24l-18 6-18-6z"/><path d="M24 4v28"/>
        </svg>
      </div>
      <div class="coming-soon-title">Courses coming soon</div>
      <div class="coming-soon-sub">Connect your Canvas account to see your courses, assignments, grades, and materials — all searchable through the chat.</div>
    </div>
  `;
}

/* ─────────────────────────────────────────────────────────
   MEMORY
───────────────────────────────────────────────────────── */
let _allMemory = [];
let _memFilter = '';

async function loadMemory() {
  _memoryLoaded = true;
  if (_memTab === 'apps') { renderApps(); return; }

  const el = document.getElementById('memory-content');
  let records = [];
  try {
    records = await api('/api/memory/records?status=active&limit=200').then(r => r.records || []);
  } catch (err) {
    el.innerHTML = e(err.message); return;
  }

  _allMemory = records;
  renderMemory(records);
}

function renderMemory(records) {
  const el = document.getElementById('memory-content');
  const badgesEl = document.getElementById('memory-badges');

  const gaps   = records.filter(r => r.signal_type === 'gap');
  const flagged = gaps.filter(r => (r.confidence || 0) >= 0.7);

  if (badgesEl) {
    badgesEl.innerHTML = `
      <span class="badge badge-neutral">${records.length} active signal${records.length !== 1 ? 's' : ''}</span>
      ${flagged.length > 0 ? `<span class="badge badge-warn">${flagged.length} high-conf gap${flagged.length !== 1 ? 's' : ''}</span>` : ''}
    `;
  }

  const types = ['gap', 'mastery', 'preference', 'fact', 'goal'];

  const chips = `
    <div class="filter-chips">
      <button class="filter-chip badge badge-neutral ${_memFilter === '' ? 'active' : ''}"
        onclick="filterMemory('')" style="cursor:pointer">All</button>
      ${types.map(t => {
        const cls = sigClass(t);
        const count = records.filter(r => r.signal_type === t).length;
        const activeStyle = _memFilter === t ? 'outline:2px solid currentColor;outline-offset:1px;' : '';
        return `<button class="filter-chip sig-type ${cls}" onclick="filterMemory('${t}')" style="${activeStyle}cursor:pointer">${t}${count > 0 ? ` <span style="opacity:0.7">(${count})</span>` : ''}</button>`;
      }).join('')}
    </div>
  `;

  const filtered = _memFilter ? records.filter(r => r.signal_type === _memFilter) : records;

  const items = filtered.map(r => {
    const subj = r.subject || {};
    const topic = subj.topic || r.content?.slice(0, 50) || '—';
    const course = subj.course_ref || subj.domain || '';
    const conf = r.confidence || 0;
    const pct = Math.round(conf * 100);
    const age = fmtAgo(r.updated_at);
    return `
      <div class="signal-item" id="sig-${r.id}">
        <div class="signal-header">
          <span class="sig-type ${sigClass(r.signal_type)}">${r.signal_type}</span>
          <span class="signal-topic">${topic}</span>
          ${course ? `<span class="signal-course">${course}</span>` : ''}
          <button class="sig-delete-btn" onclick="deleteSignal('${r.id}')" title="Forget this">✕</button>
        </div>
        <div class="signal-content">${r.content}</div>
        <div class="signal-footer">
          <div class="conf-bar"><div class="conf-fill ${confClass(conf)}" style="width:${pct}%"></div></div>
          <span class="signal-meta">${pct}% confidence · <span class="source-label">${sourceLabel(r.source)}</span> · ${age}</span>
        </div>
      </div>
    `;
  }).join('');

  const emptyMsg = !records.length
    ? 'No memory signals yet. Start chatting to build your knowledge profile.'
    : 'No signals match this filter.';

  el.innerHTML = `
    ${chips}
    <div class="card" style="padding:0 16px">
      <div class="signal-list">${items || `<div class="empty-state">${emptyMsg}</div>`}</div>
    </div>
  `;
}

function filterMemory(type) {
  _memFilter = type;
  renderMemory(_allMemory);
}

function refreshMemory() {
  _memoryLoaded = false;
  loadMemory();
}

async function deleteSignal(id) {
  try {
    await api(`/api/memory/records/${id}`, { method: 'DELETE' });
    // Remove from local cache and re-render
    _allMemory = _allMemory.filter(r => r.id !== id);
    renderMemory(_allMemory);
  } catch (err) {
    console.error('Delete signal failed:', err);
  }
}

async function clearAllMemory() {
  if (!confirm('Permanently delete all memory signals? This cannot be undone.')) return;
  try {
    await api('/api/memory/records', { method: 'DELETE' });
    _allMemory = [];
    renderMemory([]);
  } catch (err) {
    console.error('Clear memory failed:', err);
  }
}

/* ─────────────────────────────────────────────────────────
   CONNECTED APPS (rendered inside memory-content)
───────────────────────────────────────────────────────── */
async function renderApps() {
  const el = document.getElementById('memory-content');
  el.innerHTML = '<div class="loading-block"></div>';

  let grants = [];
  try {
    grants = await api('/api/wallet/apps').then(r => r.apps || []);
  } catch (err) {
    el.innerHTML = e(err.message); return;
  }

  if (!grants.length) {
    el.innerHTML = `<div class="callout">No connected apps yet. Apps that connect via the MCP server will appear here.</div>`;
    return;
  }

  const rows = grants.map(g => {
    const scopes = (g.scopes || []).map(s => `<span class="perm-tag">${s.replace('mcp:', '')}</span>`).join('');
    const toggleId = `toggle-${g.client_id.replace(/\W/g, '_')}`;
    return `
      <div class="app-row">
        <div class="app-info">
          <div class="app-name">${g.app_name || g.client_id}</div>
          <div class="app-perms">${scopes || '<span class="perm-tag">no scopes</span>'}</div>
        </div>
        <div class="toggle-row">
          <span>${g.enabled ? 'Active' : 'Disabled'}</span>
          <label class="toggle-switch">
            <input id="${toggleId}" type="checkbox" ${g.enabled ? 'checked' : ''}
              onchange="toggleApp('${g.client_id}', this)" />
            <span class="toggle-track"></span>
          </label>
        </div>
      </div>
    `;
  }).join('');

  el.innerHTML = `
    <div class="card">
      <div class="card-title">Apps with memory access</div>
      ${rows}
    </div>
    <div class="callout">
      Each app can only read or write the signal types you've granted.
      You can revoke access at any time.
    </div>
  `;
}

async function toggleApp(clientId, checkbox) {
  try {
    await api(`/api/wallet/apps/${clientId}`, { method: 'PATCH', body: { enabled: checkbox.checked } });
    const label = checkbox.closest('.toggle-row')?.querySelector('span');
    if (label) label.textContent = checkbox.checked ? 'Active' : 'Disabled';
  } catch (err) {
    checkbox.checked = !checkbox.checked;
    console.error('Toggle failed:', err);
  }
}

/* ─────────────────────────────────────────────────────────
   CANVAS SYNC
───────────────────────────────────────────────────────── */
let _syncing = false;

async function syncCanvas() {
  if (_syncing) return;
  _syncing = true;

  const dot   = document.getElementById('sync-dot');
  const label = document.getElementById('sync-label');
  if (dot)   dot.classList.add('syncing');
  if (label) label.textContent = 'Syncing…';

  try {
    const result = await api('/api/integrations/canvas/sync', { method: 'POST', body: {} });
    const saved = result.saved || 0;
    if (label) label.textContent = `Synced — ${saved} saved`;
    // Reload views that might have changed
    _dashLoaded = _coursesLoaded = _memoryLoaded = false;
    if (document.getElementById('view-dashboard').classList.contains('active')) loadDashboard();
    if (document.getElementById('view-courses').classList.contains('active'))   loadCourses();
    if (document.getElementById('view-memory').classList.contains('active'))    loadMemory();
  } catch (err) {
    if (label) label.textContent = 'Sync failed';
    console.error(err);
  } finally {
    _syncing = false;
    if (dot) dot.classList.remove('syncing');
    // Reset label after 4s
    setTimeout(() => {
      if (label && label.textContent !== 'Syncing…') label.textContent = 'Sync Canvas';
    }, 4000);
  }
}

/* ─────────────────────────────────────────────────────────
   CHAT — course filter
───────────────────────────────────────────────────────── */
function populateCourseFilter(courses) {
  const sel = document.getElementById('chat-course-filter');
  const badge = document.getElementById('chat-courses-badge');
  if (!sel) return;

  if (badge) badge.textContent = `${courses.length} course${courses.length !== 1 ? 's' : ''} indexed`;

  while (sel.options.length > 1) sel.remove(1);
  courses.forEach(c => {
    const opt = document.createElement('option');
    opt.value = c.name || c.course_code || c.id;
    opt.textContent = c.name || c.course_code || c.id;
    sel.appendChild(opt);
  });
}

/* ─────────────────────────────────────────────────────────
   CHAT — messaging
───────────────────────────────────────────────────────── */
const chatHistory = [];
let _chatBusy = false;

function usePrompt(btn) {
  const input = document.getElementById('chat-input');
  if (input) { input.value = btn.textContent; input.focus(); }
}

// Tool call label map
const _TOOL_LABELS = {
  search_all_memory:    '🔍 Searching memory & course content',
  search_canvas:        '📚 Searching course materials',
  get_learner_signals:  '🧠 Reading memory signals',
  get_weak_areas:       '📉 Checking knowledge gaps',
  get_upcoming_deadlines: '📅 Checking deadlines',
  store_observation:    '💾 Saving to memory',
};

async function sendChat() {
  if (_chatBusy) return;
  const input   = document.getElementById('chat-input');
  const sendBtn = document.getElementById('chat-send');
  const area    = document.getElementById('chat-area');
  const welcome = document.getElementById('chat-welcome');

  const text = input?.value.trim();
  if (!text) return;

  if (welcome) welcome.style.display = 'none';

  input.value = '';
  _chatBusy = true;
  if (sendBtn) sendBtn.disabled = true;

  area.appendChild(msgEl('user', text));
  area.scrollTop = area.scrollHeight;

  // Assistant bubble with streaming placeholder
  const assistantEl = msgEl('assistant', '');
  const bubble = assistantEl.querySelector('.bubble');
  bubble.classList.add('streaming');
  bubble.innerHTML = '<span class="tool-status">Thinking…</span>';
  area.appendChild(assistantEl);
  area.scrollTop = area.scrollHeight;

  chatHistory.push({ role: 'user', content: text });

  try {
    // Send full conversation as messages array
    const payload = {
      messages: chatHistory.map(m => ({ role: m.role, content: m.content })),
      use_memory: true,
    };

    const data = await api('/api/chat', { method: 'POST', body: payload });
    const reply = data.response || data.content || data.message || JSON.stringify(data);

    bubble.classList.remove('streaming');
    bubble.innerHTML = formatReply(reply);

    // Only show signal type chips when memory signals were actually used
    if (data.memory_used && data.signal_types?.length > 0) {
      const meta = document.createElement('div');
      meta.className = 'msg-sources';
      data.signal_types.forEach(sig => {
        meta.innerHTML += `<span class="sig-type ${sigClass(sig)}">${sig}</span>`;
      });
      assistantEl.appendChild(meta);
    }

    chatHistory.push({ role: 'assistant', content: reply });

    // Refresh memory view once after extraction completes (only if memory tab is open)
    setTimeout(() => {
      _memoryLoaded = false;
      const memView = document.getElementById('view-memory');
      if (memView?.classList.contains('active') && _memTab === 'signals') {
        loadMemory();
      }
    }, 6000);

  } catch (err) {
    bubble.classList.remove('streaming');
    bubble.textContent = `Error: ${err.message}`;
    bubble.style.color = 'var(--text-danger)';
  } finally {
    _chatBusy = false;
    if (sendBtn) sendBtn.disabled = false;
    area.scrollTop = area.scrollHeight;
    input?.focus();
  }
}

function msgEl(role, content) {
  const wrap = document.createElement('div');
  wrap.className = `msg ${role}`;
  const b = document.createElement('div');
  b.className = `bubble ${role}`;
  b.innerHTML = formatReply(content);
  wrap.appendChild(b);
  return wrap;
}

function formatReply(text) {
  return String(text)
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/\*\*(.*?)\*\*/g, '<strong>$1</strong>')
    .replace(/\n\n/g, '<br><br>')
    .replace(/\n/g, '<br>');
}

/* ─────────────────────────────────────────────────────────
   Init
───────────────────────────────────────────────────────── */
document.addEventListener('DOMContentLoaded', () => {
  // Expose globals for inline handlers
  window.switchView      = switchView;
  window.switchMemTab    = switchMemTab;
  window.filterMemory    = filterMemory;
  window.refreshMemory   = refreshMemory;
  window.deleteSignal    = deleteSignal;
  window.clearAllMemory  = clearAllMemory;
  window.toggleApp       = toggleApp;
  window.usePrompt       = usePrompt;
  window.sendChat        = sendChat;

  // Nav clicks
  document.querySelectorAll('.nav-item[data-view]').forEach(el =>
    el.addEventListener('click', () => switchView(el.dataset.view))
  );

  // Sync button
  document.getElementById('sync-btn')?.addEventListener('click', syncCanvas);

  // Chat: send on Enter
  document.getElementById('chat-input')?.addEventListener('keydown', ev => {
    if (ev.key === 'Enter' && !ev.shiftKey) { ev.preventDefault(); sendChat(); }
  });

  // Start on chat view
  switchView('chat');
});
