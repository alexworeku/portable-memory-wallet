/* ===================================================================
   Study Intelligence — Frontend SPA
   =================================================================== */

'use strict';

/* ── State ──────────────────────────────────────────────────────────*/
const state = {
  view: 'dashboard',
  records: [],
  courses: [],
  gaps: [],
  deadlines: [],
  mastery: [],
  selectedCourse: null,
  syncing: false,
  lastSync: null,
};

/* ── API helper ─────────────────────────────────────────────────────*/
async function api(path, opts = {}) {
  const options = {
    headers: { 'Content-Type': 'application/json' },
    ...opts,
  };
  if (opts.body && typeof opts.body === 'object') {
    options.body = JSON.stringify(opts.body);
  }
  const res = await fetch(path, options);
  if (!res.ok) {
    const text = await res.text().catch(() => '');
    throw new Error(`API ${res.status}: ${path} — ${text.slice(0, 200)}`);
  }
  return res.json();
}

/* ── Router ─────────────────────────────────────────────────────────*/
function switchView(view, payload = {}) {
  state.view = view;
  Object.assign(state, payload);
  // Update active nav
  document.querySelectorAll('[data-view]').forEach(el => {
    el.classList.toggle('active', el.dataset.view === view);
  });
  render();
}

async function render() {
  switch (state.view) {
    case 'dashboard': await renderDashboard(); break;
    case 'academic':  await renderAcademic();  break;
    case 'study':     await renderStudy();     break;
    case 'career':    await renderCareer();    break;
    case 'profile':   await renderProfile();   break;
    default:          await renderDashboard();
  }
}

/* ── Skeleton loading ───────────────────────────────────────────────*/
function showSkeleton(count = 3) {
  const content = document.getElementById('content');
  content.innerHTML = Array.from({ length: count }, () => `
    <div class="card">
      <div class="skeleton skeleton-line short mb-8"></div>
      <div class="skeleton skeleton-line long mb-4"></div>
      <div class="skeleton skeleton-line medium"></div>
    </div>
  `).join('');
}

/* ── Empty state ────────────────────────────────────────────────────*/
function emptyState(icon, text, sub = '') {
  return `
    <div class="empty-state">
      <div class="empty-state-icon">${icon}</div>
      <div class="empty-state-text">${text}</div>
      ${sub ? `<div class="empty-state-sub text-muted">${sub}</div>` : ''}
    </div>
  `;
}

/* ── Date helpers ───────────────────────────────────────────────────*/
function daysUntil(isoStr) {
  if (!isoStr) return null;
  const diff = new Date(isoStr) - new Date();
  return Math.ceil(diff / (1000 * 60 * 60 * 24));
}

function formatDate(isoStr) {
  if (!isoStr) return '';
  const d = new Date(isoStr);
  return d.toLocaleDateString(undefined, { month: 'short', day: 'numeric' });
}

function deadlineUrgency(isoStr) {
  const days = daysUntil(isoStr);
  if (days === null) return '';
  if (days <= 3) return 'urgent';
  if (days <= 7) return 'soon';
  return '';
}

/* ── Badge helpers ──────────────────────────────────────────────────*/
function domainBadge(domain) {
  return `<span class="badge badge-${domain || 'manual'}">${domain || ''}</span>`;
}

function sourceBadge(source) {
  return `<span class="source-badge">${source || 'manual'}</span>`;
}

function verifiedBadge(verified) {
  return verified ? `<span class="verified-badge">Verified</span>` : '';
}

function confidenceBar(confidence) {
  const pct = Math.round((confidence || 0) * 100);
  return `
    <div class="confidence-bar-wrap">
      <div class="confidence-bar">
        <div class="confidence-bar-fill" style="width:${pct}%"></div>
      </div>
      <span class="confidence-label">${pct}%</span>
    </div>
  `;
}

/* ── Breadcrumb helper ──────────────────────────────────────────────*/
function setBreadcrumb(parts) {
  const bc = document.getElementById('breadcrumb');
  bc.innerHTML = parts.map((p, i) => {
    if (i < parts.length - 1 && p.view) {
      return `<span class="crumb-link" onclick="switchView('${p.view}')">${p.label}</span><span class="crumb-sep">›</span>`;
    }
    return `<span>${p.label || p}</span>`;
  }).join('');
}

function setTopbarActions(html) {
  document.getElementById('topbar-actions').innerHTML = html;
}

/* ===================================================================
   DASHBOARD VIEW
   =================================================================== */
async function renderDashboard() {
  setBreadcrumb(['Dashboard']);
  setTopbarActions('');
  showSkeleton(2);

  let gaps = [], deadlines = [], mastery = [], enrollments = [];
  try {
    [gaps, deadlines, mastery, enrollments] = await Promise.all([
      api('/api/memory/gaps?resolved=false').then(r => r.records || []),
      api('/api/memory/deadlines?days=7').then(r => r.records || []),
      api('/api/memory/records?schema_type=concept_mastery&limit=10').then(r => r.records || []),
      api('/api/memory/records?schema_type=course_enrollment&limit=20').then(r => r.records || []),
    ]);
    state.gaps = gaps;
    state.deadlines = deadlines;
    state.mastery = mastery;
    state.courses = enrollments;
  } catch (e) {
    document.getElementById('content').innerHTML = `
      <div class="card"><p class="text-danger">Failed to load dashboard: ${e.message}</p></div>
    `;
    return;
  }

  const content = document.getElementById('content');
  content.innerHTML = `
    <div class="stats-row">
      <div class="stat-card info">
        <div class="stat-value">${enrollments.length}</div>
        <div class="stat-label">Courses Enrolled</div>
      </div>
      <div class="stat-card danger">
        <div class="stat-value">${gaps.length}</div>
        <div class="stat-label">Active Gaps</div>
      </div>
      <div class="stat-card warning">
        <div class="stat-value">${deadlines.length}</div>
        <div class="stat-label">Due This Week</div>
      </div>
      <div class="stat-card success">
        <div class="stat-value">${mastery.length}</div>
        <div class="stat-label">Concepts Mastered</div>
      </div>
    </div>

    <div class="two-col">
      <div>
        <div class="section-title">Needs Attention</div>
        ${renderGapsSection(gaps, 5)}
        ${renderDeadlinesSection(deadlines, 4)}
      </div>
      <div>
        <div class="section-title">Recent Wins</div>
        ${renderMasterySection(mastery, 6)}
        <div class="mt-16">
          <button class="btn btn-secondary btn-sm" onclick="switchView('profile')">
            What your AI knows about you
          </button>
        </div>
      </div>
    </div>
  `;
}

function renderGapsSection(gaps, limit) {
  if (!gaps.length) return '';
  const items = gaps.slice(0, limit).map(r => {
    const s = r.structured || {};
    return `
      <div class="gap-card">
        <div class="gap-topic">${s.topic || r.title || 'Unknown topic'}</div>
        <div class="gap-meta">${s.course_name || ''} ${s.score_percentage != null ? '· ' + s.score_percentage + '%' : ''}</div>
        ${s.evidence ? `<div class="gap-evidence">${s.evidence}</div>` : ''}
      </div>
    `;
  }).join('');
  return `
    <div class="section-title" style="margin-top:8px">Knowledge Gaps</div>
    ${items}
    ${gaps.length > limit ? `<div class="text-sm text-muted mt-4">+${gaps.length - limit} more</div>` : ''}
  `;
}

function renderDeadlinesSection(deadlines, limit) {
  if (!deadlines.length) return '';
  const items = deadlines.slice(0, limit).map(r => {
    const s   = r.structured || {};
    const urg = deadlineUrgency(r.valid_until || s.due_date);
    const days = daysUntil(r.valid_until || s.due_date);
    const dateLabel = days !== null
      ? (days === 0 ? 'Today' : days < 0 ? 'Overdue' : `in ${days}d`)
      : formatDate(s.due_date);
    return `
      <div class="deadline-card ${urg}">
        <div>
          <div class="deadline-name">${s.assignment_name || r.title}</div>
          <div class="deadline-meta">${s.course_name || ''}</div>
        </div>
        <div class="deadline-date">${dateLabel}</div>
      </div>
    `;
  }).join('');
  return `
    <div class="section-title" style="margin-top:12px">Upcoming Deadlines</div>
    ${items}
  `;
}

function renderMasterySection(mastery, limit) {
  if (!mastery.length) {
    return emptyState('🎓', 'No mastery recorded yet', 'Sync Canvas to pull in your grades');
  }
  return mastery.slice(0, limit).map(r => {
    const s = r.structured || {};
    return `
      <div class="mastery-card">
        <div class="mastery-concept">${s.concept || r.title}</div>
        <div class="mastery-meta">${s.course_name || ''} ${s.score_percentage != null ? '· ' + s.score_percentage + '%' : ''}</div>
      </div>
    `;
  }).join('');
}

/* ===================================================================
   ACADEMIC VIEW
   =================================================================== */
async function renderAcademic() {
  setBreadcrumb(['Academic']);
  setTopbarActions('');
  showSkeleton(3);

  let enrollments = [], allGaps = [];
  try {
    [enrollments, allGaps] = await Promise.all([
      api('/api/memory/records?schema_type=course_enrollment&limit=50').then(r => r.records || []),
      api('/api/memory/gaps?resolved=false').then(r => r.records || []),
    ]);
    state.courses = enrollments;
  } catch (e) {
    document.getElementById('content').innerHTML = `
      <div class="card"><p class="text-danger">Error: ${e.message}</p></div>
    `;
    return;
  }

  const content = document.getElementById('content');

  if (!enrollments.length) {
    content.innerHTML = `
      <div class="card">
        ${emptyState('📚', 'No courses found', 'Click "Sync Canvas" in the sidebar to import your courses.')}
      </div>
    `;
    return;
  }

  // Count gaps per course
  const gapsByCourse = {};
  allGaps.forEach(g => {
    const cid = (g.structured || {}).course_id || '';
    if (cid) gapsByCourse[cid] = (gapsByCourse[cid] || 0) + 1;
  });

  content.innerHTML = `
    <div class="section-title">Your Courses (${enrollments.length})</div>
    ${enrollments.map(r => {
      const s       = r.structured || {};
      const cid     = s.course_id || '';
      const grade   = s.current_grade || '';
      const score   = s.current_score != null ? s.current_score + '%' : '';
      const gapCount = gapsByCourse[cid] || 0;
      let gradeClass = '';
      const scoreNum = parseFloat(score);
      if (scoreNum >= 80) gradeClass = 'grade-good';
      else if (scoreNum >= 60) gradeClass = 'grade-warn';
      else if (scoreNum > 0) gradeClass = 'grade-danger';

      return `
        <div class="course-card" onclick="switchView('study', { selectedCourse: ${JSON.stringify(r).replace(/"/g, '&quot;')} })">
          <div>
            <div class="course-name">${s.course_name || r.title}</div>
            <div class="course-code">${s.course_code || ''} ${s.term ? '· ' + s.term : ''}</div>
            ${gapCount > 0 ? `<div class="text-sm text-danger mt-4">${gapCount} gap${gapCount > 1 ? 's' : ''} to address</div>` : ''}
          </div>
          <div>
            <div class="course-grade ${gradeClass}">${grade || score || '—'}</div>
            ${score && grade ? `<div class="text-sm text-muted" style="text-align:right">${score}</div>` : ''}
          </div>
        </div>
      `;
    }).join('')}
  `;
}

/* ===================================================================
   STUDY VIEW (course detail)
   =================================================================== */
async function renderStudy() {
  const course = state.selectedCourse;
  if (!course) { switchView('academic'); return; }
  const s   = course.structured || {};
  const cid = s.course_id || '';

  setBreadcrumb([
    { label: 'Academic', view: 'academic' },
    { label: s.course_name || course.title },
  ]);

  const chatUrl = `/chat.html${cid ? '?course=' + encodeURIComponent(cid) : ''}`;
  setTopbarActions(`
    <a class="btn btn-primary btn-sm" href="${chatUrl}">Start Studying</a>
  `);

  showSkeleton(3);

  let gaps = [], mastery = [], assessments = [], deadlines = [];
  try {
    const params = cid ? `&course_id=${encodeURIComponent(cid)}` : '';
    [gaps, mastery, assessments, deadlines] = await Promise.all([
      api(`/api/memory/gaps?resolved=false${cid ? '&course_id=' + encodeURIComponent(cid) : ''}`).then(r => r.records || []),
      api(`/api/memory/records?schema_type=concept_mastery&limit=20`).then(r =>
        (r.records || []).filter(r2 => !cid || (r2.structured || {}).course_id == cid)
      ),
      api(`/api/memory/records?schema_type=assessment_result&limit=20`).then(r =>
        (r.records || []).filter(r2 => !cid || (r2.structured || {}).course_id == cid)
      ),
      api(`/api/memory/deadlines?days=30`).then(r =>
        (r.records || []).filter(r2 => !cid || (r2.structured || {}).course_id == cid)
      ),
    ]);
  } catch (e) {
    document.getElementById('content').innerHTML = `
      <div class="card"><p class="text-danger">Error: ${e.message}</p></div>
    `;
    return;
  }

  const grade = s.current_grade || '';
  const score = s.current_score != null ? s.current_score + '%' : '';
  let gradeClass = '';
  const scoreNum = parseFloat(s.current_score);
  if (scoreNum >= 80) gradeClass = 'grade-good';
  else if (scoreNum >= 60) gradeClass = 'grade-warn';
  else if (scoreNum > 0) gradeClass = 'grade-danger';

  const content = document.getElementById('content');
  content.innerHTML = `
    <!-- Course header card -->
    <div class="card">
      <div class="card-header">
        <div>
          <div class="card-title">${s.course_name || course.title}</div>
          <div class="card-subtitle">${s.course_code || ''} ${s.term ? '· ' + s.term : ''}</div>
        </div>
        <div class="course-grade ${gradeClass}" style="font-size:32px">${grade || score || '—'}</div>
      </div>
      <div style="display:flex; gap:8px; flex-wrap:wrap">
        <span class="badge badge-academic">${gaps.length} gap${gaps.length !== 1 ? 's' : ''}</span>
        <span class="badge badge-goals">${mastery.length} mastered</span>
        <span class="badge badge-interactions">${deadlines.length} deadline${deadlines.length !== 1 ? 's' : ''}</span>
      </div>
    </div>

    <div class="two-col">
      <div>
        <div class="section-title">Knowledge Gaps</div>
        ${gaps.length ? gaps.map(r => {
          const gs = r.structured || {};
          return `
            <div class="gap-card">
              <div class="gap-topic">${gs.topic || r.title}</div>
              ${gs.score_percentage != null ? `<div class="gap-meta">Score: ${gs.score_percentage}%</div>` : ''}
              ${gs.evidence ? `<div class="gap-evidence">${gs.evidence}</div>` : ''}
            </div>
          `;
        }).join('') : emptyState('✅', 'No gaps recorded', 'Great work!')}

        <div class="section-title mt-16">Recent Assessments</div>
        ${assessments.length ? assessments.slice(0, 6).map(r => {
          const as2 = r.structured || {};
          return `
            <div class="record-card">
              <div class="record-title">${as2.assignment_name || r.title}</div>
              <div class="record-summary">
                ${as2.percentage != null ? as2.percentage + '%' : ''}
                ${as2.score != null ? ' (' + as2.score + '/' + (as2.points_possible || '?') + ' pts)' : ''}
              </div>
            </div>
          `;
        }).join('') : emptyState('📊', 'No assessments recorded yet')}
      </div>

      <div>
        <div class="section-title">Concept Mastery</div>
        ${mastery.length ? mastery.slice(0, 6).map(r => {
          const ms = r.structured || {};
          return `
            <div class="mastery-card">
              <div class="mastery-concept">${ms.concept || r.title}</div>
              ${ms.score_percentage != null ? `<div class="mastery-meta">${ms.score_percentage}%</div>` : ''}
            </div>
          `;
        }).join('') : emptyState('🎓', 'No mastery recorded yet')}

        <div class="section-title mt-16">Upcoming Deadlines</div>
        ${deadlines.length ? deadlines.map(r => {
          const ds = r.structured || {};
          const urg = deadlineUrgency(r.valid_until || ds.due_date);
          const days = daysUntil(r.valid_until || ds.due_date);
          const dateLabel = days !== null
            ? (days === 0 ? 'Today' : days < 0 ? 'Overdue' : `in ${days}d`)
            : formatDate(ds.due_date);
          return `
            <div class="deadline-card ${urg}">
              <div>
                <div class="deadline-name">${ds.assignment_name || r.title}</div>
              </div>
              <div class="deadline-date">${dateLabel}</div>
            </div>
          `;
        }).join('') : emptyState('📅', 'No upcoming deadlines')}
      </div>
    </div>
  `;
}

/* ===================================================================
   CAREER VIEW
   =================================================================== */
async function renderCareer() {
  setBreadcrumb(['Career']);
  setTopbarActions('');
  showSkeleton(2);

  let skills = [], interests = [], experience = [], goals = [];
  try {
    [skills, interests, experience, goals] = await Promise.all([
      api('/api/memory/records?domain=career&schema_type=skill&limit=30').then(r => r.records || []),
      api('/api/memory/records?domain=career&schema_type=career_interest&limit=20').then(r => r.records || []),
      api('/api/memory/records?domain=career&schema_type=work_experience&limit=20').then(r => r.records || []),
      api('/api/memory/records?domain=goals&limit=20').then(r => r.records || []),
    ]);
  } catch (e) {
    document.getElementById('content').innerHTML = `
      <div class="card"><p class="text-danger">Error: ${e.message}</p></div>
    `;
    return;
  }

  const content = document.getElementById('content');
  const allEmpty = !skills.length && !interests.length && !experience.length && !goals.length;

  if (allEmpty) {
    content.innerHTML = `
      <div class="card">
        ${emptyState('💼', 'No career information yet', 'Chat with your AI Study Buddy to add career goals and skills.')}
      </div>
    `;
    return;
  }

  content.innerHTML = `
    <div class="two-col">
      <div>
        ${skills.length ? `
          <div class="section-title">Skills</div>
          ${skills.map(r => {
            const s = r.structured || {};
            return `
              <div class="record-card">
                <div class="record-title">${s.name || r.title}</div>
                ${s.level ? `<div class="record-summary">Level: ${s.level}</div>` : ''}
                <div class="record-footer">
                  ${sourceBadge(r.source)}
                  ${verifiedBadge(r.verified_by_student)}
                </div>
              </div>
            `;
          }).join('')}
        ` : ''}

        ${interests.length ? `
          <div class="section-title mt-16">Career Interests</div>
          ${interests.map(r => {
            const s = r.structured || {};
            return `
              <div class="record-card">
                <div class="record-title">${s.field || r.title}</div>
                ${r.summary ? `<div class="record-summary">${r.summary}</div>` : ''}
              </div>
            `;
          }).join('')}
        ` : ''}
      </div>

      <div>
        ${experience.length ? `
          <div class="section-title">Work Experience</div>
          ${experience.map(r => {
            const s = r.structured || {};
            return `
              <div class="record-card">
                <div class="record-title">${s.role || r.title}</div>
                <div class="record-summary">${s.company || ''}</div>
              </div>
            `;
          }).join('')}
        ` : ''}

        ${goals.length ? `
          <div class="section-title mt-16">Goals</div>
          ${goals.map(r => {
            const s = r.structured || {};
            return `
              <div class="record-card">
                <div class="record-header">
                  <div class="record-title">${r.title || s.goal || 'Goal'}</div>
                  ${domainBadge(r.domain)}
                </div>
                ${r.summary ? `<div class="record-summary">${r.summary}</div>` : ''}
              </div>
            `;
          }).join('')}
        ` : ''}
      </div>
    </div>
  `;
}

/* ===================================================================
   PROFILE VIEW
   =================================================================== */
async function renderProfile() {
  setBreadcrumb(['Profile']);
  setTopbarActions('');
  showSkeleton(2);

  let allRecords = [];
  try {
    const domains = ['academic', 'career', 'profile', 'goals', 'interactions'];
    const results = await Promise.all(
      domains.map(d => api(`/api/memory/records?domain=${d}&limit=30`).then(r => r.records || []))
    );
    allRecords = results.flat();
  } catch (e) {
    document.getElementById('content').innerHTML = `
      <div class="card"><p class="text-danger">Error: ${e.message}</p></div>
    `;
    return;
  }

  if (!allRecords.length) {
    document.getElementById('content').innerHTML = `
      <div class="card">
        ${emptyState('🧠', 'Your AI doesn\'t know much about you yet', 'Sync Canvas or chat to build your profile.')}
      </div>
    `;
    return;
  }

  // Group by domain
  const grouped = {};
  allRecords.forEach(r => {
    const d = r.domain || 'other';
    if (!grouped[d]) grouped[d] = [];
    grouped[d].push(r);
  });

  const domainOrder = ['profile', 'academic', 'career', 'goals', 'interactions'];
  const content = document.getElementById('content');
  content.innerHTML = domainOrder
    .filter(d => grouped[d] && grouped[d].length)
    .map(d => `
      <div class="section-title">${d.charAt(0).toUpperCase() + d.slice(1)} (${grouped[d].length})</div>
      ${grouped[d].map(r => renderRecordCard(r)).join('')}
    `).join('');
}

function renderRecordCard(r) {
  const confidence = r.confidence || 0;
  const verifiedHtml = r.verified_by_student ? verifiedBadge(true) : `
    <button class="btn btn-secondary btn-sm" onclick="verifyRecord('${r.id}')">Verify</button>
  `;
  return `
    <div class="record-card">
      <div class="record-header">
        <div>
          <div class="record-title">${r.title || r.schema_type}</div>
          <div class="text-sm text-muted mt-4">${r.schema_type.replace(/_/g, ' ')}</div>
        </div>
        <div style="display:flex; gap:6px; align-items:center; flex-shrink:0">
          ${domainBadge(r.domain)}
          ${sourceBadge(r.source)}
        </div>
      </div>
      ${r.summary ? `<div class="record-summary">${r.summary}</div>` : ''}
      <div class="record-footer">
        ${confidenceBar(confidence)}
        ${verifiedHtml}
      </div>
    </div>
  `;
}

/* ===================================================================
   CANVAS SYNC
   =================================================================== */
function updateSyncStatus(text) {
  const el = document.getElementById('sync-status');
  if (el) el.textContent = text;
}

async function syncCanvas() {
  if (state.syncing) return;
  state.syncing = true;
  const btn = document.getElementById('sync-btn');
  if (btn) { btn.disabled = true; btn.textContent = 'Syncing…'; }
  updateSyncStatus('Syncing…');

  try {
    const result = await api('/api/agents/canvas-sync', { method: 'POST', body: {} });
    const sync = result.sync || {};
    state.lastSync = new Date();
    updateSyncStatus(`Synced: ${sync.saved || 0} records`);
    // Refresh current view
    await render();
  } catch (e) {
    updateSyncStatus('Sync failed');
    console.error('Canvas sync error:', e);
  } finally {
    state.syncing = false;
    if (btn) { btn.disabled = false; btn.textContent = 'Sync Canvas'; }
  }
}

/* ===================================================================
   VERIFY RECORD
   =================================================================== */
async function verifyRecord(id) {
  try {
    await api(`/api/memory/records/${id}/verify`, { method: 'POST' });
    await render();
  } catch (e) {
    console.error('Verify error:', e);
  }
}

/* ===================================================================
   DOM READY
   =================================================================== */
document.addEventListener('DOMContentLoaded', () => {
  // Sidebar navigation
  document.querySelectorAll('[data-view]').forEach(el => {
    el.addEventListener('click', e => {
      e.preventDefault();
      switchView(el.dataset.view);
    });
  });

  // Sync button
  const syncBtn = document.getElementById('sync-btn');
  if (syncBtn) syncBtn.addEventListener('click', syncCanvas);

  // Check for URL query param to pre-select a view
  const params = new URLSearchParams(window.location.search);
  const viewParam = params.get('view');
  if (viewParam) {
    switchView(viewParam);
  } else {
    render();
  }
});
