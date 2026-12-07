'use strict';
/* "Changed since you last looked" for Tasker. Loaded after app.js and only decorates what app.js draws.

   - Project list: an "Updated" or "New" badge on projects that Claude or the API changed since you last looked,
     and a count in the browser tab title. The list is checked again every minute.
   - Inside a project: a banner, plus a highlight on each step, task, note, next step and log entry that changed.
     The project is marked as seen when you leave it, or when you press "Mark as seen".

   The server decides what counts (see seen.py). The page markup it relies on: a.name links in the list, #d-next and
   #d-notes, .stepcard with its input#nt-<step id>, .tasks li with its checkbox input#t<task id>, and #logbox .logitem. */
(() => {
  const BASE_TITLE = document.title || 'Tasker';
  const POLL_MS = 60000;
  const main = () => document.getElementById('main');

  const state = {
    unseen: new Map(),      // project id -> { new, since, changed_at }
    pid: null,              // the project page that is open, if any
    changes: null,          // what changed in that project (from /changes)
    loadingFor: null,
    scrolledFor: null,
  };

  async function call(method, path, body) {
    const res = await fetch('/ui' + path, {
      method,
      headers: { 'Content-Type': 'application/json', 'X-Requested-With': 'tracker' },
      body: body === undefined ? undefined : JSON.stringify(body),
    });
    if (!res.ok) throw new Error('Request failed (' + res.status + ')');
    return res.json();
  }

  function el(tag, cls, text) {
    const e = document.createElement(tag);
    if (cls) e.className = cls;
    if (text != null) e.textContent = text;
    return e;
  }

  const route = () => {
    const m = (location.hash || '#/').match(/^#\/p\/(\d+)$/);
    return m ? { name: 'detail', id: Number(m[1]) } : { name: 'other' };
  };

  function when(ts) {
    const d = new Date(ts);
    return isNaN(d) ? '' : d.toLocaleString([], { dateStyle: 'medium', timeStyle: 'short' });
  }

  /* ---------------------------------------------------------- list and tab title */
  async function refreshUnseen() {
    let data;
    try { data = await call('GET', '/unseen'); } catch (_) { return; }
    state.unseen = new Map(data.projects.map((p) => [p.id, p]));
    document.title = (data.count ? '(' + data.count + ') ' : '') + BASE_TITLE;
    decorateList();
  }

  function decorateList() {
    const links = document.querySelectorAll('#main a.name[href^="#/p/"]');
    links.forEach((a) => {
      const id = Number(a.getAttribute('href').slice(4));
      const info = state.unseen.get(id);
      const row = a.closest('.grid, .cardp');
      const pill = a.querySelector('.seen-pill');          // inside the link: in the table the link is the grid cell itself
      if (!info) {
        if (pill) pill.remove();
        if (row) row.classList.remove('has-update');
        return;
      }
      const text = info.new ? 'New' : 'Updated';
      const tip = (info.new ? 'Added by Claude or the API' : 'Changed by Claude or the API') + ' ' + when(info.changed_at);
      if (!pill) {
        const p = el('span', 'seen-pill' + (info.new ? ' new' : ''), text);
        p.title = tip;
        a.append(p);
      } else if (pill.textContent !== text) {
        pill.textContent = text;
        pill.classList.toggle('new', info.new);
        pill.title = tip;
      }
      if (row) row.classList.add('has-update');
    });
  }

  /* ---------------------------------------------------------------- project page */
  function mark(node, on) {
    if (node) node.classList.toggle('seen-fresh', !!on);
  }

  function pillIn(host, on, text) {
    if (!host) return;
    const have = host.querySelector(':scope > .seen-pill');
    if (on && !have) host.append(el('span', 'seen-pill', text || 'Updated'));
    if (!on && have) have.remove();
  }

  function countChanges(c) {
    return (c.next_step ? 1 : 0) + (c.overview ? 1 : 0) + c.stages.length + c.tasks.length + c.log.length;
  }

  function decorateDetail() {
    const c = state.changes;
    const box = main();
    if (!c || !box || route().name !== 'detail' || state.pid !== route().id) return;
    const show = c.unseen;

    // banner
    let banner = box.querySelector(':scope > .seen-banner');
    if (!show) { if (banner) banner.remove(); } else {
      const text = c.new ? 'New project: Claude or the API added it since you last looked.'
        : 'Claude or the API changed this project since you last looked' + (c.since ? ' (' + when(c.since) + ')' : '') + '. '
          + (countChanges(c) ? 'What changed is highlighted below.' : 'See the activity log for what changed.');
      if (!banner) {
        banner = el('div', 'seen-banner');
        banner.setAttribute('role', 'status');
        banner.append(el('span', 'msg'), (() => {
          const b = el('button', 'btn sm primary', 'Mark as seen');
          b.type = 'button';
          b.addEventListener('click', markSeenNow);
          return b;
        })());
        const back = box.querySelector(':scope > p');     // keep the "All projects" link on top
        if (back) back.after(banner); else box.prepend(banner);
      }
      const msg = banner.querySelector('.msg');
      if (msg.textContent !== text) msg.textContent = text;
    }

    // next step and overview
    const next = box.querySelector('#d-next');
    const over = box.querySelector('#d-notes');
    const nextRow = next && next.closest('.strip-row');
    const overPanel = over && over.closest('.panel');
    mark(nextRow, show && c.next_step);
    if (nextRow) pillIn(nextRow.querySelector('label.inl'), show && c.next_step);
    mark(overPanel, show && c.overview);
    if (overPanel) pillIn(overPanel.querySelector('label'), show && c.overview);

    // steps and tasks
    const stageSet = new Set(c.stages);
    const taskSet = new Set(c.tasks);
    let firstFresh = null;
    box.querySelectorAll('.stepcard').forEach((card) => {
      const add = card.querySelector('input[id^="nt-"]');
      const sid = add ? Number(add.id.slice(3)) : null;
      let fresh = show && stageSet.has(sid);
      card.querySelectorAll('.tasks li').forEach((li) => {
        const cb = li.querySelector('input[type=checkbox]');
        const tid = cb ? Number(cb.id.slice(1)) : null;
        const isFresh = show && taskSet.has(tid);
        mark(li, isFresh);
        pillIn(li.querySelector('label'), isFresh);
        if (isFresh) fresh = true;
      });
      const stepbox = card.querySelector('.stepbox');
      mark(stepbox, fresh);
      const bubble = card.querySelector('.bubble');
      const note = bubble && bubble.querySelector('textarea');
      mark(bubble, show && stageSet.has(sid) && note && note.value.trim() !== '');   // a step that only became current has no note to show
      pillIn(card.querySelector('.step-label'), fresh);
      if (fresh && !firstFresh) firstFresh = card;
    });

    // activity log entries (matched by their text, newest first)
    const pool = show ? c.log.slice() : [];
    box.querySelectorAll('#logbox .logitem').forEach((item) => {
      const meta = item.querySelector('.meta');
      const text = item.firstElementChild ? item.firstElementChild.textContent : '';
      const i = meta && /·\s*api\s*$/.test(meta.textContent) ? pool.indexOf(text) : -1;
      if (i >= 0) pool.splice(i, 1);
      mark(item, i >= 0);
    });

    // bring the first changed step into view once per visit
    if (firstFresh && state.scrolledFor !== state.pid) {
      state.scrolledFor = state.pid;
      const tl = firstFresh.closest('.timeline');
      if (tl) tl.scrollLeft = Math.max(0, firstFresh.offsetLeft - 16);
    }
  }

  async function loadChanges() {
    const id = route().id;
    state.loadingFor = id;
    try {
      const data = await call('GET', '/projects/' + id + '/changes');
      if (route().name !== 'detail' || route().id !== id) return;
      state.changes = data;
      state.pid = id;
      decorateDetail();
    } catch (_) { /* the page still works without highlights */ }
    state.loadingFor = null;
  }

  async function markSeenNow() {
    const c = state.changes, id = state.pid;
    if (!c || id == null) return;
    try { await call('POST', '/projects/' + id + '/seen', { upto: c.as_of }); } catch (_) { return; }
    state.unseen.delete(id);
    await loadChanges();
    refreshUnseen();
  }

  // Leaving a project counts as having looked at it, up to what the page was last shown.
  function leave(prev) {
    if (!prev || prev.name !== 'detail' || state.pid !== prev.id || !state.changes) return;
    const id = prev.id, upto = state.changes.as_of;
    state.unseen.delete(id);
    state.pid = null; state.changes = null; state.scrolledFor = null;
    call('POST', '/projects/' + id + '/seen', { upto }).catch(() => {}).then(refreshUnseen);
  }

  /* ---------------------------------------------------------------- keeping up */
  let pending = false;
  function onChange() {
    if (pending) return;
    pending = true;
    requestAnimationFrame(() => {
      pending = false;
      const r = route(), box = main();
      if (!box) return;
      if (r.name === 'detail') {
        // app.js redraws the whole page after every action; our marker disappears with it, so refetch then.
        if (!box.querySelector(':scope > .seen-marker')) {
          const m = el('span', 'seen-marker');
          m.hidden = true;
          box.append(m);
          if (state.pid !== r.id) { state.changes = null; state.scrolledFor = null; }
          if (state.loadingFor !== r.id) loadChanges();
        }
        decorateDetail();
      } else {
        decorateList();
      }
    });
  }

  let last = route();
  window.addEventListener('hashchange', () => {
    const prev = last;
    last = route();
    leave(prev);
  });

  function poll() {
    if (document.hidden) return;
    const before = JSON.stringify([...state.unseen.keys()].sort());
    refreshUnseen().then(() => {
      const after = JSON.stringify([...state.unseen.keys()].sort());
      // a project was added or changed while the list is open: redraw it so the new rows and badges appear
      if (before !== after && route().name === 'other' && !document.querySelector('dialog[open]') && typeof showList === 'function'
          && (location.hash === '' || location.hash === '#/')) showList();
    });
  }

  const app = document.getElementById('app');
  if (app) new MutationObserver(onChange).observe(app, { childList: true, subtree: true });
  document.addEventListener('visibilitychange', () => { if (!document.hidden) poll(); });
  setInterval(poll, POLL_MS);
  refreshUnseen();
  onChange();
})();
