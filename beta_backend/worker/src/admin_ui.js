/**
 * Dynamic LISA Beta Administration Dashboard (served at /admin).
 * Strict dark contrast, zero fake statistics — all metrics come live from /api/v1/admin/*.
 */

export const ADMIN_HTML = `<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>LISA Beta Control Center — KITTY CORP</title>
<style>
  :root {
    --bg: #08060a;
    --surface: #110c12;
    --surface-2: #181119;
    --border: rgba(255, 255, 255, 0.08);
    --accent: #a61e3f;
    --accent-hi: #d1385e;
    --text: #f3ecee;
    --muted: #9c8c92;
    --ok: #3cd070;
    --warn: #f0ad4e;
    --err: #ff5c77;
  }
  * { box-sizing: border-box; margin: 0; padding: 0; }
  body {
    background: var(--bg);
    color: var(--text);
    font-family: "Inter", "Segoe UI", system-ui, -apple-system, sans-serif;
    font-size: 13px;
    line-height: 1.5;
    min-height: 100vh;
  }
  .mono { font-family: ui-monospace, SFMono-Regular, Consolas, monospace; font-size: 12px; }
  .shell { display: grid; grid-template-columns: 230px 1fr; min-height: 100vh; }
  .sidebar {
    background: var(--surface);
    border-right: 1px solid var(--border);
    padding: 20px 14px;
    display: flex;
    flex-direction: column;
    gap: 6px;
  }
  .brand { padding: 4px 10px 16px; border-bottom: 1px solid var(--border); margin-bottom: 8px; }
  .brand-kicker { font-size: 10px; letter-spacing: 0.14em; text-transform: uppercase; color: var(--accent-hi); font-weight: 700; }
  .brand-title { font-size: 16px; font-weight: 700; margin-top: 2px; }
  .nav-btn {
    appearance: none; background: transparent; border: 1px solid transparent; color: var(--muted);
    text-align: left; padding: 9px 12px; border-radius: 8px; cursor: pointer; font-size: 13px; font-weight: 500;
  }
  .nav-btn:hover { background: rgba(255,255,255,0.03); color: var(--text); }
  .nav-btn.active { background: rgba(166, 30, 63, 0.22); border-color: rgba(209, 56, 94, 0.45); color: #fff; }
  .sidebar-footer { margin-top: auto; padding-top: 12px; border-top: 1px solid var(--border); display: flex; flex-direction: column; gap: 8px; }
  .main { padding: 24px 28px; overflow-x: auto; }
  .topbar { display: flex; justify-content: space-between; align-items: center; margin-bottom: 20px; gap: 12px; flex-wrap: wrap; }
  .topbar h1 { font-size: 20px; font-weight: 700; }
  .grid-kpi { display: grid; grid-template-columns: repeat(auto-fill, minmax(185px, 1fr)); gap: 12px; margin-bottom: 20px; }
  .card {
    background: var(--surface);
    border: 1px solid var(--border);
    border-radius: 12px;
    padding: 14px 16px;
  }
  .kpi-label { font-size: 11px; text-transform: uppercase; letter-spacing: 0.07em; color: var(--muted); }
  .kpi-val { font-size: 22px; font-weight: 700; margin-top: 4px; font-variant-numeric: tabular-nums; }
  .kpi-sub { font-size: 11px; color: var(--muted); margin-top: 3px; }
  .section-title { font-size: 14px; font-weight: 600; margin-bottom: 10px; display: flex; align-items: center; justify-content: space-between; }
  table { width: 100%; border-collapse: collapse; font-size: 12px; }
  th { text-align: left; padding: 9px 10px; color: var(--muted); font-weight: 600; border-bottom: 1px solid var(--border); }
  td { padding: 9px 10px; border-bottom: 1px solid rgba(255,255,255,0.04); vertical-align: top; }
  .pill {
    display: inline-block; padding: 2px 8px; border-radius: 999px; font-size: 11px; font-weight: 600;
    border: 1px solid var(--border); background: var(--surface-2);
  }
  .pill.ok { color: var(--ok); border-color: rgba(60, 208, 112, 0.35); }
  .pill.warn { color: var(--warn); border-color: rgba(240, 173, 78, 0.35); }
  .pill.err { color: var(--err); border-color: rgba(255, 92, 119, 0.35); }
  .btn {
    appearance: none; border: 1px solid var(--border); background: var(--surface-2); color: var(--text);
    padding: 6px 11px; border-radius: 7px; font-size: 12px; cursor: pointer; font-weight: 500;
  }
  .btn:hover { border-color: var(--accent-hi); }
  .btn.primary { background: var(--accent); border-color: var(--accent); color: #fff; }
  .btn.primary:hover { background: var(--accent-hi); }
  .btn.danger { border-color: rgba(255, 92, 119, 0.5); color: var(--err); }
  .row { display: flex; gap: 8px; align-items: center; flex-wrap: wrap; }
  .input, select, textarea {
    background: var(--bg); border: 1px solid var(--border); color: var(--text);
    padding: 7px 10px; border-radius: 7px; font-size: 12px; font-family: inherit;
  }
  textarea { width: 100%; min-height: 80px; resize: vertical; }
  .auth-wrap {
    max-width: 400px; margin: 9vh auto; padding: 26px; background: var(--surface);
    border: 1px solid var(--border); border-radius: 14px; display: flex; flex-direction: column; gap: 12px;
  }
  .hidden { display: none !important; }
  .msg-bubble { padding: 10px 12px; border-radius: 9px; margin-bottom: 8px; background: var(--surface-2); border: 1px solid var(--border); }
  .msg-role { font-size: 11px; font-weight: 700; text-transform: uppercase; color: var(--accent-hi); margin-bottom: 3px; }
  .split-2 { display: grid; grid-template-columns: 1fr 1fr; gap: 16px; }
  @media (max-width: 860px) {
    .shell { grid-template-columns: 1fr; }
    .sidebar { flex-direction: row; overflow-x: auto; border-right: none; border-bottom: 1px solid var(--border); }
    .split-2 { grid-template-columns: 1fr; }
  }
</style>
</head>
<body>
  <div id="auth-view" class="auth-wrap">
    <div class="brand-kicker">KITTY CORP · LISA BETA</div>
    <h2 id="auth-heading">Administrator Sign In</h2>
    <p id="auth-sub" style="color:var(--muted);font-size:12px;">Authenticate to access the LISA Beta Control Center.</p>
    <input id="auth-user" class="input" type="text" placeholder="Admin username" autocomplete="username">
    <input id="auth-pass" class="input" type="password" placeholder="Password (min 10 chars for setup)" autocomplete="current-password">
    <input id="auth-setup-secret" class="input hidden" type="password" placeholder="ADMIN_SETUP_SECRET (initial setup only)">
    <div id="auth-msg" style="color:var(--err);font-size:12px;"></div>
    <button id="auth-btn" class="btn primary" type="button">Sign In</button>
    <button id="toggle-setup-btn" class="btn" type="button">Initial Admin Setup</button>
  </div>

  <div id="app-view" class="shell hidden">
    <aside class="sidebar">
      <div class="brand">
        <div class="brand-kicker">KITTY CORP · BETA</div>
        <div class="brand-title">LISA Admin</div>
      </div>
      <button class="nav-btn active" data-tab="overview">Overview</button>
      <button class="nav-btn" data-tab="users">Users &amp; Consent</button>
      <button class="nav-btn" data-tab="conversations">Conversations</button>
      <button class="nav-btn" data-tab="providers">AI Providers &amp; Router</button>
      <button class="nav-btn" data-tab="models">Models &amp; App Config</button>
      <button class="nav-btn" data-tab="training">Training Control</button>
      <button class="nav-btn" data-tab="monitoring">Monitoring &amp; Audit</button>
      <div class="sidebar-footer">
        <span id="admin-ident" class="mono" style="color:var(--muted);">admin</span>
        <button id="logout-btn" class="btn danger" type="button">Sign Out</button>
      </div>
    </aside>

    <main class="main">
      <div class="topbar">
        <h1 id="page-title">Overview</h1>
        <div class="row">
          <span id="global-status" class="mono" style="color:var(--muted);"></span>
          <button id="refresh-btn" class="btn" type="button">Refresh</button>
        </div>
      </div>
      <div id="tab-content"></div>
    </main>
  </div>

<script>
(function () {
  const API = location.origin;
  const TOKEN_KEY = 'lisa_beta_admin_token';
  let TOKEN = sessionStorage.getItem(TOKEN_KEY) || '';
  let setupMode = false;
  let activeTab = 'overview';

  const $ = (id) => document.getElementById(id);
  const esc = (v) => String(v == null ? '' : v).replace(/[&<>"']/g, (c) => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
  const el = (tag, attrs = {}, text = '') => {
    const node = document.createElement(tag);
    for (const [k, v] of Object.entries(attrs)) {
      if (k === 'class') node.className = v;
      else node.setAttribute(k, v);
    }
    if (text) node.textContent = text;
    return node;
  };

  async function api(path, opts = {}) {
    const headers = { 'Content-Type': 'application/json', ...(opts.headers || {}) };
    if (TOKEN) headers.Authorization = 'Bearer ' + TOKEN;
    const resp = await fetch(API + path, { ...opts, headers });
    if (resp.status === 401) {
      TOKEN = '';
      sessionStorage.removeItem(TOKEN_KEY);
      showAuth();
      throw new Error('Authentication expired');
    }
    const text = await resp.text();
    let data = {};
    try { data = text ? JSON.parse(text) : {}; } catch { data = { raw: text }; }
    if (!resp.ok) throw new Error(data.error || data.detail || ('HTTP ' + resp.status));
    return data;
  }

  function showAuth() {
    $('auth-view').classList.remove('hidden');
    $('app-view').classList.add('hidden');
  }

  function showApp(username) {
    $('auth-view').classList.add('hidden');
    $('app-view').classList.remove('hidden');
    $('admin-ident').textContent = username || 'admin';
    loadTab();
  }

  $('toggle-setup-btn').addEventListener('click', () => {
    setupMode = !setupMode;
    $('auth-setup-secret').classList.toggle('hidden', !setupMode);
    $('auth-heading').textContent = setupMode ? 'Initial Admin Setup' : 'Administrator Sign In';
    $('auth-btn').textContent = setupMode ? 'Create Admin Account' : 'Sign In';
    $('toggle-setup-btn').textContent = setupMode ? 'Back to Sign In' : 'Initial Admin Setup';
    $('auth-msg').textContent = '';
  });

  $('auth-btn').addEventListener('click', async () => {
    $('auth-msg').textContent = '';
    try {
      const username = $('auth-user').value.trim();
      const password = $('auth-pass').value;
      if (setupMode) {
        const setup_secret = $('auth-setup-secret').value;
        await api('/api/v1/auth/admin/setup', {
          method: 'POST',
          body: JSON.stringify({ username, password, setup_secret }),
        });
        setupMode = false;
        $('auth-setup-secret').classList.add('hidden');
      }
      const res = await api('/api/v1/auth/admin/login', {
        method: 'POST',
        body: JSON.stringify({ username, password }),
      });
      TOKEN = res.token;
      sessionStorage.setItem(TOKEN_KEY, TOKEN);
      showApp(res.admin?.username || username);
    } catch (e) {
      $('auth-msg').textContent = e.message;
    }
  });

  $('logout-btn').addEventListener('click', async () => {
    try { await api('/api/v1/auth/logout', { method: 'POST' }); } catch {}
    TOKEN = '';
    sessionStorage.removeItem(TOKEN_KEY);
    showAuth();
  });

  document.querySelectorAll('.nav-btn').forEach((btn) => {
    btn.addEventListener('click', () => {
      document.querySelectorAll('.nav-btn').forEach((b) => b.classList.remove('active'));
      btn.classList.add('active');
      activeTab = btn.dataset.tab;
      $('page-title').textContent = btn.textContent;
      loadTab();
    });
  });

  $('refresh-btn').addEventListener('click', () => loadTab());

  async function loadTab() {
    const root = $('tab-content');
    root.textContent = 'Loading...';
    $('global-status').textContent = '';
    try {
      if (activeTab === 'overview') await renderOverview(root);
      else if (activeTab === 'users') await renderUsers(root);
      else if (activeTab === 'conversations') await renderConversations(root);
      else if (activeTab === 'providers') await renderProviders(root);
      else if (activeTab === 'models') await renderModels(root);
      else if (activeTab === 'training') await renderTraining(root);
      else if (activeTab === 'monitoring') await renderMonitoring(root);
    } catch (e) {
      root.innerHTML = '';
      root.appendChild(el('div', { class: 'card', style: 'color:var(--err)' }, 'Error: ' + e.message));
    }
  }

  async function renderOverview(root) {
    const d = await api('/api/v1/admin/overview');
    root.innerHTML = '';
    const kpis = [
      ['Beta Users', d.total_users, 'Active: ' + d.active_users],
      ['Enrolled Devices', d.total_devices, 'A:' + d.platforms.android + ' · W:' + d.platforms.windows + ' · M:' + d.platforms.macos],
      ['Conversations', d.total_conversations, 'Messages: ' + d.total_messages],
      ['R2 Cloud Storage', (d.r2_total_bytes / 1024).toFixed(1) + ' KB', 'Objects: ' + d.r2_object_count],
      ['PC Sync Status', d.pc_sync_status, 'Pending jobs: ' + d.pending_sync_jobs],
      ['Training Dataset', d.eligible_training_records + ' eligible', 'Jobs: ' + d.training_jobs_count],
    ];
    const grid = el('div', { class: 'grid-kpi' });
    for (const [lbl, val, sub] of kpis) {
      const c = el('div', { class: 'card' });
      c.appendChild(el('div', { class: 'kpi-label' }, lbl));
      c.appendChild(el('div', { class: 'kpi-val' }, String(val)));
      c.appendChild(el('div', { class: 'kpi-sub' }, sub));
      grid.appendChild(c);
    }
    root.appendChild(grid);

    const svcCard = el('div', { class: 'card', style: 'margin-bottom:16px;' });
    svcCard.appendChild(el('div', { class: 'section-title' }, 'Service Health'));
    const row = el('div', { class: 'row' });
    for (const [k, v] of Object.entries(d.services || {})) {
      const ok = v === 'healthy' || v === 'ok' || v === true;
      row.appendChild(el('span', { class: 'pill ' + (ok ? 'ok' : 'warn') }, k + ': ' + v));
    }
    svcCard.appendChild(row);
    root.appendChild(svcCard);

    const actCard = el('div', { class: 'card' });
    actCard.appendChild(el('div', { class: 'section-title' }, 'Latest Audit & Backend Activity'));
    const tbl = el('table');
    tbl.innerHTML = '<thead><tr><th>Time</th><th>Actor</th><th>Action</th><th>Target</th></tr></thead>';
    const tb = el('tbody');
    for (const item of (d.recent_activity || [])) {
      const tr = el('tr');
      tr.appendChild(el('td', { class: 'mono' }, String(item.timestamp || '').slice(0, 19)));
      tr.appendChild(el('td', { class: 'mono' }, item.admin_id || ''));
      tr.appendChild(el('td', {}, item.action || ''));
      tr.appendChild(el('td', { class: 'mono' }, item.target || ''));
      tb.appendChild(tr);
    }
    if (!tb.children.length) {
      const tr = el('tr'); tr.innerHTML = '<td colspan="4" style="color:var(--muted)">No recorded events yet.</td>'; tb.appendChild(tr);
    }
    tbl.appendChild(tb);
    actCard.appendChild(tbl);
    root.appendChild(actCard);
  }

  async function renderUsers(root) {
    const data = await api('/api/v1/admin/users');
    root.innerHTML = '';
    const bar = el('div', { class: 'card row', style: 'margin-bottom:14px;' });
    const search = el('input', { class: 'input', placeholder: 'Search user...', id: 'u-search' });
    const plat = el('select', { id: 'u-plat' });
    plat.innerHTML = '<option value="">All Platforms</option><option value="android">Android</option><option value="windows">Windows</option><option value="macos">macOS</option>';
    const go = el('button', { class: 'btn primary', type: 'button' }, 'Filter');
    bar.append(search, plat, go);
    root.appendChild(bar);

    const card = el('div', { class: 'card' });
    const tbl = el('table');
    tbl.innerHTML = '<thead><tr><th>User</th><th>Status</th><th>Consent</th><th>Devices</th><th>Actions</th></tr></thead>';
    const tb = el('tbody');

    const fill = (users) => {
      tb.innerHTML = '';
      for (const u of users) {
        const tr = el('tr');
        tr.appendChild(el('td', {}, (u.display_name || 'Beta User') + ' (' + u.external_user_ref + ')'));
        tr.appendChild(el('td', {}, u.account_status));
        const cs = u.latest_consent ? (u.latest_consent.consent_status + ' (' + u.latest_consent.consent_policy_version + ')') : 'none';
        tr.appendChild(el('td', { class: 'mono' }, cs));
        tr.appendChild(el('td', { class: 'mono' }, (u.devices || []).map((d) => d.platform + '@' + d.app_version).join(', ') || 'none'));
        const actTd = el('td', { class: 'row' });
        const toggleBtn = el('button', { class: 'btn', type: 'button' }, u.account_status === 'suspended' ? 'Reactivate' : 'Suspend');
        toggleBtn.addEventListener('click', async () => {
          await api('/api/v1/admin/users/' + encodeURIComponent(u.id), {
            method: 'PATCH',
            body: JSON.stringify({ account_status: u.account_status === 'suspended' ? 'active' : 'suspended' }),
          });
          loadTab();
        });
        actTd.appendChild(toggleBtn);
        tr.appendChild(actTd);
        tb.appendChild(tr);
      }
      if (!tb.children.length) {
        const tr = el('tr'); tr.innerHTML = '<td colspan="5" style="color:var(--muted)">No beta users found.</td>'; tb.appendChild(tr);
      }
    };
    fill(data.users || []);
    go.addEventListener('click', async () => {
      const q = new URLSearchParams();
      if (search.value.trim()) q.set('search', search.value.trim());
      if (plat.value) q.set('platform', plat.value);
      const res = await api('/api/v1/admin/users?' + q.toString());
      fill(res.users || []);
    });
    tbl.appendChild(tb);
    card.appendChild(tbl);
    root.appendChild(card);

    // Deletion Requests table
    const delCard = el('div', { class: 'card', style: 'margin-top:16px;' });
    delCard.appendChild(el('div', { class: 'section-title' }, 'Deletion Requests'));
    const dtbl = el('table');
    dtbl.innerHTML = '<thead><tr><th>ID</th><th>User</th><th>Scope</th><th>Status</th><th>Requested</th></tr></thead>';
    const dtb = el('tbody');
    for (const r of (data.deletion_requests || [])) {
      const tr = el('tr');
      tr.appendChild(el('td', { class: 'mono' }, String(r.id || '').slice(0, 8)));
      tr.appendChild(el('td', { class: 'mono' }, String(r.user_id || '').slice(0, 8)));
      tr.appendChild(el('td', {}, r.scope || 'all'));
      tr.appendChild(el('td', {}, r.status || 'pending'));
      tr.appendChild(el('td', { class: 'mono' }, String(r.requested_at || '').slice(0, 19)));
      dtb.appendChild(tr);
    }
    if (!dtb.children.length) {
      const tr = el('tr'); tr.innerHTML = '<td colspan="5" style="color:var(--muted)">No deletion requests.</td>'; dtb.appendChild(tr);
    }
    dtbl.appendChild(dtb);
    delCard.appendChild(dtbl);
    root.appendChild(delCard);
  }

  async function renderConversations(root) {
    const res = await api('/api/v1/admin/conversations');
    root.innerHTML = '';
    const bar = el('div', { class: 'card row', style: 'margin-bottom:14px;' });
    const search = el('input', { class: 'input', placeholder: 'Search conversation / model / user...', id: 'c-search', style: 'min-width:220px;' });
    const plat = el('select', { id: 'c-plat' });
    plat.innerHTML = '<option value="">All Platforms</option><option value="android">Android</option><option value="windows">Windows</option><option value="macos">macOS</option><option value="web">Web</option>';
    const go = el('button', { class: 'btn primary', type: 'button' }, 'Filter');
    bar.append(search, plat, go);
    root.appendChild(bar);

    const split = el('div', { class: 'split-2' });
    const left = el('div', { class: 'card' });
    const countHdr = el('div', { class: 'section-title' }, 'Conversation Archive (' + (res.conversations || []).length + ')');
    left.appendChild(countHdr);
    const right = el('div', { class: 'card' });
    right.appendChild(el('div', { class: 'section-title' }, 'Conversation Inspector'));
    const detail = el('div', {}, 'Select a conversation to view messages.');
    right.appendChild(detail);

    const tbl = el('table');
    tbl.innerHTML = '<thead><tr><th>ID</th><th>Platform</th><th>Model</th><th>Msgs</th><th>Training</th><th></th></tr></thead>';
    const tb = el('tbody');
    const fillConvs = (items) => {
      tb.innerHTML = '';
      countHdr.textContent = 'Conversation Archive (' + items.length + ')';
      for (const c of items) {
        const tr = el('tr');
        tr.appendChild(el('td', { class: 'mono' }, String(c.conversation_id || '').slice(0, 14)));
        tr.appendChild(el('td', {}, c.platform));
        tr.appendChild(el('td', { class: 'mono' }, c.model));
        tr.appendChild(el('td', {}, String(c.message_count || 0)));
        tr.appendChild(el('td', {}, c.excluded_from_training ? 'Excluded' : 'Eligible'));
        const btnTd = el('td', { class: 'row' });
        const viewBtn = el('button', { class: 'btn', type: 'button' }, 'Inspect');
        viewBtn.addEventListener('click', async () => {
          try {
            const qUser = c.user_id ? ('?user_id=' + encodeURIComponent(c.user_id)) : '';
            const full = await api('/api/v1/admin/conversations/' + encodeURIComponent(c.conversation_id) + qUser);
            detail.innerHTML = '';
            const acts = el('div', { class: 'row', style: 'margin-bottom:12px;' });
            const exBtn = el('button', { class: 'btn', type: 'button' }, full.index?.excluded_from_training ? 'Include in Training' : 'Exclude from Training');
            exBtn.addEventListener('click', async () => {
              await api('/api/v1/admin/conversations/' + encodeURIComponent(c.conversation_id) + qUser, {
                method: 'PATCH',
                body: JSON.stringify({ excluded_from_training: !full.index?.excluded_from_training, review_status: 'reviewed' }),
              });
              loadTab();
            });
            const expBtn = el('button', { class: 'btn', type: 'button' }, 'Export JSON');
            expBtn.addEventListener('click', () => {
              const blob = new Blob([JSON.stringify(full.record || full.index || {}, null, 2)], { type: 'application/json' });
              const a = document.createElement('a');
              a.href = URL.createObjectURL(blob);
              a.download = String(c.conversation_id || 'conversation').replace(/[^a-zA-Z0-9_-]/g, '_') + '.json';
              a.click();
              URL.revokeObjectURL(a.href);
            });
            const delBtn = el('button', { class: 'btn danger', type: 'button' }, 'Delete');
            delBtn.addEventListener('click', async () => {
              await api('/api/v1/admin/conversations/' + encodeURIComponent(c.conversation_id) + qUser, { method: 'DELETE' });
              loadTab();
            });
            acts.append(exBtn, expBtn, delBtn);
            detail.appendChild(acts);
            for (const m of (full.record?.messages || [])) {
              const b = el('div', { class: 'msg-bubble' });
              b.appendChild(el('div', { class: 'msg-role' }, (m.role || 'user') + ' · ' + String(m.timestamp || '').slice(0, 19)));
              b.appendChild(el('div', {}, m.content || ''));
              detail.appendChild(b);
            }
          } catch (e) {
            $('global-status').textContent = 'Error: ' + e.message;
          }
        });
        btnTd.appendChild(viewBtn);
        tr.appendChild(btnTd);
        tb.appendChild(tr);
      }
      if (!tb.children.length) {
        const tr = el('tr'); tr.innerHTML = '<td colspan="6" style="color:var(--muted)">No archived conversations found.</td>'; tb.appendChild(tr);
      }
    };
    fillConvs(res.conversations || []);
    go.addEventListener('click', async () => {
      try {
        const q = new URLSearchParams();
        if (search.value.trim()) q.set('search', search.value.trim());
        if (plat.value) q.set('platform', plat.value);
        const filtered = await api('/api/v1/admin/conversations?' + q.toString());
        fillConvs(filtered.conversations || []);
      } catch (e) {
        $('global-status').textContent = 'Filter error: ' + e.message;
      }
    });
    tbl.appendChild(tb);
    left.appendChild(tbl);
    split.append(left, right);
    root.appendChild(split);
  }

  async function renderProviders(root) {
    const data = await api('/api/v1/admin/providers');
    root.innerHTML = '';
    for (const p of (data.providers || [])) {
      const card = el('div', { class: 'card', style: 'margin-bottom:12px;' });
      const hdr = el('div', { class: 'section-title' });
      const title = el('span', {}, '#' + p.priority + ' · ' + p.provider_name.toUpperCase());
      const badgeCls = p.health_status === 'healthy' ? 'ok' : (p.health_status === 'open' || p.maintenance_disabled ? 'err' : 'warn');
      const badge = el('span', { class: 'pill ' + badgeCls }, p.maintenance_disabled ? 'maintenance' : p.health_status);
      hdr.append(title, badge);
      card.appendChild(hdr);

      const m = p.metrics || {};
      const avgLat = m.request_count ? Math.round((m.total_latency_ms || 0) / m.request_count) : 0;
      const errRate = m.request_count ? (((m.error_count || 0) / m.request_count) * 100).toFixed(1) : '0.0';
      card.appendChild(el('div', { class: 'mono', style: 'color:var(--muted);margin-bottom:10px;' },
        'Req: ' + (m.request_count || 0) + ' | Errors: ' + errRate + '% | Avg Latency: ' + avgLat + 'ms | Tokens: ' + ((m.prompt_tokens || 0) + (m.completion_tokens || 0))
      ));

      const grid = el('div', { class: 'row', style: 'gap:10px;' });
      const prioInp = el('input', { class: 'input', type: 'number', value: String(p.priority), style: 'width:70px;' });
      const modelInp = el('input', { class: 'input', type: 'text', value: p.model_id, style: 'width:240px;' });
      const toInp = el('input', { class: 'input', type: 'number', value: String(p.timeout_ms), style: 'width:95px;' });
      const keyInp = el('input', { class: 'input', type: 'password', placeholder: p.key_mask ? ('Saved ' + p.key_mask + ' (enter to replace)') : 'Enter fresh API key (write-only)', style: 'width:250px;' });

      const saveBtn = el('button', { class: 'btn primary', type: 'button' }, 'Save');
      saveBtn.addEventListener('click', async () => {
        const body = { priority: Number(prioInp.value), model_id: modelInp.value.trim(), timeout_ms: Number(toInp.value) };
        if (keyInp.value.trim()) body.api_key = keyInp.value.trim();
        await api('/api/v1/admin/providers/' + encodeURIComponent(p.provider_name), { method: 'PUT', body: JSON.stringify(body) });
        $('global-status').textContent = 'Updated ' + p.provider_name;
        loadTab();
      });

      const toggleEn = el('button', { class: 'btn', type: 'button' }, p.enabled ? 'Disable' : 'Enable');
      toggleEn.addEventListener('click', async () => {
        await api('/api/v1/admin/providers/' + encodeURIComponent(p.provider_name), {
          method: 'PUT', body: JSON.stringify({ enabled: !p.enabled }),
        });
        loadTab();
      });

      const maintBtn = el('button', { class: 'btn', type: 'button' }, p.maintenance_disabled ? 'Restore Active' : 'Maintenance Off');
      maintBtn.addEventListener('click', async () => {
        await api('/api/v1/admin/providers/' + encodeURIComponent(p.provider_name), {
          method: 'PUT', body: JSON.stringify({ maintenance_disabled: !p.maintenance_disabled }),
        });
        loadTab();
      });

      const testBtn = el('button', { class: 'btn', type: 'button' }, 'Test Connection');
      testBtn.addEventListener('click', async () => {
        const res = await api('/api/v1/admin/providers/' + encodeURIComponent(p.provider_name) + '/test', { method: 'POST' });
        $('global-status').textContent = res.ok ? (p.provider_name + ' OK (' + res.latencyMs + 'ms)') : (p.provider_name + ' failed: ' + res.error);
        loadTab();
      });

      grid.append(el('span', {}, 'Prio:'), prioInp, el('span', {}, 'Model:'), modelInp, el('span', {}, 'Timeout(ms):'), toInp, keyInp, saveBtn, toggleEn, maintBtn, testBtn);
      card.appendChild(grid);
      root.appendChild(card);
    }

    const fCard = el('div', { class: 'card' });
    fCard.appendChild(el('div', { class: 'section-title' }, 'Recent Failover Events'));
    const ftbl = el('table');
    ftbl.innerHTML = '<thead><tr><th>Time</th><th>From</th><th>To</th><th>Status</th><th>Reason</th></tr></thead>';
    const ftb = el('tbody');
    for (const ev of (data.failover_events || [])) {
      const tr = el('tr');
      tr.appendChild(el('td', { class: 'mono' }, String(ev.created_at || '').slice(0, 19)));
      tr.appendChild(el('td', {}, ev.from_provider));
      tr.appendChild(el('td', {}, ev.to_provider || '-'));
      tr.appendChild(el('td', { class: 'mono' }, String(ev.status_code || '')));
      tr.appendChild(el('td', {}, ev.reason || ''));
      ftb.appendChild(tr);
    }
    if (!ftb.children.length) {
      const tr = el('tr'); tr.innerHTML = '<td colspan="5" style="color:var(--muted)">No failover events recorded.</td>'; ftb.appendChild(tr);
    }
    ftbl.appendChild(ftb);
    fCard.appendChild(ftbl);
    root.appendChild(fCard);
  }

  async function renderModels(root) {
    const [mRes, sRes] = await Promise.all([api('/api/v1/admin/models'), api('/api/v1/admin/settings')]);
    root.innerHTML = '';
    const active = (mRes.models || []).find((m) => m.is_active) || {};
    const cfg = active.configuration || {};

    const mCard = el('div', { class: 'card', style: 'margin-bottom:16px;' });
    mCard.appendChild(el('div', { class: 'section-title' }, 'Active Model & Prompt Configuration (v' + (active.version || 1) + ')'));
    const provSel = el('input', { class: 'input', value: active.provider || 'groq' });
    const modInp = el('input', { class: 'input', value: active.model_name || 'llama-3.3-70b-versatile', style: 'width:260px;' });
    const tempInp = el('input', { class: 'input', type: 'number', step: '0.1', value: String(cfg.temperature ?? 0.7), style: 'width:80px;' });
    const tokInp = el('input', { class: 'input', type: 'number', value: String(cfg.max_tokens ?? 1024), style: 'width:95px;' });
    const sysPrompt = el('textarea', {}, cfg.system_prompt || '');
    const saveModelBtn = el('button', { class: 'btn primary', type: 'button', style: 'margin-top:8px;' }, 'Save New Config Version');
    saveModelBtn.addEventListener('click', async () => {
      await api('/api/v1/admin/models', {
        method: 'POST',
        body: JSON.stringify({
          provider: provSel.value.trim(),
          model_name: modInp.value.trim(),
          configuration: { temperature: Number(tempInp.value), max_tokens: Number(tokInp.value), system_prompt: sysPrompt.value },
        }),
      });
      loadTab();
    });
    const row = el('div', { class: 'row', style: 'margin-bottom:10px;' });
    row.append(el('span', {}, 'Provider:'), provSel, el('span', {}, 'Model:'), modInp, el('span', {}, 'Temp:'), tempInp, el('span', {}, 'Max Tokens:'), tokInp);
    mCard.append(row, sysPrompt, saveModelBtn);
    root.appendChild(mCard);

    const sCard = el('div', { class: 'card', style: 'margin-bottom:16px;' });
    sCard.appendChild(el('div', { class: 'section-title' }, 'Application & Compatibility Settings'));
    const st = sRes.settings || {};
    const minVer = el('input', { class: 'input', value: st.min_supported_version || '1.0.0' });
    const polVer = el('input', { class: 'input', value: st.consent_policy_version || '2026-11-30.v1' });
    const rpm = el('input', { class: 'input', type: 'number', value: String(st.rate_limit_rpm || 60), style: 'width:90px;' });
    const retDays = el('input', { class: 'input', type: 'number', value: String(st.retention_days || 90), style: 'width:90px;' });
    const maint = el('select', {});
    maint.innerHTML = '<option value="false">Normal</option><option value="true">Maintenance Mode</option>';
    maint.value = st.maintenance_mode ? 'true' : 'false';
    const saveSetBtn = el('button', { class: 'btn primary', type: 'button' }, 'Save App Settings');
    saveSetBtn.addEventListener('click', async () => {
      try {
        await api('/api/v1/admin/settings', {
          method: 'PUT',
          body: JSON.stringify({
            min_supported_version: minVer.value.trim(),
            consent_policy_version: polVer.value.trim(),
            rate_limit_rpm: Number(rpm.value),
            retention_days: Number(retDays.value),
            maintenance_mode: maint.value === 'true',
          }),
        });
        $('global-status').textContent = 'App settings saved.';
        loadTab();
      } catch (e) {
        $('global-status').textContent = 'Error: ' + e.message;
      }
    });
    const sRow = el('div', { class: 'row' });
    sRow.append(el('span', {}, 'Min App Version:'), minVer, el('span', {}, 'Consent Policy:'), polVer, el('span', {}, 'RPM:'), rpm, el('span', {}, 'Retention(d):'), retDays, maint, saveSetBtn);
    sCard.appendChild(sRow);
    root.appendChild(sCard);

    const hCard = el('div', { class: 'card' });
    hCard.appendChild(el('div', { class: 'section-title' }, 'Model Config History & Rollback'));
    const tbl = el('table');
    tbl.innerHTML = '<thead><tr><th>Ver</th><th>Provider</th><th>Model</th><th>Status</th><th></th></tr></thead>';
    const tb = el('tbody');
    for (const m of (mRes.models || [])) {
      const tr = el('tr');
      tr.appendChild(el('td', { class: 'mono' }, 'v' + m.version));
      tr.appendChild(el('td', {}, m.provider));
      tr.appendChild(el('td', { class: 'mono' }, m.model_name));
      tr.appendChild(el('td', {}, m.is_active ? 'Active' : 'Archived'));
      const td = el('td', {});
      if (!m.is_active) {
        const rb = el('button', { class: 'btn', type: 'button' }, 'Rollback');
        rb.addEventListener('click', async () => {
          await api('/api/v1/admin/models/rollback', { method: 'POST', body: JSON.stringify({ version: m.version }) });
          loadTab();
        });
        td.appendChild(rb);
      }
      tr.appendChild(td);
      tb.appendChild(tr);
    }
    tbl.appendChild(tb);
    hCard.appendChild(tbl);
    root.appendChild(hCard);
  }

  async function renderTraining(root) {
    const t = await api('/api/v1/admin/training');
    root.innerHTML = '';
    const kpis = el('div', { class: 'grid-kpi' });
    for (const [l, v] of [
      ['Collected Conversations', t.total_conversations],
      ['Eligible Training Records', t.eligible_records],
      ['Pending Sync Jobs', t.pending_sync_jobs],
      ['Dataset Versions', (t.dataset_versions || []).length],
    ]) {
      const c = el('div', { class: 'card' });
      c.appendChild(el('div', { class: 'kpi-label' }, l));
      c.appendChild(el('div', { class: 'kpi-val' }, String(v)));
      kpis.appendChild(c);
    }
    root.appendChild(kpis);

    const ctrl = el('div', { class: 'card row', style: 'margin-bottom:16px;' });
    const prepBtn = el('button', { class: 'btn primary', type: 'button' }, '1. Prepare Clean Dataset (JSONL)');
    const evalBtn = el('button', { class: 'btn', type: 'button' }, '2. Generate Evaluation Split');
    const trainBtn = el('button', { class: 'btn', type: 'button' }, '3. Queue Controlled Training Job (Requires Approval)');
    prepBtn.addEventListener('click', async () => {
      await api('/api/v1/admin/training', { method: 'POST', body: JSON.stringify({ action: 'prepare_dataset' }) });
      loadTab();
    });
    evalBtn.addEventListener('click', async () => {
      await api('/api/v1/admin/training', { method: 'POST', body: JSON.stringify({ action: 'evaluate' }) });
      loadTab();
    });
    trainBtn.addEventListener('click', async () => {
      await api('/api/v1/admin/training', { method: 'POST', body: JSON.stringify({ action: 'start_training_job' }) });
      loadTab();
    });
    ctrl.append(prepBtn, evalBtn, trainBtn);
    root.appendChild(ctrl);

    const jCard = el('div', { class: 'card' });
    jCard.appendChild(el('div', { class: 'section-title' }, 'Training & Preparation Jobs'));
    const tbl = el('table');
    tbl.innerHTML = '<thead><tr><th>Type</th><th>Status</th><th>Dataset</th><th>Records</th><th>Actions</th></tr></thead>';
    const tb = el('tbody');
    for (const j of (t.jobs || [])) {
      const tr = el('tr');
      tr.appendChild(el('td', {}, j.job_type));
      tr.appendChild(el('td', {}, j.status));
      tr.appendChild(el('td', { class: 'mono' }, j.dataset_version || '-'));
      tr.appendChild(el('td', {}, String(j.records_processed || 0)));
      const td = el('td', { class: 'row' });
      if (j.status === 'awaiting_approval') {
        const appBtn = el('button', { class: 'btn primary', type: 'button' }, 'Approve');
        appBtn.addEventListener('click', async () => {
          await api('/api/v1/admin/training', { method: 'POST', body: JSON.stringify({ action: 'approve_job', job_id: j.id }) });
          loadTab();
        });
        td.appendChild(appBtn);
      }
      tr.appendChild(td);
      tb.appendChild(tr);
    }
    if (!tb.children.length) {
      const tr = el('tr'); tr.innerHTML = '<td colspan="5" style="color:var(--muted)">No training jobs created yet.</td>'; tb.appendChild(tr);
    }
    tbl.appendChild(tb);
    jCard.appendChild(tbl);
    root.appendChild(jCard);
  }

  async function renderMonitoring(root) {
    const [m, logs] = await Promise.all([api('/api/v1/admin/monitoring'), api('/api/v1/admin/audit-logs')]);
    root.innerHTML = '';
    const card = el('div', { class: 'card', style: 'margin-bottom:16px;' });
    card.appendChild(el('div', { class: 'section-title' }, 'Infrastructure & Tunnel Health'));
    const pre = el('pre', { class: 'mono', style: 'white-space:pre-wrap;color:var(--text);' }, JSON.stringify(m, null, 2));
    card.appendChild(pre);
    root.appendChild(card);

    const lCard = el('div', { class: 'card' });
    lCard.appendChild(el('div', { class: 'section-title' }, 'Admin Audit Logs'));
    const tbl = el('table');
    tbl.innerHTML = '<thead><tr><th>Timestamp</th><th>Admin</th><th>Action</th><th>Target</th></tr></thead>';
    const tb = el('tbody');
    for (const l of (logs.audit_logs || [])) {
      const tr = el('tr');
      tr.appendChild(el('td', { class: 'mono' }, String(l.timestamp || '').slice(0, 19)));
      tr.appendChild(el('td', { class: 'mono' }, l.admin_id));
      tr.appendChild(el('td', {}, l.action));
      tr.appendChild(el('td', { class: 'mono' }, l.target));
      tb.appendChild(tr);
    }
    tbl.appendChild(tb);
    lCard.appendChild(tbl);
    root.appendChild(lCard);
  }

  if (TOKEN) {
    api('/api/v1/auth/admin/me').then((me) => showApp(me.username)).catch(() => showAuth());
  } else {
    showAuth();
  }
})();
</script>
</body>
</html>`;
