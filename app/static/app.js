'use strict';
/* Tasker web app. No build step. All text is inserted with textContent. */

const $ = (sel, el = document) => el.querySelector(sel);
const state = {
  tag: '', q: '', sort: 'order', dir: 1, rows: [], tags: [], detail: null,
  conv: null, convs: [], chatBusy: false,
  area: savedArea(),
};

// Which list is showing, Home or Work. Each browser remembers its own choice.
function savedArea() { try { return localStorage.getItem('tracker-area') === 'work' ? 'work' : 'home'; } catch (_) { return 'home'; } }
function setArea(area) {
  state.area = area; state.tag = '';
  try { localStorage.setItem('tracker-area', area); } catch (_) { /* not remembered */ }
  drawAreaSwitch();
  if (route().name === 'detail') location.hash = '#/'; else render();
}
function drawAreaSwitch() {
  document.querySelectorAll('.areaswitch button').forEach((b) => b.setAttribute('aria-pressed', String(b.dataset.area === state.area)));
}

// Let a textarea grow to fit all its text (no fixed height, no inner scrolling).
function grow(el) {
  const fit = () => { el.style.height = 'auto'; el.style.height = el.scrollHeight + 2 + 'px'; };
  el.addEventListener('input', fit);
  if (window.ResizeObserver) new ResizeObserver(() => { if (el.scrollHeight && Math.abs(el.scrollHeight + 2 - el.offsetHeight) > 3) fit(); }).observe(el);
  setTimeout(fit, 0);
}

function h(tag, attrs, ...kids) {
  const el = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs || {})) {
    if (v === false || v == null) continue;
    if (k === 'class') el.className = v;
    else if (k.startsWith('on')) el.addEventListener(k.slice(2), v);
    else if (v === true) el.setAttribute(k, '');
    else el.setAttribute(k, v);
  }
  for (const kid of kids.flat()) {
    if (kid == null || kid === false) continue;
    el.append(kid.nodeType ? kid : document.createTextNode(String(kid)));
  }
  return el;
}

async function api(method, path, body) {
  const res = await fetch('/ui' + path, {
    method,
    headers: { 'Content-Type': 'application/json', 'X-Requested-With': 'tracker' },
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  let data = {};
  try { data = await res.json(); } catch (_) { /* empty body */ }
  if (res.status === 401 && data.error === 'signed_out') location.reload();   // shows the sign-in page
  if (!res.ok) {
    const err = new Error(data.message || `Request failed (${res.status})`);
    err.status = res.status; err.data = data;
    throw err;
  }
  return data;
}

let toastTimer;
function toast(msg) {
  const t = $('#toast');
  t.textContent = msg; t.classList.add('show');
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => t.classList.remove('show'), 4500);
}
const fail = (e) => toast(e.message || String(e));

function fmt(ts) {
  const d = new Date(ts);
  return isNaN(d) ? ts : d.toLocaleString([], { dateStyle: 'medium', timeStyle: 'short' });
}
function ago(ts) {
  const days = Math.floor((Date.now() - new Date(ts).getTime()) / 86400000);
  if (days <= 0) return 'today';
  if (days === 1) return 'yesterday';
  return `${days} days ago`;
}

/* ------------------------------------------------------------ dialogs */
function modal({ title, body, ok = 'Save', danger = false }) {
  const dlg = $('#dlg');
  dlg.replaceChildren();
  return new Promise((resolve) => {
    const form = h('form', { method: 'dialog', class: 'modal' },
      h('h2', {}, title), body,
      h('div', { class: 'row end' },
        h('button', { type: 'button', class: 'btn', onclick: () => dlg.close('cancel') }, 'Cancel'),
        h('button', { class: 'btn ' + (danger ? 'danger' : 'primary'), value: 'ok' }, ok)));
    dlg.append(form);
    dlg.onclose = () => resolve(dlg.returnValue === 'ok');
    dlg.returnValue = '';
    dlg.showModal();
  });
}
async function askText(title, label, initial = '') {
  const input = h('input', { type: 'text', value: initial, required: true, 'aria-label': label, maxlength: 200 });
  const ok = await modal({ title, body: h('div', {}, h('label', {}, label), input) });
  return ok ? input.value.trim() : null;
}
async function confirmDlg(message, ok = 'Delete') {
  return modal({ title: 'Are you sure?', body: h('p', {}, message), ok, danger: true });
}

/* ------------------------------------------------------------- shell */
function buildShell() {
  const app = $('#app');
  app.replaceChildren(
    h('div', { class: 'wrap' },
      h('header', { class: 'top' },
        h('h1', {}, h('a', { href: '#/', class: 'brand' }, h('img', { src: '/static/logo.svg', alt: '', width: 36, height: 36 }), 'Tasker')),
        h('div', { class: 'areaswitch', role: 'group', 'aria-label': 'Which projects to show' },
          ['home', 'work'].map((a) => h('button', { type: 'button', 'data-area': a, 'aria-pressed': String(state.area === a), onclick: () => setArea(a) }, a === 'home' ? 'Home' : 'Work'))),
        h('input', { type: 'search', class: 'search', id: 'search', placeholder: 'Search projects', 'aria-label': 'Search projects',
          oninput: debounce((e) => { state.q = e.target.value.trim(); if (route().name === 'list') showList(); }, 250) }),
        h('nav', {},
          h('button', { class: 'btn primary', onclick: newProject }, '+ New project'),
          h('button', { class: 'btn', title: 'Paste or upload what an AI gave you', onclick: uploadUpdate }, 'Upload AI update'),
          h('button', { class: 'btn', onclick: () => toggleChat(true) }, 'Chat'),
          h('button', { class: 'btn', 'aria-label': 'Switch between dark and light theme', title: 'Dark / light', onclick: () => window.toggleTheme() }, 'Theme'),
          h('a', { class: 'btn', href: '#/archive', style: 'display:inline-flex;align-items:center;text-decoration:none;color:inherit' }, 'Archive'),
          h('a', { class: 'btn', href: '#/settings', style: 'display:inline-flex;align-items:center;text-decoration:none;color:inherit' }, 'Settings'))),
      h('main', { id: 'main' })),
    h('aside', { id: 'chat', 'aria-label': 'Chat' }));
}
function debounce(fn, ms) { let t; return (...a) => { clearTimeout(t); t = setTimeout(() => fn(...a), ms); }; }

function route() {
  const hash = location.hash || '#/';
  let m;
  if ((m = hash.match(/^#\/p\/(\d+)$/))) return { name: 'detail', id: Number(m[1]) };
  if (hash === '#/archive') return { name: 'archive' };
  if (hash === '#/settings') return { name: 'settings' };
  return { name: 'list' };
}
function render() {
  const r = route();
  if (r.name === 'detail' && $('#chat').classList.contains('open') && !(state.conv && state.conv.project_id === r.id)) useProjectConv(r.id).then(drawChat);
  $('#search').style.display = r.name === 'list' ? '' : 'none';
  ({ list: showList, detail: () => showDetail(r.id), archive: showArchive, settings: showSettings })[r.name]();
}

/* -------------------------------------------------------------- list */
async function showList() {
  const main = $('#main');
  try {
    const params = new URLSearchParams({ sort: 'order', limit: '500', area: state.area });
    if (state.tag) params.set('tag', state.tag);
    if (state.q) params.set('q', state.q);
    const [res, tags] = await Promise.all([api('GET', '/projects?' + params), api('GET', '/tags?area=' + state.area)]);
    state.rows = res.projects; state.tags = tags.tags;
  } catch (e) { fail(e); return; }
  if (state.tag && !state.tags.some((t) => t.name.toLowerCase() === state.tag.toLowerCase())) state.tag = '';
  main.replaceChildren(chipBar(), tableView(), cardView());
  if (!state.rows.length) main.append(h('div', { class: 'empty panel' },
    state.q || state.tag ? 'No projects match.' : `No ${state.area === 'work' ? 'Work' : 'Home'} projects yet. Use "+ New project" or ask the chat to plan one with you.`));
}

function chipBar() {
  const chip = (label, value) => h('button', { class: 'chip', 'aria-pressed': String(state.tag === value),
    onclick: () => { state.tag = value; showList(); } }, label);
  return h('div', { class: 'chips' }, chip('All', ''), state.tags.map((t) => chip(t.name, t.name)));
}

function sortedRows() {
  const rows = [...state.rows];
  const key = { name: (p) => p.name.toLowerCase(), tag: (p) => (p.tags[0] || '').toLowerCase(),
    progress: (p) => p.stage_number / p.stage_count }[state.sort];
  if (key) rows.sort((a, b) => (key(a) < key(b) ? -1 : key(a) > key(b) ? 1 : 0) * state.dir);
  return rows;
}
const canReorder = () => state.sort === 'order';

async function reorderTo(ids) {
  try { await api('POST', '/projects/reorder', { ids }); await showList(); } catch (e) { fail(e); }
}
function moveBy(id, delta) {
  const ids = state.rows.map((p) => p.id);
  const i = ids.indexOf(id), j = i + delta;
  if (j < 0 || j >= ids.length) return;
  [ids[i], ids[j]] = [ids[j], ids[i]];
  reorderTo(ids);
}

function sortHead(label, key) {
  const active = state.sort === key;
  return h('button', { onclick: () => {
    if (state.sort === key) state.dir = -state.dir; else { state.sort = key; state.dir = 1; }
    showList();
  } }, label + (active ? (state.dir === 1 ? ' ↑' : ' ↓') : ''));
}

function tableView() {
  const head = h('div', { class: 'grid head' },
    h('button', { title: 'Back to your own order', onclick: () => { state.sort = 'order'; state.dir = 1; showList(); } }, state.sort === 'order' ? 'Order ✓' : 'Order'),
    sortHead('Project', 'name'), sortHead('Category', 'tag'), h('span', {}, 'Stage'), sortHead('Progress', 'progress'),
    h('span', {}, 'Next step'), h('span', {}, 'Status'));
  const body = sortedRows().map((p) => {
    const row = h('div', { class: 'grid', draggable: canReorder() ? 'true' : null },
      canReorder()
        ? h('span', { class: 'ord' },
          h('button', { 'aria-label': `Move ${p.name} up`, onclick: () => moveBy(p.id, -1) }, '▲'),
          h('button', { 'aria-label': `Move ${p.name} down`, onclick: () => moveBy(p.id, 1) }, '▼'))
        : h('span', {}),
      h('a', { class: 'name', href: '#/p/' + p.id }, logoImg(p, 22), p.name),
      h('span', { class: 'muted' }, p.tags.join(', ')),
      h('span', { class: 'stagecol' }, p.current_stage ? p.current_stage.name : ''),
      h('span', { class: 'prog' }, h('span', { class: 'bar' }, h('span', { style: `width:${Math.round(100 * p.stage_number / p.stage_count)}%` })),
        h('span', { class: 'small muted' }, `${p.stage_number}/${p.stage_count}`)),
      h('span', {}, p.next_step),
      h('span', { class: 'pill ' + p.status }, p.status));
    if (canReorder()) {
      row.addEventListener('dragstart', (e) => { e.dataTransfer.setData('text/plain', String(p.id)); e.dataTransfer.effectAllowed = 'move'; });
      row.addEventListener('dragover', (e) => { e.preventDefault(); row.classList.add('dragover'); });
      row.addEventListener('dragleave', () => row.classList.remove('dragover'));
      row.addEventListener('drop', (e) => {
        e.preventDefault(); row.classList.remove('dragover');
        const from = Number(e.dataTransfer.getData('text/plain'));
        if (!from || from === p.id) return;
        const ids = state.rows.map((r) => r.id).filter((id) => id !== from);
        ids.splice(ids.indexOf(p.id), 0, from);
        reorderTo(ids);
      });
    }
    return row;
  });
  return h('div', { class: 'panel table' }, h('div', { class: 'inner' }, head, body));
}

function cardView() {
  return h('div', { class: 'cards' }, sortedRows().map((p) => {
    const cur = p.stage_number - 1;
    return h('div', { class: 'cardp' },
      h('div', { class: 't' }, h('a', { class: 'name', href: '#/p/' + p.id }, logoImg(p, 28), p.name),
        p.ongoing ? h('span', { class: 'pill Ongoing' }, 'Ongoing') : null),
      h('div', { class: 'small muted' }, p.tags.join(', ')),
      h('div', { class: 'segs' }, p.stages.map((s, i) => h('button', {
        class: 'seg ' + (i < cur ? 'done' : i === cur ? 'cur' : ''), 'aria-label': `Set stage to ${s.name}`,
        onclick: async () => { try { await api('POST', `/projects/${p.id}/current-stage`, { stage_id: s.id }); await showList(); } catch (e) { fail(e); } },
      }, h('span', {})))),
      h('div', { class: 'small stagecol' }, `Stage ${p.stage_number} of ${p.stage_count} · ${p.current_stage ? p.current_stage.name : ''}`),
      p.next_step ? h('div', {}, 'Next: ' + p.next_step) : null,
      canReorder() ? h('div', { class: 'row' },
        h('button', { class: 'btn sm', 'aria-label': `Move ${p.name} up`, onclick: () => moveBy(p.id, -1) }, '▲ Up'),
        h('button', { class: 'btn sm', 'aria-label': `Move ${p.name} down`, onclick: () => moveBy(p.id, 1) }, '▼ Down')) : null);
  }));
}

/* ------------------------------------------------------- new project */
async function newProject() {
  const name = h('input', { type: 'text', required: true, maxlength: 200, id: 'np-name' });
  const tags = h('input', { type: 'text', placeholder: 'garage, network', id: 'np-tags' });
  const stages = h('textarea', { id: 'np-stages', 'aria-label': 'Stages, one per line' },
    'Idea\nPlanning\nIn Progress\nBlocked/Waiting\nDone');
  const body = h('div', {},
    h('label', { for: 'np-name' }, 'Name'), name,
    h('label', { for: 'np-tags' }, 'Tags (comma separated)'), tags,
    h('label', { for: 'np-stages' }, 'Stages (one per line, the first is where it starts)'), stages,
    h('p', { class: 'small muted' }, 'Want help working out the stages? Cancel and use the Chat button to plan it with the AI.'));
  if (!(await modal({ title: 'New project', body, ok: 'Create' }))) return;
  try {
    const p = await api('POST', '/projects', {
      name: name.value, tags: tags.value, area: state.area, stages: stages.value.split('\n').map((s) => s.trim()).filter(Boolean),
    });
    location.hash = '#/p/' + p.id;
  } catch (e) { fail(e); }
}

/* ------------------------------------------------------------ detail */
async function showDetail(id) {
  const main = $('#main');
  try { state.detail = await api('GET', '/projects/' + id); } catch (e) { fail(e); main.replaceChildren(h('div', { class: 'empty panel' }, e.message)); return; }
  drawDetail();
}

async function act(fn) {
  try { state.detail = await fn(); drawDetail(); } catch (e) { fail(e); if (e.status === 409) showDetail(state.detail.id); }
}

async function saveFields(fields) {
  const p = state.detail;
  try {
    const updated = await api('PATCH', '/projects/' + p.id, { ...fields, if_updated_at: p.updated_at });
    state.detail = updated;
    refreshLog();
  } catch (e) { fail(e); if (e.status === 409) showDetail(p.id); }
}

function drawDetail() {
  const p = state.detail;
  const main = $('#main');
  const name = h('input', { type: 'text', value: p.name, id: 'd-name', maxlength: 200, class: 'f-name', 'aria-label': 'Project name', placeholder: 'Project name',
    onchange: (e) => saveFields({ name: e.target.value }) });
  const tags = h('input', { type: 'text', value: p.tags.join(', '), id: 'd-tags', class: 'f-tags', 'aria-label': 'Tags, comma separated', placeholder: 'Tags, comma separated',
    onchange: (e) => saveFields({ tags: e.target.value }) });
  const date = h('input', { type: 'date', value: p.hoped_for_date || '', id: 'd-date', class: 'f-date', 'aria-label': 'Hoped-for date (optional, just a hope)', title: 'Hoped-for date (optional, just a hope)',
    onchange: (e) => saveFields({ hoped_for_date: e.target.value || null }) });
  const ongoing = h('input', { type: 'checkbox', id: 'd-ongoing', checked: p.ongoing ? true : null,
    onchange: (e) => saveFields({ ongoing: e.target.checked }) });
  const access = h('input', { type: 'checkbox', id: 'd-claude', checked: p.ai_access ? true : null,
    onchange: (e) => saveFields({ ai_access: e.target.checked }) });
  const share = h('input', { type: 'checkbox', id: 'd-share', checked: p.work_share ? true : null,
    onchange: (e) => saveFields({ work_share: e.target.checked }) });
  const area = h('select', { id: 'd-area', class: 'f-date', 'aria-label': 'Which list this project is in',
    onchange: (e) => act(() => api('PATCH', '/projects/' + p.id, { area: e.target.value })) },
    ['home', 'work'].map((a) => h('option', { value: a, selected: p.area === a ? true : null }, a === 'home' ? 'Home' : 'Work')));
  const next = h('input', { type: 'text', value: p.next_step, id: 'd-next', placeholder: 'What is the very next thing to do?', style: 'flex:1;min-width:0',
    onchange: (e) => saveFields({ next_step: e.target.value }) });
  const notes = h('textarea', { id: 'd-notes', class: 'overview-box', onchange: (e) => saveFields({ notes: e.target.value }) }, p.notes);
  grow(notes);
  const logbox = h('div', { id: 'logbox' });
  const linkbox = h('div', { id: 'linkbox' });

  const oldTl = document.querySelector('.timeline');
  const keep = oldTl && state.tlProject === p.id ? oldTl.scrollLeft : null;
  main.replaceChildren(
    h('p', {}, h('a', { href: '#/' }, '← All projects')),
    h('div', { class: 'panel strip' },
      h('div', { class: 'strip-row' },
        h('button', { class: 'logobtn', title: p.logo ? 'Change the logo' : 'Add a logo', 'aria-label': 'Project logo', onclick: chooseLogo }, p.logo ? logoImg(p, 40) : '＋'),
        name, tags, date,
        h('span', { class: 'row nowrap' }, ongoing, h('label', { for: 'd-ongoing', style: 'margin:0' }, 'Ongoing')),
        h('span', { class: 'row nowrap', title: 'Let Claude see and update this project through the Claude connector' }, access, h('label', { for: 'd-claude', style: 'margin:0' }, 'Claude can edit')),
        area,
        p.area === 'home' ? h('span', { class: 'row nowrap', title: 'Let your work Claude see and update this Home project' }, share, h('label', { for: 'd-share', style: 'margin:0' }, 'Share with work Claude')) : null,
        h('span', { class: 'pill ' + p.status }, p.status),
        p.archived ? h('span', { class: 'pill Complete' }, 'Archived') : null,
        h('span', { class: 'small muted' }, 'Last activity ' + ago(p.last_activity_at)),
        h('button', { class: 'btn sm', style: 'margin-left:auto', title: 'Copy this project\'s steps plus the update instructions, to paste into any AI', onclick: async () => copyText('Copy for AI', (await api('GET', '/projects/' + p.id + '/ai-pack')).text) }, 'Copy for AI'),
        h('button', { class: 'btn sm primary', onclick: () => toggleChat(true) }, '💬 Chat about this project')),
      h('div', { class: 'strip-row' }, h('label', { for: 'd-next', class: 'inl' }, 'Next step'), next)),
    h('div', { class: 'panel pad' }, h('label', { for: 'd-notes' }, 'Overview'), notes),
    h('div', { class: 'panel pad' }, h('h2', {}, 'Steps'), stepList(p)),
    h('div', { class: 'cols' },
      h('div', { class: 'stack' },
        h('div', { class: 'row' },
          p.archived
            ? h('button', { class: 'btn', onclick: () => act(() => api('PATCH', '/projects/' + p.id, { archived: false })) }, 'Restore')
            : h('button', { class: 'btn', onclick: archive }, 'Archive'),
          h('button', { class: 'btn danger', onclick: remove }, 'Delete permanently'))),
      h('div', { class: 'stack' },
        h('div', { class: 'panel pad' }, h('h2', {}, 'Activity log'),
          h('form', { class: 'row', onsubmit: addLog },
            h('input', { type: 'text', id: 'logtext', placeholder: 'What did you do?', 'aria-label': 'New log entry', style: 'flex:1;min-width:0' }),
            h('button', { class: 'btn primary' }, 'Add')), logbox),
        linksPanel(p),
        h('div', { class: 'panel pad' }, h('h2', {}, 'Linkwarden'), linkbox))));
  refreshLog();
  loadLinks(linkbox);
  const here = document.querySelector('.stepcard[data-current]');
  const tl = document.querySelector('.timeline');
  if (tl) { tl.scrollLeft = keep != null ? keep : (here ? Math.max(0, here.offsetLeft - (window.innerWidth > 900 ? 330 : 16)) : 0); }
  state.tlProject = p.id;
  if (state.focusTask) { const el = document.getElementById('nt-' + state.focusTask); state.focusTask = null; if (el) el.focus(); }

  async function archive() { if (await confirmDlg(`Archive "${p.name}"? You can restore it from the Archive page.`, 'Archive')) { await act(() => api('PATCH', '/projects/' + p.id, { archived: true })); } }
  async function remove() {
    if (!(await confirmDlg(`Permanently delete "${p.name}", including its log? This cannot be undone.`))) return;
    try { await api('DELETE', '/projects/' + p.id); location.hash = '#/'; } catch (e) { fail(e); }
  }
  async function addLog(e) {
    e.preventDefault();
    const input = $('#logtext');
    if (!input.value.trim()) return;
    try { await api('POST', `/projects/${p.id}/log`, { text: input.value }); input.value = ''; await reloadDetailKeepForm(); } catch (err) { fail(err); }
  }
}
async function reloadDetailKeepForm() {
  const fresh = await api('GET', '/projects/' + state.detail.id);
  state.detail = fresh; refreshLog();
}

function refreshLog() {
  const box = $('#logbox');
  if (!box) return;
  api('GET', `/projects/${state.detail.id}/log?limit=100`).then((r) => {
    box.replaceChildren(...(r.log.length ? r.log.map((e) => h('div', { class: 'logitem' + (e.auto ? ' auto' : '') },
      h('div', {}, e.text), h('div', { class: 'meta' }, `${fmt(e.ts)} · ${e.source}`))) : [h('p', { class: 'muted' }, 'No entries yet.')]));
  }).catch(fail);
}

const STOPS = [[88, 52], [165, 42], [190, 55], [215, 52], [335, 78]];
function stepColor(i, n) {
  const t = n < 2 ? 0 : i / (n - 1) * (STOPS.length - 1);
  const k = Math.min(Math.floor(t), STOPS.length - 2), f = t - k;
  const hue = STOPS[k][0] + (STOPS[k + 1][0] - STOPS[k][0]) * f;
  const sat = STOPS[k][1] + (STOPS[k + 1][1] - STOPS[k][1]) * f;
  return `--c:hsl(${hue.toFixed(0)} ${sat.toFixed(0)}% 48%);--ct:hsl(${hue.toFixed(0)} ${Math.min(sat + 10, 90).toFixed(0)}% var(--ctl))`;
}

function stepList(p) {
  const curId = p.current_stage ? p.current_stage.id : null;
  const curIndex = p.stages.findIndex((s) => s.id === curId);
  const line = h('div', { class: 'timeline', tabindex: '0', role: 'list', 'aria-label': 'Steps' });
  const n = p.stages.length;
  p.stages.forEach((s, i) => {
    const cur = s.id === curId;
    const kind = i < curIndex ? 'done' : cur ? 'current' : 'todo';
    const tasks = s.tasks || [];
    const doneCount = tasks.filter((t) => t.done).length;
    const mover = (label, to, text) => h('button', { class: 'mini plain', 'aria-label': `${label} ${s.name}`, title: label,
      onclick: () => act(() => api('PATCH', `/projects/${p.id}/stages/${s.id}`, { position: to })) }, text);
    const taskList = h('ul', { class: 'tasks' }, tasks.map((t) => h('li', { class: t.done ? 'done' : '' },
      h('input', { type: 'checkbox', id: 't' + t.id, checked: t.done ? true : null, 'aria-label': t.text,
        onchange: (e) => act(() => api('PATCH', `/projects/${p.id}/tasks/${t.id}`, { done: e.target.checked })) }),
      h('label', { for: 't' + t.id }, t.text),
      h('button', { class: 'mini plain', 'aria-label': `Edit task ${t.text}`, onclick: async () => {
        const text = await askText('Edit task', 'Task', t.text);
        if (text && text !== t.text) act(() => api('PATCH', `/projects/${p.id}/tasks/${t.id}`, { text }));
      } }, '✎'),
      h('button', { class: 'mini plain', 'aria-label': `Remove task ${t.text}`, onclick: async () => {
        if (await confirmDlg(`Remove the task "${t.text}"?`, 'Remove')) act(() => api('DELETE', `/projects/${p.id}/tasks/${t.id}`));
      } }, '−'))));
    const newTask = h('input', { type: 'text', id: 'nt-' + s.id, placeholder: 'Add a task…', 'aria-label': `Add a task to ${s.name}`, maxlength: 500 });
    const form = h('form', { class: 'addtask', onsubmit: (e) => {
      e.preventDefault();
      if (!newTask.value.trim()) return;
      state.focusTask = s.id;
      act(() => api('POST', `/projects/${p.id}/stages/${s.id}/tasks`, { text: newTask.value }));
    } }, newTask);
    const notes = h('textarea', { class: 'step-notes', 'aria-label': `Notes for ${s.name}`, placeholder: 'Notes for this step…', rows: 3,
      onchange: async (e) => {
        try { state.detail = await api('PATCH', `/projects/${p.id}/stages/${s.id}`, { notes: e.target.value }); }
        catch (err) { fail(err); }
      } }, s.notes || '');
    grow(notes);
    const card = h('div', { class: 'stepcard ' + kind, role: 'listitem', 'data-current': cur ? '1' : null },
      h('div', { class: 'stepbox' },
        h('div', { class: 'step-title2' }, `Step ${i + 1} of ${n}`),
        h('div', { class: 'step-label' }, s.name),
        h('div', { class: 'step-state' }, kind === 'done' ? '✓ Done' : cur ? '● You are here'
          : h('button', { class: 'linklike', onclick: () => act(() => api('POST', `/projects/${p.id}/current-stage`, { stage_id: s.id })) }, 'Make current')),
        tasks.length ? h('div', { class: 'small muted' }, `${doneCount} of ${tasks.length} tasks`) : null,
        taskList, form,
        h('div', { class: 'step-tools' },
          i > 0 ? mover('Move earlier', i - 1, '‹') : null,
          i < n - 1 ? mover('Move later', i + 1, '›') : null,
          kind !== 'todo' && !cur ? h('button', { class: 'linklike', onclick: () => act(() => api('POST', `/projects/${p.id}/current-stage`, { stage_id: s.id })) }, 'Go back here') : null,
          h('button', { class: 'mini plain', 'aria-label': `Rename ${s.name}`, title: 'Rename', onclick: async () => {
            const name = await askText('Rename step', 'Step name', s.name);
            if (name && name !== s.name) act(() => api('PATCH', `/projects/${p.id}/stages/${s.id}`, { name }));
          } }, '✎'),
          n > 1 ? h('button', { class: 'mini plain', 'aria-label': `Remove ${s.name}`, title: 'Remove step', onclick: async () => {
            const extra = tasks.length || (s.notes || '').trim() ? ' and its notes and tasks' : '';
            if (await confirmDlg(`Remove the step "${s.name}"${extra}?`, 'Remove')) act(() => api('DELETE', `/projects/${p.id}/stages/${s.id}`));
          } }, '−') : null)),
      h('div', { class: 'bubble' }, notes));
    card.setAttribute('style', stepColor(i, n));
    line.append(card);
    line.append(h('div', { class: 'connector', style: stepColor(i, n) },
      h('button', { class: 'plusdot', 'aria-label': `Add a step after ${s.name}`, title: 'Add a step here', onclick: async () => {
        const name = await askText('New step', 'Step name');
        if (name) act(() => api('POST', `/projects/${p.id}/stages`, { name, position: i + 1 }));
      } }, '+'),
      i < n - 1 ? h('span', { class: 'arrow', 'aria-hidden': 'true' }, '➜') : null));
  });
  return line;
}

/* ------------------------------------------------------ logo and links */
function logoImg(p, size) {
  return p.logo ? h('img', { class: 'plogo', src: p.logo, alt: '', width: size, height: size, loading: 'lazy', onerror: (e) => e.target.remove() }) : null;
}

function shrinkImage(file, max = 128) {
  return new Promise((resolve, reject) => {
    const url = URL.createObjectURL(file);
    const img = new Image();
    img.onload = () => {
      const k = Math.min(1, max / Math.max(img.width, img.height));
      const c = document.createElement('canvas');
      c.width = Math.max(1, Math.round(img.width * k)); c.height = Math.max(1, Math.round(img.height * k));
      c.getContext('2d').drawImage(img, 0, 0, c.width, c.height);
      URL.revokeObjectURL(url);
      resolve(c.toDataURL('image/png'));
    };
    img.onerror = () => { URL.revokeObjectURL(url); reject(new Error('That file is not an image I can read')); };
    img.src = url;
  });
}

async function chooseLogo() {
  const p = state.detail;
  let picked = null;
  const file = h('input', { type: 'file', accept: 'image/*', onchange: async (e) => {
    try { picked = await shrinkImage(e.target.files[0]); addr.value = ''; preview.replaceChildren(h('img', { class: 'plogo', src: picked, width: 64, height: 64, alt: '' })); }
    catch (err) { fail(err); }
  } });
  const addr = h('input', { type: 'text', placeholder: 'https://… address of an image', value: p.logo && !p.logo.startsWith('data:') ? p.logo : '',
    oninput: () => { picked = null; } });
  const preview = h('div', { class: 'logoprev' }, p.logo ? h('img', { class: 'plogo', src: p.logo, width: 64, height: 64, alt: '' }) : null);
  const body = h('div', {}, preview,
    h('label', {}, 'Upload an image'), file,
    h('label', {}, 'Or an image address'), addr,
    p.logo ? h('p', {}, h('button', { class: 'btn sm danger', type: 'button', onclick: () => { picked = ''; addr.value = ''; preview.replaceChildren(); } }, 'Remove the logo')) : null);
  if (!(await modal({ title: 'Project logo', body, ok: 'Save' }))) return;
  const logo = picked !== null ? picked : addr.value.trim();
  if (logo === (p.logo || '')) return;
  act(() => api('PATCH', '/projects/' + p.id, { logo }));
}

function linksPanel(p) {
  const label = h('input', { type: 'text', placeholder: 'Name (optional)', 'aria-label': 'Link name', style: 'flex:1;min-width:120px' });
  const url = h('input', { type: 'text', placeholder: 'http://192.168.1.90:8020', 'aria-label': 'Link address', style: 'flex:2;min-width:160px' });
  const save = (links) => act(() => api('PATCH', '/projects/' + p.id, { links }));
  const rows = (p.links || []).map((l, i) => h('div', { class: 'linkrow' },
    h('a', { href: l.url, target: '_blank', rel: 'noopener noreferrer', title: l.url }, l.label),
    h('span', { class: 'small muted linkurl' }, l.url),
    h('button', { class: 'btn sm', 'aria-label': 'Rename ' + l.label, title: 'Rename', onclick: async () => {
      const inp = h('input', { type: 'text', value: l.label, maxlength: 100 });
      if (await modal({ title: 'Rename link', body: inp, ok: 'Save' })) save(p.links.map((x, j) => (j === i ? { label: inp.value, url: x.url } : x)));
    } }, '✎'),
    h('button', { class: 'btn sm', 'aria-label': 'Remove ' + l.label, title: 'Remove', onclick: () => save(p.links.filter((_, j) => j !== i)) }, '✕')));
  return h('div', { class: 'panel pad' }, h('h2', {}, 'Links'),
    rows.length ? h('div', { class: 'links' }, rows) : h('p', { class: 'muted' }, 'No links yet. Add where this runs, its repo or its docs.'),
    h('form', { class: 'row', onsubmit: (e) => { e.preventDefault(); if (url.value.trim()) save([...(p.links || []), { label: label.value, url: url.value }]); } },
      label, url, h('button', { class: 'btn primary' }, 'Add')));
}

/* ------------------------------------------------------- Linkwarden */
async function loadLinks(box) {
  const p = state.detail;
  const linkBtn = h('button', { class: 'btn sm', onclick: chooseLinkwarden }, p.linkwarden_ref ? 'Change link' : 'Link to Linkwarden');
  if (!p.linkwarden_ref) {
    box.replaceChildren(h('p', { class: 'muted' }, 'Not linked to a Linkwarden collection or tag.'), linkBtn);
    return;
  }
  box.replaceChildren(h('p', { class: 'small muted' }, `Linked ${p.linkwarden_ref.type}: ${p.linkwarden_ref.name}`), h('p', { class: 'muted' }, 'Loading…'));
  try {
    const r = await api('GET', `/projects/${p.id}/links`);
    box.replaceChildren(
      h('p', { class: 'small muted' }, `Linked ${r.ref.type}: ${r.ref.name}`),
      r.links.length ? r.links.map((l) => h('div', { class: 'link' },
        /^https?:\/\//i.test(l.url) ? h('a', { href: l.url, target: '_blank', rel: 'noopener noreferrer' }, l.name) : l.name,
        h('div', { class: 'row' }, h('span', { class: 'small muted' }, l.tags.join(', ')),
          h('button', { class: 'btn link sm', onclick: async () => { try { await api('POST', `/projects/${p.id}/links/${l.id}/snapshot`); toast('Linkwarden was asked to snapshot it'); } catch (e) { fail(e); } } }, 'Snapshot'))))
        : h('p', { class: 'muted' }, 'No bookmarks there yet.'),
      h('div', { class: 'row' }, h('button', { class: 'btn sm', onclick: addLink }, 'Add link'),
        h('button', { class: 'btn sm', onclick: () => loadLinks(box) }, 'Refresh'), linkBtn));
  } catch (e) {
    box.replaceChildren(h('p', { class: 'small muted' }, `Linked ${p.linkwarden_ref.type}: ${p.linkwarden_ref.name}`),
      h('div', { class: 'notice' }, 'Linkwarden unavailable: ' + e.message), h('div', { class: 'row', style: 'margin-top:8px' },
        h('button', { class: 'btn sm', onclick: () => loadLinks(box) }, 'Try again'), linkBtn));
  }
  async function addLink() {
    const url = h('input', { type: 'url', required: true, placeholder: 'https://', id: 'lk-url' });
    const title = h('input', { type: 'text', id: 'lk-name' });
    if (!(await modal({ title: 'Add link', body: h('div', {}, h('label', { for: 'lk-url' }, 'URL'), url, h('label', { for: 'lk-name' }, 'Title (optional)'), title), ok: 'Add' }))) return;
    try { await api('POST', `/projects/${p.id}/links`, { url: url.value, name: title.value }); await reloadDetailKeepForm(); loadLinks(box); } catch (e) { fail(e); }
  }
  async function chooseLinkwarden() {
    let cols, tags;
    try { [cols, tags] = await Promise.all([api('GET', '/linkwarden/collections'), api('GET', '/linkwarden/tags')]); } catch (e) { fail(e); return; }
    const select = h('select', { id: 'lk-sel', 'aria-label': 'Collection or tag' },
      h('option', { value: '' }, 'Not linked'),
      cols.collections.map((c) => h('option', { value: `collection:${c.id}:${c.name}` }, 'Collection: ' + c.name)),
      tags.tags.map((t) => h('option', { value: `tag:${t.id}:${t.name}` }, 'Tag: ' + t.name)));
    if (!(await modal({ title: 'Link to Linkwarden', body: h('div', {}, h('label', { for: 'lk-sel' }, 'Collection or tag'), select) }))) return;
    let ref = null;
    if (select.value) { const [type, id, ...name] = select.value.split(':'); ref = { type, id: Number(id), name: name.join(':') }; }
    try { state.detail = await api('PATCH', '/projects/' + p.id, { linkwarden_ref: ref }); drawDetail(); } catch (e) { fail(e); }
  }
}

/* ---------------------------------------------------------- archive */
async function showArchive() {
  const main = $('#main');
  let q = '';
  const listBox = h('div', {});
  const load = async () => {
    try {
      const r = await api('GET', '/projects?archived=1&limit=500&area=' + state.area + (q ? '&q=' + encodeURIComponent(q) : ''));
      listBox.replaceChildren(...(r.projects.length ? r.projects.map((p) => h('div', { class: 'panel pad row', style: 'margin-bottom:8px;justify-content:space-between' },
        h('div', {}, h('a', { class: 'name', href: '#/p/' + p.id }, p.name), h('div', { class: 'small muted' }, p.tags.join(', '))),
        h('div', { class: 'row' },
          h('button', { class: 'btn sm', onclick: async () => { try { await api('PATCH', '/projects/' + p.id, { archived: false }); load(); } catch (e) { fail(e); } } }, 'Restore'),
          h('button', { class: 'btn sm danger', onclick: async () => { if (await confirmDlg(`Permanently delete "${p.name}"?`)) { try { await api('DELETE', '/projects/' + p.id); load(); } catch (e) { fail(e); } } } }, 'Delete')))) : [h('div', { class: 'empty panel' }, 'Nothing archived.')]));
    } catch (e) { fail(e); }
  };
  main.replaceChildren(h('h2', {}, 'Archive'),
    h('input', { type: 'search', placeholder: 'Search the archive', 'aria-label': 'Search the archive', style: 'margin-bottom:10px',
      oninput: debounce((e) => { q = e.target.value.trim(); load(); }, 250) }), listBox);
  load();
}

/* ---------------------------------------------------------- settings */
async function showSettings() {
  const main = $('#main');
  let s;
  try { s = await api('GET', '/settings'); } catch (e) { fail(e); return; }
  const url = h('input', { type: 'text', id: 's-ollama', value: s.llm_url, placeholder: 'http://192.168.1.50:1234/v1' });
  const model = h('select', { id: 's-model' });
  const setModels = (sel, cur, names, blank) => { const list = [...new Set([...(names || []), cur].filter(Boolean))].sort();
    sel.replaceChildren(...(blank ? [h('option', { value: '' }, '(use the chat model)')] : []), ...list.map((m) => h('option', { value: m, selected: m === cur ? true : null }, m)), h('option', { value: '__other__' }, 'Other… (type a name)'));
    sel.onchange = () => { if (sel.value !== '__other__') return; const n = (prompt('Model name exactly as your server lists it:') || '').trim();
      if (!n) { sel.selectedIndex = 0; return; } sel.insertBefore(h('option', { value: n, selected: true }, n), sel.firstChild); sel.value = n; }; };
  const pick = (sel) => (sel.value === '__other__' ? '' : sel.value);
  const think = h('input', { type: 'checkbox', id: 's-think', checked: s.llm_think !== 'false' ? true : null });
  const apiKey = h('input', { type: 'password', id: 's-key', autocomplete: 'new-password', placeholder: s.llm_key_set ? 'key set: leave blank to keep it' : 'no key (Ollama and LM Studio need none)' });
  const clearKey = h('input', { type: 'checkbox', id: 's-clearkey' });
  const sttUrl = h('input', { type: 'text', id: 's-stt', value: s.stt_url || '', placeholder: 'http://192.168.1.x:8000' });
  const sttModel = h('input', { type: 'text', id: 's-sttm', value: s.stt_model || '' });
  const vision = h('select', { id: 's-vision' });
  setModels(model, s.llm_model, []); setModels(vision, s.llm_vision_model, [], true);
  const testOut = h('p', { class: 'hint', id: 's-testout' });
  const lw = h('input', { type: 'text', id: 's-lw', value: s.linkwarden_url, placeholder: 'http://unraid:3000' });
  const tokenLine = (label, set, envName) => h('p', { class: 'tokline' }, `${label}: `, h('strong', {}, set ? 'set' : 'not set'),
    h('span', { class: 'hint' }, ` (set ${envName} in the Dockge stack)`));
  const field = (id, label, input, hint) => h('div', { class: 'field' }, h('label', { for: id }, label), input, hint ? h('p', { class: 'hint' }, hint) : null);
  const llmVals = () => ({ llm_url: url.value, llm_model: pick(model), llm_vision_model: pick(vision), llm_api_key: apiKey.value || (clearKey.checked ? '' : undefined) });
  const runTest = async () => { testOut.textContent = 'Testing…'; const v = llmVals();
    const r = await api('POST', '/settings/test-llm', { llm_url: v.llm_url, llm_model: v.llm_model, llm_api_key: v.llm_api_key });
    const good = r.reachable && r.model_found !== false && r.json_ok;
    testOut.textContent = good ? `Connected. Model found. Answered in valid JSON (${r.seconds}s).` : 'Test failed: ' + (r.error || 'unknown problem');
    if (r.models && r.models.length) { setModels(model, pick(model), r.models); setModels(vision, pick(vision), r.models, true); }
    return good ? { ok: true } : { ok: false, error: r.error };
  };
  const getModels = async () => { testOut.textContent = 'Asking the server…'; const v = llmVals();
    try { const r = await api('POST', '/settings/models', { llm_url: v.llm_url, llm_api_key: v.llm_api_key });
      if (r.error && !r.models.length) { testOut.textContent = 'Could not get models: ' + r.error; return; }
      setModels(model, pick(model), r.models); setModels(vision, pick(vision), r.models, true);
      testOut.textContent = `Found ${r.models.length} model${r.models.length === 1 ? '' : 's'}.` + (r.models.includes(pick(model)) ? '' : ` Your current chat model "${pick(model)}" is not one of them: pick one from the Chat model list.`);
    } catch (e) { fail(e); } };
  const test = async () => { try { await runTest(); } catch (e) { fail(e); } };
  const reset = async (k) => { try { await api('PUT', '/settings', { reset: [k] }); toast('Back to the default'); showSettings(); } catch (e) { fail(e); } };
  const resetBtn = (src, k) => (src === 'app' ? h('button', { class: 'btn', type: 'button', onclick: () => reset(k), title: 'Go back to the default from Dockge' }, 'reset to default') : null);
  const preset = (port) => () => { const m = url.value.match(/^(?:https?:\/\/)?([^\/:]+)/); url.value = 'http://' + (m && m[1] ? m[1] : 'HOST') + ':' + port + '/v1'; };
  const save = async () => {
    try {
      const t = await runTest();   // a failed test keeps the old settings unless you confirm
      if (!t.ok && !confirm('The test failed: ' + (t.error || 'unknown problem') + '\n\nSave these settings anyway?')) return;
      const v = llmVals();
      await api('PUT', '/settings', { ...v, llm_think: think.checked, stt_url: sttUrl.value, stt_model: sttModel.value, linkwarden_url: lw.value }); toast('Saved'); showSettings();
    } catch (e) { fail(e); }
  };
  main.replaceChildren(
    h('div', { class: 'settings-head' }, h('h2', {}, 'Settings'), h('button', { class: 'btn primary', onclick: save }, 'Save settings')),
    h('div', { class: 'settings-grid' },
      h('section', { class: 'panel pad' }, h('h3', {}, 'AI model (Ollama, LM Studio or Hermes Agent)'),
        h('p', { class: 'hint' }, 'Values saved here override the defaults in Dockge and apply to the next message, with no restart.'),
        h('div', { class: 'row' }, h('span', { class: 'hint' }, 'Presets: '), h('button', { class: 'btn', type: 'button', onclick: preset(11434) }, 'Ollama'),
          h('button', { class: 'btn', type: 'button', onclick: preset(1234) }, 'LM Studio'), h('button', { class: 'btn', type: 'button', onclick: preset(8642) }, 'Hermes Agent')),
        field('s-ollama', 'Endpoint address', url, 'Ends in /v1. Replace HOST with the computer running the model.'), resetBtn(s.llm_sources.url, 'llm_url'),
        field('s-model', 'Chat model', model, 'Must support tool calling. LM Studio needs the exact name it shows. Press Test connection to fill the list.'), resetBtn(s.llm_sources.model, 'llm_model'),
        field('s-vision', 'Vision model', vision, 'Reads photos of notes, so it must be able to see images. Leave on the first choice to use the chat model.'), resetBtn(s.llm_sources.vision_model, 'llm_vision_model'),
        field('s-key', 'API key (optional)', apiKey, 'Write-only: stored on the server and never shown again.'),
        s.llm_key_set ? h('div', { class: 'check' }, clearKey, h('label', { for: 's-clearkey' }, 'Remove the key')) : null, resetBtn(s.llm_sources.key, 'llm_api_key'),
        h('div', { class: 'check' }, think, h('label', { for: 's-think' }, 'Show the model\'s thinking in the chat. Slower on small models; turn off for faster replies.')),
        h('div', { class: 'row' }, h('button', { class: 'btn', type: 'button', onclick: getModels }, 'Get models'), h('button', { class: 'btn', type: 'button', onclick: test }, 'Test connection'), testOut)),
      h('section', { class: 'panel pad' }, h('h3', {}, 'Voice (mic button)'),
        field('s-stt', 'Speech-to-text server', sttUrl, 'A local Whisper server that speaks the OpenAI audio API, such as Speaches.'),
        field('s-sttm', 'Speech-to-text model', sttModel)),
      h('section', { class: 'panel pad' }, h('h3', {}, 'Links (Linkwarden)'),
        field('s-lw', 'Linkwarden address', lw),
        h('p', { class: 'hint' }, 'The Linkwarden token comes from the Dockge stack, not from here.')),
      h('section', { class: 'panel pad' }, h('h3', {}, 'Tokens'),
        tokenLine('API token', s.api_token_set, 'API_TOKEN'), tokenLine('Linkwarden token', s.linkwarden_token_set, 'LINKWARDEN_TOKEN'), tokenLine('Claude connector token', s.claude_token_set, 'CLAUDE_TOKEN'),
        tokenLine('Work Claude token', s.work_access_problem !== 'not set', 'WORK_CLAUDE_TOKEN'),
        h('p', { class: 'hint' }, 'Token values are never shown here or stored by the app. API documentation: ', h('a', { href: '/api/v1/openapi.json' }, '/api/v1/openapi.json'))),
      passwordPanel(s),
      workPanel(s),
      updatesPanel(),
      h('section', { class: 'panel pad' }, h('h3', {}, 'Claude connector'),
        h('p', { class: 'hint' }, 'Lets Claude Desktop create projects and keep them updated without copy and paste. Claude only sees projects with "Claude can edit" ticked, plus ones it creates. Set CLAUDE_TOKEN in the Dockge stack first.'),
        h('div', { class: 'row', style: 'margin-top:12px' },
          h('button', { class: 'btn', onclick: () => copyText('Claude Desktop setup', claudeSetup(location.origin, 'PASTE_YOUR_CLAUDE_TOKEN_HERE')) }, 'Copy Claude Desktop setup')),
        h('p', { class: 'hint' }, 'Paste it into claude_desktop_config.json (Claude Desktop > Settings > Developer > Edit Config), put your CLAUDE_TOKEN where it says, and restart Claude Desktop. Needs Node.js on that PC.')),
      h('section', { class: 'panel pad' }, h('h3', {}, 'Data'),
        h('div', { class: 'row' }, h('button', { class: 'btn', onclick: async () => {
          try {
            const data = await api('GET', '/export');
            const a = h('a', { href: URL.createObjectURL(new Blob([JSON.stringify(data, null, 2)], { type: 'application/json' })), download: 'tasker-export.json' });
            document.body.append(a); a.click(); a.remove();
          } catch (e) { fail(e); }
        } }, 'Export everything (JSON)')),
        h('p', { class: 'hint' }, 'Import adds projects from a JSON file (your export, or a list of projects). A project whose name is already in use is skipped, unless you tick the box.'),
        h('input', { type: 'file', accept: 'application/json,.json', id: 's-import', 'aria-label': 'Choose a JSON file to import' }),
        h('div', { class: 'check' }, h('input', { type: 'checkbox', id: 's-overwrite' }),
          h('label', { for: 's-overwrite' }, 'Replace projects that already exist (steps, notes and tasks come from the file; the activity log is kept)')),
        h('div', { class: 'row', style: 'margin-top:12px' }, h('button', { class: 'btn', onclick: importFile }, 'Import projects'))),
      h('section', { class: 'panel pad wide' }, h('h3', {}, 'Status updates from your AIs'),
        h('p', { class: 'hint' }, 'Give any AI the instructions once (Claude Project instructions, an Open WebUI knowledge collection, a custom Ollama model). When you say "update the tracker" it replies with a block of JSON; paste it below, or use Upload AI update at the top. It only adds and moves forward: it never deletes or rewrites anything.'),
        h('div', { class: 'row' },
          h('button', { class: 'btn', onclick: async () => copyText('AI instructions', (await api('GET', '/ai-instructions')).text) }, 'Copy AI instructions'),
          h('button', { class: 'btn', onclick: async () => copyText('My project list', (await api('GET', '/ai-context?area=' + state.area)).text) }, 'Copy my project list')),
        h('label', { for: 's-status', style: 'margin-top:14px' }, 'Paste the AI\'s status update'),
        h('textarea', { id: 's-status', style: 'width:100%;min-height:140px', placeholder: '{ "status_updates": [ ... ] }' }),
        h('div', { class: 'row', style: 'margin-top:10px' }, h('button', { class: 'btn primary', onclick: applyStatus }, 'Apply update')))));
}

function passwordPanel(s) {
  const field = (id, label, auto) => {
    const input = h('input', { type: 'password', id, autocomplete: auto, maxlength: 200 });
    return { input, el: h('div', { class: 'field' }, h('label', { for: id }, label), input) };
  };
  const current = field('s-pw-current', 'Current password', 'current-password');
  const next = field('s-pw-new', s.web_password_set ? 'New password' : 'Password (at least 8 characters)', 'new-password');
  const again = field('s-pw-again', 'Type it again', 'new-password');
  const send = async (value, done) => {
    try { await api('POST', '/auth/password', { current: current.input.value, new: value }); toast(done); showSettings(); } catch (e) { fail(e); }
  };
  const save = () => {
    if (!next.input.value) { toast('Type a password first'); return; }
    if (next.input.value !== again.input.value) { toast('The two passwords do not match'); return; }
    send(next.input.value, 'Password saved');
  };
  return h('section', { class: 'panel pad' }, h('h3', {}, 'Web password'),
    h('p', { class: 'hint' }, s.web_password_set
      ? 'On. Each device stays signed in for 30 days. Changing the password signs other devices out.'
      : 'Off: anyone who can reach this page can see and change everything. Forgotten passwords are reset from the container console with: python -m app.auth reset'),
    s.web_password_set ? current.el : null, next.el, again.el,
    h('div', { class: 'row', style: 'margin-top:12px' },
      h('button', { class: 'btn primary', type: 'button', onclick: save }, s.web_password_set ? 'Change password' : 'Set password'),
      s.web_password_set ? h('button', { class: 'btn', type: 'button', onclick: async () => { await api('POST', '/auth/logout'); location.reload(); } }, 'Sign out') : null,
      s.web_password_set ? h('button', { class: 'btn danger', type: 'button', onclick: async () => {
        if (await confirmDlg('Remove the password? The page opens to anyone who can reach it, and work Claude is switched off.', 'Remove')) send('', 'Password removed');
      } }, 'Remove password') : null));
}

function workPanel(s) {
  const status = {
    'not set': 'Off: set WORK_CLAUDE_TOKEN in the Dockge stack to switch it on.',
    'no web password': 'Off until you set a web password.',
    'same as another token': 'Off: WORK_CLAUDE_TOKEN must be different from your other tokens.',
  }[s.work_access_problem] || 'On.';
  return h('section', { class: 'panel pad' }, h('h3', {}, 'Work Claude'),
    h('p', { class: 'hint' }, 'Lets Claude on your work computer see Work projects, plus Home projects you tick "Share with work Claude" on.'),
    h('p', { class: 'tokline' }, status),
    h('div', { class: 'row', style: 'margin-top:12px' }, h('button', { class: 'btn', onclick: () => copyText('Work Claude setup',
      claudeSetup('http://TAILSCALE_ADDRESS_OF_YOUR_SERVER:' + (location.port || '80'), 'PASTE_YOUR_WORK_CLAUDE_TOKEN_HERE')) }, 'Copy work Claude setup')),
    h('p', { class: 'hint' }, 'On the work computer: install Tailscale and Node.js, paste this into Claude Desktop > Settings > Developer > Edit Config, fill in the two capitalised parts, and restart Claude Desktop.'));
}

function claudeSetup(origin, token) {
  return JSON.stringify({ mcpServers: { tasker: { command: 'npx',
    args: ['-y', 'mcp-remote', origin + '/mcp', '--allow-http', '--header', 'Authorization:${TASKER_AUTH}'],
    env: { TASKER_AUTH: 'Bearer ' + token } } } }, null, 2);
}

function updatesPanel() {
  const info = h('p', { class: 'hint' }, 'Checking...');
  const btn = h('button', { class: 'btn', onclick: updateNow }, 'Update now');
  const show = (r) => {
    const v = r.version || {};
    info.textContent = 'Running ' + (v.version || 'dev') + (v.sha ? ' (' + v.sha + ')' : '') + '. ' +
      (!r.reachable ? 'Could not reach GitHub to check.' : r.available ? 'A newer version is on GitHub' + (r.latest ? ': ' + r.latest.message : '') + '.' : 'Up to date.');
    btn.hidden = !r.can_apply;
  };
  api('GET', '/update/check').then(show).catch(() => { info.textContent = 'Could not check for updates.'; });
  return h('section', { class: 'panel pad' }, h('h3', {}, 'Updates'),
    h('p', { class: 'hint' }, 'The server updates itself: Watchtower pulls each new build within about 5 minutes. Update now checks immediately.'),
    info, h('div', { class: 'row' }, btn));
}

async function updateNow() {
  let before = null;
  try { before = (await api('GET', '/update/check?fresh=1')).built_at; await api('POST', '/update/apply'); } catch (e) { fail(e); return; }
  toast('Updating. The app restarts for a moment...');
  const t0 = Date.now();
  while (Date.now() - t0 < 6 * 60 * 1000) {
    await new Promise((r) => setTimeout(r, 4000));
    try {
      const r = await api('GET', '/update/check?fresh=1');
      if (r.built_at && r.built_at !== before) { toast('Updated. Reloading...'); setTimeout(() => location.reload(), 600); return; }
      if (!r.available) { toast('Already up to date.'); return; }
    } catch (e) { /* restarting */ }
  }
  toast('Still waiting. Watchtower checks every 5 minutes.');
}

async function copyText(title, text) {
  try { await navigator.clipboard.writeText(text); toast('Copied. Paste it into your AI.'); return; } catch (_) { /* needs https; show it instead */ }
  const area = h('textarea', { readonly: true, style: 'width:100%;min-height:260px' }, text);
  await modal({ title, body: h('div', {}, h('p', { class: 'small muted' }, 'Select all and copy (the browser blocks the copy button on plain http).'), area), ok: 'Close' });
}

function parseStatus(raw) {
  raw = (raw || '').trim();
  const fenced = raw.match(/```(?:json)?\s*([\s\S]*?)```/);
  if (fenced) raw = fenced[1].trim();
  return JSON.parse(raw);
}

async function runStatus(data) {
  const r = await api('POST', '/status?area=' + state.area, data);
  const body = h('div', {}, r.results.map((x) => h('div', { style: 'margin-bottom:10px' },
    h('strong', {}, x.project || '(no name)'),
    x.changes.length ? h('div', { class: 'small' }, (x.created ? '' : 'Updated: ') + x.changes.join(', ')) : null,
    ...x.warnings.map((w) => h('div', { class: 'small', style: 'color:var(--danger)' }, '⚠ ' + w)))));
  await modal({ title: 'Status applied', body, ok: 'OK' });
  render();
}

async function applyStatus() {
  const box = $('#s-status');
  let data;
  try { data = parseStatus(box.value); } catch (_) { toast('That is not valid JSON. Paste exactly what the AI gave you.'); return; }
  try { await runStatus(data); box.value = ''; } catch (e) { fail(e); }
}

// "Upload AI update" next to "+ New project": paste the AI's reply or choose the file it gave you.
async function uploadUpdate() {
  const area = h('textarea', { style: 'width:100%;min-height:180px', placeholder: '{ "status_updates": [ ... ] }  (paste the AI reply here)', 'aria-label': 'AI status update' });
  const file = h('input', { type: 'file', accept: '.json,.txt,.md,application/json,text/plain', 'aria-label': 'Choose a file from your AI',
    onchange: async () => { if (file.files[0]) area.value = await file.files[0].text(); } });
  const ok = await modal({ title: 'Upload AI update', ok: 'Apply update', body: h('div', {},
    h('p', { class: 'small muted' }, 'Paste what your AI replied when you said "update the tracker", or choose the file. It only adds things and moves steps forward; it never deletes.'),
    h('div', { class: 'row', style: 'margin-bottom:10px' },
      h('button', { type: 'button', class: 'btn', onclick: async () => copyText('AI instructions', (await api('GET', '/ai-instructions')).text) }, 'Copy AI instructions'),
      h('button', { type: 'button', class: 'btn', onclick: async () => copyText('My project list', (await api('GET', '/ai-context?area=' + state.area)).text) }, 'Copy my project list')),
    file, h('label', { style: 'margin-top:10px' }, 'Or paste it here'), area) });
  if (!ok) return;
  let data;
  try { data = parseStatus(area.value); } catch (_) { toast('That is not valid JSON. Paste exactly what the AI gave you.'); return; }
  try { await runStatus(data); } catch (e) { fail(e); }
}

async function importFile() {
  const file = $('#s-import').files[0];
  if (!file) { toast('Choose a JSON file first'); return; }
  let data;
  try { data = JSON.parse(await file.text()); } catch (_) { toast('That file is not valid JSON'); return; }
  try {
    const overwrite = $('#s-overwrite').checked;
    if (overwrite && !(await confirmDlg('Replace the steps, notes and tasks of any project in the file that already exists? Ticked tasks and step notes you added are overwritten.', 'Replace'))) return;
    const r = await api('POST', '/import?area=' + state.area + (overwrite ? '&overwrite=1' : ''), data);
    const body = h('div', {}, h('p', {}, `Added ${r.created.length} project${r.created.length === 1 ? '' : 's'}.`),
      r.updated && r.updated.length ? h('p', {}, `Replaced ${r.updated.length}: ${r.updated.map((u) => u.name).join(', ')}.`) : null,
      r.skipped.length ? h('div', {}, h('p', {}, `Skipped ${r.skipped.length}:`),
        h('ul', {}, r.skipped.map((s) => h('li', {}, `${s.name}: ${s.reason}`)))) : null);
    await modal({ title: 'Import finished', body, ok: 'OK' });
    location.hash = '#/';
  } catch (e) { fail(e); }
}

/* -------------------------------------------------------------- chat */
async function toggleChat(open, prefill) {
  const el = $('#chat');
  const show = open === undefined ? !el.classList.contains('open') : open;
  el.classList.toggle('open', show);
  document.body.classList.toggle('chat-open', show);
  if (!show) return;
  await loadConvs();
  const r = route();
  if (r.name === 'detail') await useProjectConv(r.id);
  else if (!state.conv) await newConv();
  drawChat();
  if (prefill) $('#cin').value = prefill;
}
async function loadConvs() { try { state.convs = (await api('GET', '/chat/conversations')).conversations; } catch (e) { fail(e); } }
async function useProjectConv(id) {
  if (state.conv && state.conv.project_id === id) return;
  try { state.conv = await api('POST', '/chat/conversations', { project_id: id }); await loadConvs(); } catch (e) { fail(e); }
}
async function newConv() { try { state.conv = await api('POST', '/chat/conversations'); await loadConvs(); drawChat(); } catch (e) { fail(e); } }
async function openConv(id) { try { state.conv = await api('GET', '/chat/conversations/' + id); drawChat(); } catch (e) { fail(e); } }

function drawChat() {
  const el = $('#chat');
  const c = state.conv;
  const opts = state.convs.map((v) => h('option', { value: String(v.id), selected: c && v.id === c.id ? true : null }, v.title));
  const msgs = h('div', { id: 'msgs' });
  if (c) {
    if (!c.messages.length && !c.proposals.length) msgs.append(h('p', { class: 'muted' },
      (route().name === 'detail'
        ? 'This chat is about this project. Try: "break step 2 into tasks", "add a permits step before Build", "move Paint earlier", or "what am I missing?". Tap 📷 to add a photo of notes.'
        : 'Try: "I got the jig table done on the garage project", "add a new project", "what should I work on?", or tap 📷 to add a photo of handwritten notes.')));
    c.messages.forEach((m) => {
      if (m.thinking) msgs.append(h('details', { class: 'think', open: true }, h('summary', {}, '💭 Thinking'), h('div', {}, m.thinking)));
      if ((m.text || '').trim()) msgs.append(h('div', { class: 'msg ' + m.role }, m.text));
    });
    c.proposals.forEach((p) => msgs.append(proposalCard(p)));
    if (state.chatBusy) msgs.append(h('div', { class: 'msg action' }, 'Thinking…'));
  }
  const input = h('textarea', { id: 'cin', placeholder: 'Message', 'aria-label': 'Message', rows: '1',
    onkeydown: (e) => { if (e.key === 'Enter' && !e.shiftKey) { e.preventDefault(); send(); } } });
  el.replaceChildren(...[
    h('div', { class: 'chead' },
      h('select', { 'aria-label': 'Conversation', onchange: (e) => openConv(Number(e.target.value)) }, opts),
      h('button', { class: 'btn sm', onclick: newConv }, 'New'),
      h('button', { class: 'btn sm', 'aria-label': 'Close chat', onclick: () => toggleChat(false) }, '✕')),
    msgs,
    h('form', { class: 'cform', onsubmit: (e) => { e.preventDefault(); send(); } },
      h('input', { type: 'file', id: 'cfile', accept: 'image/*', multiple: true, hidden: true,
        onchange: (e) => { state.photos = [...(state.photos || []), ...e.target.files].slice(0, 3); e.target.value = ''; drawChat(); $('#cin').focus(); } }),
      h('button', { type: 'button', class: 'btn', 'aria-label': 'Attach a photo of notes', title: 'Attach a photo of notes', onclick: () => $('#cfile').click() }, '📷'),
      h('button', { type: 'button', id: 'cmic', class: 'btn' + (voice.on ? ' listening' : ''), 'aria-label': 'Speak your message', 'aria-pressed': String(voice.on),
        title: 'Speak your message', onclick: toggleMic }, '🎤'),
      input,
      h('button', { class: 'btn primary', disabled: state.chatBusy ? true : null }, 'Send')),
    (state.photos || []).length ? h('div', { class: 'photos' }, state.photos.map((f, i) => h('span', { class: 'tag' }, '📷 ' + f.name + ' ',
      h('button', { type: 'button', class: 'mini plain', 'aria-label': 'Remove photo ' + f.name, onclick: () => { state.photos.splice(i, 1); drawChat(); } }, '✕')))) : null].filter(Boolean));
  msgs.scrollTop = msgs.scrollHeight;
}

function proposalCard(p) {
  const done = p.status !== 'pending';
  const pl = p.payload;
  let body;
  if (p.kind === 'project') {
    body = [h('h3', {}, 'Proposed project: ' + pl.name),
      h('div', { class: 'small' }, 'Steps: ' + pl.stages.join(' → ')),
      pl.current_stage ? h('div', { class: 'small' }, 'Starts at: ' + pl.current_stage) : null,
      pl.tags.length ? h('div', { class: 'small' }, 'Tags: ' + pl.tags.join(', ')) : null,
      pl.next_step ? h('div', { class: 'small' }, 'Next step: ' + pl.next_step) : null,
      ...(pl.step_details || []).map((d) => h('div', { class: 'small' }, `${d.name}: ` + [d.notes, ...(d.tasks || []).map((t) => '☐ ' + t)].filter(Boolean).join(' · ')))];
  } else if (p.kind === 'update') {
    body = [h('h3', {}, 'Add to: ' + pl.project),
      pl.next_step ? h('div', { class: 'small' }, 'Next step: ' + pl.next_step) : null,
      pl.add_to_notes ? h('div', { class: 'small' }, 'Overview: ' + pl.add_to_notes) : null,
      ...(pl.step_notes || []).map((n) => h('div', { class: 'small' }, `Note on ${n.stage}: ${n.note}`)),
      ...(pl.tasks || []).map((t) => h('div', { class: 'small' }, `☐ ${t.stage}: ${t.task}`)),
      pl.log_entry ? h('div', { class: 'small' }, 'Log: ' + pl.log_entry) : null];
  } else {
    body = [h('h3', {}, 'Proposed order'), h('div', { class: 'small' }, pl.names.join(' → '))];
  }
  const pid = p.result && p.result.project_id;
  return h('div', { class: 'prop' + (done ? ' done' : '') }, body,
    done ? h('div', { class: 'row', style: 'margin-top:6px' },
        h('span', { class: 'small muted' }, p.status === 'confirmed' ? 'Confirmed and saved' : 'Dismissed'),
        pid ? h('a', { class: 'btn sm', href: '#/p/' + pid }, 'Open project →') : null)
      : p.kind === 'reorder'
        ? h('div', { class: 'row', style: 'margin-top:8px' },
          h('button', { class: 'btn sm primary', onclick: () => resolve(p, 'confirm') }, 'Confirm'),
          h('button', { class: 'btn sm', onclick: () => resolve(p, 'dismiss') }, 'Dismiss'))
        : h('div', { class: 'row', style: 'margin-top:8px' },
          h('button', { class: 'btn sm primary', onclick: () => resolve(p, 'confirm', true) }, p.kind === 'project' ? 'Create and open' : 'Add and open'),
          h('button', { class: 'btn sm', onclick: () => resolve(p, 'confirm') }, p.kind === 'project' ? 'Just create' : 'Just add'),
          h('button', { class: 'btn sm', onclick: () => resolve(p, 'dismiss') }, 'Dismiss')));
}
async function resolve(p, action, open) {
  try {
    const r = await api('POST', `/chat/proposals/${p.id}/${action}?area=${state.area}`);
    await openConv(state.conv.id);
    if (open && r.result && r.result.project_id) { location.hash = '#/p/' + r.result.project_id; toast('Saved. Ask me anything about it.'); return; }
    if (route().name === 'list') showList();
    toast(action === 'confirm' ? 'Saved' : 'Dismissed');
  } catch (e) { fail(e); }
}

/* Speech to text: record from the mic, send to the app, which asks your local Whisper server (nothing goes to Google). */
const voice = { on: false, rec: null, stream: null, timer: null };
function micUi(on) {
  const b = $('#cmic');
  if (b) { b.classList.toggle('listening', on); b.setAttribute('aria-pressed', String(on)); }
}
async function toggleMic() {
  if (voice.on) { voice.rec && voice.rec.stop(); return; }
  if (!window.isSecureContext || !navigator.mediaDevices || !window.MediaRecorder) {
    toast('The browser only allows the mic on a secure (https) page. Open the app through https, for example with Tailscale Serve.');
    return;
  }
  try {
    const s = await api('GET', '/settings');
    if (!s.stt_url) { toast('Set the speech-to-text address in Settings first.'); return; }
  } catch (e) { fail(e); return; }
  let stream;
  try { stream = await navigator.mediaDevices.getUserMedia({ audio: true }); }
  catch (_) { toast('The browser blocked the microphone. Allow it for this site.'); return; }
  const chunks = [];
  const rec = new MediaRecorder(stream);
  rec.ondataavailable = (e) => { if (e.data.size) chunks.push(e.data); };
  rec.onstop = async () => {
    clearTimeout(voice.timer);
    stream.getTracks().forEach((t) => t.stop());
    voice.on = false; voice.rec = null; micUi(false);
    const blob = new Blob(chunks, { type: rec.mimeType || 'audio/webm' });
    if (blob.size < 1500) return;
    const box = $('#cin');
    const note = h('div', { class: 'msg action' }, 'Transcribing…');
    const msgs = $('#msgs'); if (msgs) { msgs.append(note); msgs.scrollTop = msgs.scrollHeight; }
    try {
      const res = await fetch('/ui/stt', { method: 'POST', headers: { 'Content-Type': blob.type, 'X-Requested-With': 'tracker' }, body: blob });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) throw new Error(data.message || `Speech-to-text failed (${res.status})`);
      const input = $('#cin') || box;
      if (input && data.text) { input.value = (input.value ? input.value.replace(/\s*$/, ' ') : '') + data.text; input.focus(); }
      else if (!data.text) toast('I did not catch anything. Try again a bit closer to the mic.');
    } catch (e) { fail(e); }
    note.remove();
  };
  rec.start();
  voice.rec = rec; voice.on = true; voice.stream = stream; micUi(true);
  voice.timer = setTimeout(() => { if (voice.rec) voice.rec.stop(); }, 120000);
}

async function toJpeg(file) {
  // Shrink phone photos so the upload stays small and the model reads them quicker.
  const bmp = await createImageBitmap(file);
  const scale = Math.min(1, 1800 / Math.max(bmp.width, bmp.height));
  const canvas = document.createElement('canvas');
  canvas.width = Math.round(bmp.width * scale); canvas.height = Math.round(bmp.height * scale);
  canvas.getContext('2d').drawImage(bmp, 0, 0, canvas.width, canvas.height);
  return canvas.toDataURL('image/jpeg', 0.88);
}

async function send() {
  const input = $('#cin');
  const text = input.value.trim();
  const photos = state.photos || [];
  if ((!text && !photos.length) || state.chatBusy) return;
  if (voice.rec) { toast('Finish the recording first (tap the mic again).'); return; }
  state.conv.messages.push({ role: 'user', text: (photos.length ? `📷 ${photos.length} photo${photos.length > 1 ? 's' : ''} of notes\n` : '') + text });
  state.chatBusy = true; drawChat();
  try {
    const images = [];
    for (const f of photos) images.push(await toJpeg(f));
    state.photos = [];
    state.conv = await api('POST', `/chat/conversations/${state.conv.id}/messages`, { text, ...(images.length ? { images } : {}), ...(route().name === 'detail' ? { project_id: Number(route().id) } : {}) });
  } catch (e) {
    if (e.data && e.data.conversation) state.conv = e.data.conversation;
    state.conv.messages.push({ role: 'action', text: e.message });
  }
  state.chatBusy = false; drawChat();
  loadConvs();
  if (route().name === 'list') showList();
  else if (route().name === 'detail') showDetail(route().id);
}

/* -------------------------------------------------------------- boot */
buildShell();
window.addEventListener('hashchange', render);
render();
