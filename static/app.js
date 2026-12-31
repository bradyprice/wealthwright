'use strict';

/* ================================================================ basics */

const $ = (sel, root = document) => root.querySelector(sel);
const view = $('#view');
const state = {
  accounts: [], categories: [], accountTypes: [], today: new Date().toISOString().slice(0, 10),
  dbPath: '', backupDir: '',
  tx: { month: null, period: 'month', start: '', end: '', account_id: '', account_not: '', category_id: '', category_not: '', q: '', hidden: '', tag: '', import_id: '', import_label: '', selected: new Set(), offset: 0 },
  budgetMonth: null,
  budgetView: 'budget',
  compare: { preset: 'prev3', months: [], focus: '' },
  cards: [],
  charts: [],
};

function h(tag, props, ...kids) {
  const el = document.createElement(tag);
  let value;
  for (const [k, v] of Object.entries(props || {})) {
    if (v == null || v === false) continue;
    if (k === 'class') el.className = v;
    else if (k === 'value') value = v;
    else if (k.startsWith('on') && typeof v === 'function') el.addEventListener(k.slice(2), v);
    else if (k === 'checked' || k === 'disabled' || k === 'open') el[k] = !!v;
    else if (k === 'style') el.style.cssText = v;
    else el.setAttribute(k, v === true ? '' : v);
  }
  for (const kid of kids.flat(Infinity)) {
    if (kid == null || kid === false) continue;
    el.append(kid instanceof Node ? kid : document.createTextNode(String(kid)));
  }
  if (value !== undefined) el.value = value;
  return el;
}

function setView(...kids) {
  view.replaceChildren(...kids.flat(Infinity).filter((k) => k != null && k !== false));
}

async function api(method, path, body) {
  const opt = { method, headers: {} };
  if (method !== 'GET') {
    opt.headers['Content-Type'] = 'application/json';
    opt.body = JSON.stringify(body || {});
  }
  let res;
  try { res = await fetch(path, opt); } catch { throw new Error('Wealthwright isn’t running. Start it again, then reload this page.'); }
  const data = await res.json().catch(() => null);
  if (!res.ok) throw new Error((data && data.error) || `Request failed (${res.status})`);
  return data;
}

const USD = new Intl.NumberFormat('en-US', { style: 'currency', currency: 'USD' });
const USD0 = new Intl.NumberFormat('en-US', { style: 'currency', currency: 'USD', maximumFractionDigits: 0 });
const COMPACT = new Intl.NumberFormat('en-US', { style: 'currency', currency: 'USD', notation: 'compact', maximumFractionDigits: 1 });
const money = (c, whole = false) => (c == null ? '—' : (whole ? USD0 : USD).format(c / 100));
const dollars = (c) => (c == null ? '' : (c / 100).toFixed(2));
function toCents(v) {
  const s = String(v ?? '').replace(/[$,\s]/g, '');
  if (s === '' || s === '-' || s === '.') return null;
  const n = Number(s);
  return Number.isFinite(n) ? Math.round(n * 100) : null;
}
function amountEl(c) {
  return h('span', { class: 'num' + (c > 0 ? ' pos' : '') }, (c > 0 ? '+' : '') + money(c));
}

/** A small line drawing. Buttons side by side all use these, never a text character, so they match and line up. */
function lineIcon(paths) {
  const ns = 'http://www.w3.org/2000/svg';
  const svg = document.createElementNS(ns, 'svg');
  for (const [k, v] of Object.entries({ viewBox: '0 0 24 24', width: 16, height: 16, fill: 'none', stroke: 'currentColor',
    'stroke-width': 2, 'stroke-linecap': 'round', 'stroke-linejoin': 'round', 'aria-hidden': 'true' })) svg.setAttribute(k, v);
  for (const d of paths) { const el = document.createElementNS(ns, 'path'); el.setAttribute('d', d); svg.append(el); }
  return svg;
}
const eyeIcon = (off) => lineIcon(['M2 12s3.5-7 10-7 10 7 10 7-3.5 7-10 7S2 12 2 12z', 'M12 9a3 3 0 1 0 0 6 3 3 0 0 0 0-6z', ...(off ? ['M4 4l16 16'] : [])]);
const noteIcon = () => lineIcon(['M4 4h16v12H8l-4 4z', 'M8 8.5h8', 'M8 12h5']);
const scissorsIcon = () => lineIcon(['M6 3a3 3 0 1 0 0 6 3 3 0 0 0 0-6z', 'M6 15a3 3 0 1 0 0 6 3 3 0 0 0 0-6z', 'M20 4L8.1 15.9', 'M14.5 14.5L20 20', 'M8.1 8.1L12 12']);
const dotsIcon = () => lineIcon(['M5 12h.01', 'M12 12h.01', 'M19 12h.01']);
const tagIcon = () => lineIcon(['M3.5 12.5v-9h9l8.5 8.5-9 9z', 'M8 8h.01']);
const trashIcon = () => lineIcon(['M4 6h16', 'M9 6V3.5h6V6', 'M6 6l1 14.5h10L18 6', 'M10 10.5v6', 'M14 10.5v6']);
const ruleIcon = () => lineIcon(['M13 2.5L4.5 13.5H12l-1 8 8.5-11H12z']);  // a bolt: it happens by itself from now on
const repeatIcon = () => lineIcon(['M20.5 12a8.5 8.5 0 1 1-2.6-6.1L20.5 8.5', 'M20.5 3.5v5h-5']);
const bucketIcon = () => lineIcon(['M4.5 9h15l-2 11.5h-11z', 'M5.5 9a6.5 6 0 0 1 13 0']);

const MONTHS = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];
const thisMonth = () => state.today.slice(0, 7);
function monthLabel(m) { const [y, mo] = m.split('-').map(Number); return `${MONTHS[mo - 1]} ${y}`; }
function monthAdd(m, n) {
  let [y, mo] = m.split('-').map(Number);
  const t = y * 12 + (mo - 1) + n;
  return `${Math.floor(t / 12)}-${String((t % 12) + 1).padStart(2, '0')}`;
}
function monthEnd(m) { const [y, mo] = m.split('-').map(Number); return `${m}-${String(new Date(y, mo, 0).getDate()).padStart(2, '0')}`; }
function shortDate(d) { const [y, m, dd] = d.split('-').map(Number); return `${m}/${dd}/${String(y).slice(2)}`; }
function daysSince(d) { return Math.round((new Date(state.today) - new Date(d)) / 86400000); }
function debounce(fn, ms) { let t; return (...a) => { clearTimeout(t); t = setTimeout(() => fn(...a), ms); }; }
const field = (label, input, cls = '') => h('label', { class: 'field ' + cls }, label, input);
/** A button. While what it started is still going, it shows a spinner (after a moment, so quick things don't flicker)
 *  and more clicks do nothing. */
function btn(label, onclick, cls = '') {
  const el = h('button', { class: cls, onclick: async (e) => {
    if (el.busy) return;
    const going = onclick(e);
    if (!going || typeof going.then !== 'function') return;
    el.busy = true;
    const show = setTimeout(() => { el.classList.add('busy'); el.setAttribute('aria-busy', 'true'); }, 200);
    try { await going; } finally {
      clearTimeout(show);
      el.busy = false;
      el.classList.remove('busy');
      el.removeAttribute('aria-busy');
    }
  } }, label);
  return el;
}
const catById = (id) => state.categories.find((c) => c.id === Number(id));
const acctById = (id) => state.accounts.find((a) => a.id === Number(id));
const isLiability = (type) => ['credit_card', 'loan', 'mortgage'].includes(type);
const SPENDING_TYPES = ['checking', 'savings', 'credit_card', 'venmo', 'cash'];

function toast(msg, { error = false, action = null, timeout = 4500 } = {}) {
  const el = h('div', { class: 'toast' + (error ? ' error' : ''), role: error ? 'alert' : 'status' }, h('span', {}, msg));
  if (action) el.append(h('button', { onclick: () => { el.remove(); action.fn(); } }, action.label));
  $('#toasts').append(el);
  setTimeout(() => el.remove(), action ? Math.max(timeout, 9000) : timeout);
}
const fail = (e) => toast(e.message || String(e), { error: true });

function modal(title, body, buttons = [], { wide = false } = {}) {
  const d = $('#modal');
  d.classList.toggle('wide', wide);
  d.replaceChildren(
    h('div', { class: 'modal-head' }, h('h2', {}, title),
      h('button', { class: 'icon', 'aria-label': 'Close', onclick: () => d.close() }, '✕')),
    h('div', { class: 'modal-body' }, body),
    h('div', { class: 'modal-foot' }, buttons));
  if (!d.open) d.showModal();
  return () => d.close();
}

/** Top-level categories, each with its sub-categories in `kids`. */
function catTree() {
  const tops = state.categories.filter((c) => !c.parent_id).map((c) => ({ ...c, kids: [] }));
  const byId = new Map(tops.map((t) => [t.id, t]));
  for (const c of state.categories) if (c.parent_id && byId.has(c.parent_id)) byId.get(c.parent_id).kids.push(c);
  return tops;
}
const catLabel = (c) => (c ? (c.parent_name ? `${c.parent_name} › ${c.name}` : c.name) : 'Uncategorized');

function categorySelect(value, onchange, { cls = '', blank = 'Uncategorized', all = false, exclude = null } = {}) {
  const opts = all
    ? [h('option', { value: '' }, 'All categories'), h('option', { value: 'none' }, 'Uncategorized')]
    : [h('option', { value: '' }, blank)];
  for (const t of catTree()) {
    if (t.id === exclude) continue;
    const kids = t.kids.filter((k) => k.id !== exclude);
    if (!kids.length) { opts.push(h('option', { value: String(t.id) }, t.name)); continue; }
    // A top-level category with sub-categories: pick the parent itself, or one of its subs.
    opts.push(h('optgroup', { label: t.name },
      h('option', { value: String(t.id) }, all ? `All ${t.name}` : `${t.name} (general)`),
      kids.map((k) => h('option', { value: String(k.id) }, k.name))));
  }
  const s = h('select', { class: cls, 'aria-label': 'Category' }, opts);
  s.value = value == null ? '' : String(value);
  if (onchange) s.addEventListener('change', () => onchange(s.value));
  return s;
}

function accountSelect(value, onchange, { blank = 'All accounts', allowNew = false, includeClosed = false } = {}) {
  const s = h('select', { 'aria-label': 'Account' }, h('option', { value: '' }, blank),
    state.accounts.filter((a) => includeClosed || !a.closed || a.id === Number(value))
      .map((a) => h('option', { value: String(a.id) }, a.name)),
    allowNew && h('option', { value: '__new' }, '+ New account…'));
  s.value = value == null ? '' : String(value);
  if (onchange) s.addEventListener('change', () => onchange(s.value));
  return s;
}

/**
 * A filter that picks several things at once, or everything except several: a button that opens a checklist.
 * items: [{ value, label, parent?, parentLabel? }]; an item with `parent` sits under it and comes along when
 * its parent is picked. onchange(values, exclude) runs on every change.
 */
function multiPicker({ noun, items, values = [], exclude = false, onchange }) {
  const picked = new Set(values.map(String));
  let out = exclude;
  const byValue = new Map(items.map((it) => [String(it.value), it]));
  const text = h('span');
  const button = h('button', { class: 'picker-btn', 'aria-haspopup': 'true', 'aria-expanded': 'false',
    onclick: (e) => { e.stopPropagation(); panel.classList.contains('hidden') ? open() : close(); } },
  text, h('span', { class: 'caret', 'aria-hidden': 'true' }, '▾'));
  const only = h('button', { type: 'button', class: 'seg', onclick: () => setMode(false) }, 'Only these');
  const except = h('button', { type: 'button', class: 'seg', onclick: () => setMode(true) }, 'All except these');
  const find = h('input', { type: 'search', placeholder: `Find ${noun}…`, 'aria-label': `Find ${noun}`, oninput: () => draw() });
  const list = h('div', { class: 'picker-list', role: 'group', 'aria-label': noun });
  const panel = h('div', { class: 'picker-panel hidden', onclick: (e) => e.stopPropagation(),
    onkeydown: (e) => { if (e.key === 'Escape') { close(); button.focus(); } } },
  h('div', { class: 'seg-row' }, only, except), items.length > 10 && find, list,
  h('div', { class: 'picker-foot' },
    h('button', { type: 'button', class: 'link', onclick: () => { picked.clear(); changed(); } }, 'Clear'),
    h('button', { type: 'button', class: 'link', onclick: () => { close(); button.focus(); } }, 'Done')));

  const outside = () => close();
  function open() {
    panel.classList.remove('hidden'); button.setAttribute('aria-expanded', 'true');
    panel.style.left = ''; panel.style.right = '';
    if (panel.getBoundingClientRect().right > document.documentElement.clientWidth - 8) {  // keep it on screen
      panel.style.left = 'auto'; panel.style.right = '0';
    }
    document.addEventListener('click', outside);
    (items.length > 10 ? find : list.querySelector('input'))?.focus();
  }
  function close() {
    panel.classList.add('hidden'); button.setAttribute('aria-expanded', 'false');
    document.removeEventListener('click', outside);
  }
  function setMode(ex) { out = ex; changed(); }
  function changed() { paint(); draw(); onchange([...picked], out); }
  function paint() {
    const names = [...picked].map((v) => byValue.get(v)?.label).filter(Boolean);
    text.textContent = !names.length ? `All ${noun}`
      : (out ? 'All except ' : '') + (names.length <= 2 ? names.join(', ') : `${names[0]} +${names.length - 1} more`);
    button.classList.toggle('on', names.length > 0);
    button.title = names.length ? (out ? 'Leaving out: ' : 'Only: ') + names.join(', ') : '';
    only.classList.toggle('on', !out); except.classList.toggle('on', out);
    only.setAttribute('aria-pressed', String(!out)); except.setAttribute('aria-pressed', String(out));
  }
  function draw() {
    const f = find.value.trim().toLowerCase();
    const shown = items.filter((it) => !f || it.label.toLowerCase().includes(f) || (it.parentLabel || '').toLowerCase().includes(f));
    list.replaceChildren(...shown.map((it) => {
      const v = String(it.value);
      const viaParent = it.parent != null && picked.has(String(it.parent));
      const cb = h('input', { type: 'checkbox', checked: picked.has(v) || viaParent, disabled: viaParent,
        onchange: () => { cb.checked ? picked.add(v) : picked.delete(v); changed(); } });
      return h('label', { class: 'picker-item' + (it.parent != null ? ' sub' : '') + (it.top ? ' top' : ''), title: viaParent ? `Comes with ${it.parentLabel}` : '' },
        cb, h('span', {}, it.label));
    }));
    if (!shown.length) list.append(h('div', { class: 'muted small', style: 'padding:6px 8px' }, `No ${noun} match.`));
  }
  paint(); draw();
  return h('div', { class: 'picker' }, button, panel);
}

function cssVar(name) { return getComputedStyle(document.documentElement).getPropertyValue(name).trim(); }
function alpha(hex, a) {
  const m = hex.replace('#', '').match(/.{2}/g);
  return m ? `rgba(${m.map((x) => parseInt(x, 16)).join(',')},${a})` : hex;
}
function destroyCharts() { state.charts.forEach((c) => c.destroy()); state.charts = []; }

/* ================================================================ router */

const routes = {
  dashboard: renderDashboard, transactions: renderTransactions, budget: renderBudget,
  trends: () => renderReports(new URLSearchParams('tab=months')),  // Trends is Reports' Month by month tab now
  accounts: renderAccounts, import: renderImport, rules: renderRules, settings: renderSettings, checklist: renderChecklist,
  returns: renderReturns, customize: renderCustomize, setup: renderSetup,
  recurring: renderRecurring, review: renderReview, reports: renderReports,
};
const NAV_PARENT = { returns: 'transactions', review: 'transactions', trends: 'reports' };  // pages without their own sidebar link

/* The sidebar and the Go to… menu, from one list: group, then [route, name, what it's for, more words to find it by,
   'menu' for a page reached from another one (in Go to… but not the sidebar)]. */
const PAGES = [
  ['Every week', [
    ['dashboard', 'Dashboard', 'Where things stand: net worth, this month’s spending against the budget, and anything that needs you.', 'home overview net worth'],
    ['import', 'Import', 'Bring in bank files, or see what came in by itself from your Downloads folder.', 'download upload file csv qfx pdf statement bank'],
    ['transactions', 'Transactions', 'Every transaction: categorize, split, tag, hide, and mark ones that repeat as recurring.', 'categorize search split tag'],
    ['review', 'Review', 'On Transactions: large charges, new subscriptions and price changes from the last 60 days, to look over.', 'large unusual new subscription price change', 'menu'],
    ['returns', 'Returns', 'On Transactions: purchases with a matching refund, to hide both or keep.', 'refund return credit', 'menu'],
    ['accounts', 'Accounts', 'Every account and its balance: update balances, and check accounts against their statements.', 'balance net worth statement card bank'],
    ['checklist', 'Checklist', 'Your own weekly and end-of-month to-do list.', 'todo routine tasks'],
  ]],
  ['Planning', [
    ['budget', 'Budget', 'This month against your budget, category by category, and your savings buckets.', 'buckets sinking funds plan'],
    ['recurring', 'Recurring', 'Bills and subscriptions and what they cost a year; where your checking balance is heading, card payments included.', 'bills subscriptions cash flow forecast credit card due'],
  ]],
  ['Looking back', [
    ['reports', 'Reports', 'Any stretch of dates: where the money went, spending and net worth over the years, taxes, tags, and month by month by category.', 'trends history taxes year spending over time lifestyle invest net worth assets debts'],
    ['reports?tab=email', 'Emailed report', 'On Reports: who the monthly report goes to, connecting Gmail, and sending it by itself each month.', 'email gmail send monthly report automatic', 'menu'],
  ]],
  ['Setup', [
    ['rules', 'Rules & categories', 'Your categories and budgets, and the rules that sort transactions.', 'rules categories savings'],
    ['customize', 'Customize', 'What the dashboard and the emailed report show, and cards to add to them.', 'dashboard cards layout ai'],
    ['settings', 'Settings', 'Where your data is kept, backups, export, the theme, the setup guide, and updates.', 'backup data export theme dark update version setup guide onedrive'],
  ]],
];

function buildNav() {
  $('#nav').replaceChildren(...PAGES.flatMap(([group, pages]) => [h('div', { class: 'side-group' }, group),
    ...pages.filter((p) => p[4] !== 'menu').map(([route, name]) => h('a', { href: `#/${route}`, 'data-route': route }, name))]));
  $('#goto').addEventListener('click', gotoMenu);
  document.addEventListener('keydown', (e) => {
    if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'k' && !$('#modal').open) { e.preventDefault(); gotoMenu(); }
  });
}

const GOTO_ACTIONS = [
  ['Update balances', 'Type in today’s balance for each account; the ones over a week old come first.', 'balance balances net worth update', () => updateBalancesModal()],
  ['Net worth over time', 'By account or kind, from every update to year by year, as far back as your balances go.', 'net worth history chart assets debts growth trend', () => { location.hash = '#/reports?tab=networth'; }],
];

/** Every page, what it's for, and a routine: from anywhere with Ctrl+K. Type to narrow it down; Enter opens the first. */
function gotoMenu() {
  const search = h('input', { type: 'search', placeholder: 'Find a page: bills, taxes, balances…', 'aria-label': 'Find a page' });
  let close = () => {};
  const items = PAGES.flatMap(([group, pages]) => pages.map(([route, name, what, words]) => ({ group, name,
    find: `${name} ${what} ${words}`.toLowerCase(),
    el: h('a', { class: 'goto-item', href: `#/${route}`, onclick: () => close() }, h('b', {}, name), h('span', { class: 'muted small' }, what)) })));
  // Things to do, not pages: they open their window wherever you are.
  for (const [name, what, words, fn] of GOTO_ACTIONS) {
    items.unshift({ group: 'Do it now', name, find: `${name} ${what} ${words}`.toLowerCase(),
      el: h('a', { class: 'goto-item', href: '#', onclick: (e) => { e.preventDefault(); close(); fn(); } }, h('b', {}, name), h('span', { class: 'muted small' }, what)) });
  }
  const groups = ['Do it now', ...PAGES.map(([group]) => group)];
  const heads = new Map(groups.map((group) => [group, h('div', { class: 'side-group' }, group)]));
  const list = h('div', { class: 'goto-list' }, groups.map((group) => [heads.get(group), items.filter((i) => i.group === group).map((i) => i.el)]));
  const shown = () => items.filter((i) => !i.el.hidden);
  const routine = h('div', { class: 'goto-routine small' },
    h('div', {}, h('b', {}, 'Each week: '), 'Import → Transactions (its Review and Returns first, then categorize and mark repeats as recurring) → Update balances → Checklist'),
    h('div', {}, h('b', {}, 'Each month: '), 'Budget, then Reports. Before a big bill: Recurring → Cash flow.'));
  search.addEventListener('input', () => {
    const words = search.value.toLowerCase().split(/\s+/).filter(Boolean);
    for (const i of items) i.el.hidden = !words.every((w) => i.find.includes(w));
    for (const [group, el] of heads) el.hidden = !items.some((i) => i.group === group && !i.el.hidden);
    routine.hidden = words.length > 0;
  });
  search.addEventListener('keydown', (e) => {
    if (e.key === 'Enter' && shown()[0]) { e.preventDefault(); shown()[0].el.click(); }
    if (e.key === 'ArrowDown' && shown()[0]) { e.preventDefault(); shown()[0].el.focus(); }
  });
  list.addEventListener('keydown', (e) => {
    if (e.key !== 'ArrowDown' && e.key !== 'ArrowUp') return;
    e.preventDefault();
    const s = shown().map((i) => i.el), k = s.indexOf(document.activeElement) + (e.key === 'ArrowDown' ? 1 : -1);
    (k < 0 ? search : s[Math.min(k, s.length - 1)]).focus();
  });
  close = modal('Go to', h('div', { class: 'goto-body' }, search, routine, list));
  search.focus();
}

async function refreshMeta() {
  const b = await api('GET', '/api/bootstrap');
  if (state.stamp && state.stamp !== b.stamp) { location.reload(); return new Promise(() => {}); }  // updated since this tab opened
  state.stamp = b.stamp;
  Object.assign(state, { accounts: b.accounts, categories: b.categories, accountTypes: b.account_types,
    today: b.today, dbPath: b.db_path, backupDir: b.backup_dir, backupProblem: b.backup_problem, returnsPending: b.returns,
    suggestions: b.suggestions, household: b.household, demo: b.demo, practice: b.practice, setupDone: b.setup_done, update: b.update,
    reviewPending: b.review });
  paintReturnsBadge();
  paintReviewBadge();
  paintSuggestionsBadge();
  $('#side-foot').replaceChildren(...[b.household && h('div', {}, b.household), b.demo && h('div', { class: 'badge warn' }, 'Demo: made-up data'),
    b.practice && h('div', { class: 'badge warn' }, 'Practice: starts over each time'),
    h('div', {}, `Version ${b.version} · `, btn('Quit', quitApp, 'link')), updateLine(b.update)].filter(Boolean));
}

/** A newer version, in the sidebar: one click to install it, or a link for a copy run from the source code. */
function updateLine(u) {
  if (!u || !u.version) return null;
  if (!u.can_install) return h('div', { class: 'badge ok' }, `Version ${u.version} is out · `, h('a', { href: u.page, target: '_blank', rel: 'noopener' }, 'Get it'));
  return h('div', { class: 'badge ok' }, `Version ${u.version} is out · `, btn('Update now', updateNow, 'link'));
}

/** After an update: a window with what changed since the version you had. `all`: this version's, from Updates. */
async function showWhatsNew(all = false) {
  if (!all && (state.demo || state.practice || !state.setupDone)) return;
  let r;
  try { r = await api('GET', '/api/whatsnew' + (all ? '?all=1' : '')); } catch (e) { return all ? fail(e) : null; }
  if (!r.sections.length || $('#modal').open) return;
  if (!all) api('POST', '/api/whatsnew/seen', {}).catch(() => {});
  const inline = (text) => text.split(/(\*\*[^*]+\*\*|`[^`]+`)/).map((part) => (part.startsWith('**') && part.endsWith('**') && part.length > 4
    ? h('b', {}, part.slice(2, -2)) : part.startsWith('`') && part.endsWith('`') && part.length > 2 ? h('code', {}, part.slice(1, -1)) : part));
  const body = r.sections.map((s) => {
    const out = r.sections.length > 1 ? [h('h3', { style: 'margin:14px 0 6px' }, `Version ${s.version}`)] : [];
    let list = null;
    for (const line of s.lines) {
      if (line.item) {
        if (!list) out.push(list = h('ul', { style: 'margin:6px 0; padding-left:20px' }));
        list.append(h('li', { style: 'margin:4px 0' }, inline(line.text)));
      } else {
        list = null;
        out.push(h('p', { class: 'muted small' }, inline(line.text)));
      }
    }
    return out;
  });
  const close = modal(`What’s new in Wealthwright ${r.version}`, h('div', {}, body), [btn('Got it', () => close(), 'primary')]);
}

async function updateNow() {
  toast('Getting the new version ready…');
  let r;
  try { r = await api('POST', '/api/updates/install', {}); } catch (e) { return fail(e); }
  const note = h('p', { class: 'muted' }, 'Your data stays as it is. This page comes back by itself in a minute or so.');
  document.body.replaceChildren(h('main', { style: 'max-width:420px; margin:18vh auto; text-align:center; padding:0 20px' },
    h('h1', {}, `Updating to version ${r.version}`), note));
  for (const end = Date.now() + 240000; Date.now() < end;) {
    await new Promise((ok) => setTimeout(ok, 2000));
    try {
      const v = await (await fetch('/api/version')).json();
      if (v.stamp && v.stamp !== state.stamp) { location.reload(); return; }
    } catch { /* still being put in */ }
  }
  note.textContent = 'It’s taking longer than expected. Open Wealthwright from the Start menu.';
}

async function quitApp() {
  let r;
  try { r = await api('POST', '/api/quit', { page: true }); } catch (e) { return fail(e); }
  document.body.replaceChildren(h('main', { style: 'max-width:420px; margin:18vh auto; text-align:center; padding:0 20px' },
    h('h1', {}, 'Wealthwright is closed'), h('p', { class: 'muted' }, 'Your data is saved. You can close this tab, and start Wealthwright again whenever you like.'),
    r.updating && h('p', { class: 'muted' }, `Version ${r.updating} is being installed now, so it’s ready next time.`)));
}

async function render() {
  const [name, query] = (location.hash.replace(/^#\/?/, '') || 'dashboard').split('?');
  const fn = routes[name] || renderDashboard;
  document.querySelectorAll('.side a').forEach((a) => a.classList.toggle('active', a.dataset.route === (routes[name] ? NAV_PARENT[name] || name : 'dashboard')));
  destroyCharts();
  if (state.route && state.route !== name) window.scrollTo(0, 0);
  state.route = name;
  try {
    await fn(new URLSearchParams(query || ''));
  } catch (e) {
    setView(h('div', { class: 'alert' }, h('b', {}, 'Something went wrong.'), h('span', {}, e.message)));
  }
}

window.addEventListener('hashchange', render);
try {
  const theme = localStorage.getItem('wealthwright-theme');
  if (theme) document.documentElement.dataset.theme = theme;
} catch { /* storage blocked: follow the system theme */ }
buildNav();
(async () => {
  try { await refreshMeta(); } catch (e) { fail(e); }
  await render();
  showWhatsNew();
  scanInbox(true);
  autoSync();
})();

/* Auto-import: ask the server to look in the watched folder. Called on load and whenever you come back to
   this tab (after downloading files in another one). */
let lastScan = 0;
async function scanInbox(force = false) {
  if (state.demo || (!force && Date.now() - lastScan < 4000)) return;
  lastScan = Date.now();
  let r;
  try { r = await api('POST', '/api/inbox/scan'); } catch { return; }
  if (!r.new || !r.new.length) return;
  const done = r.new.filter((n) => n.status === 'imported');
  const look = r.new.filter((n) => n.status !== 'imported');
  const added = done.reduce((t, n) => t + n.added, 0);
  const parts = [];
  if (done.length) parts.push(`Imported ${done.length} file${done.length === 1 ? '' : 's'} from your Downloads folder (${added} new transaction${added === 1 ? '' : 's'})`);
  if (look.length) parts.push(`${look.length} file${look.length === 1 ? ' needs' : 's need'} a look`);
  toast(parts.join('. ') + '.', look.length ? { action: { label: 'Review', fn: () => { location.hash = '#/import'; } } } : {});
  await refreshMeta();
  if (!$('#modal').open) render();
}
window.addEventListener('focus', () => { scanInbox(); autoSync(); });

/* ================================================================ savings switch */

/* Categories marked "savings" (Rules & categories) can be left out of Budget's totals with its switch (Budget and
   Compare share it). It's remembered in this browser. Reports' Month by month shows savings as a line of their own instead. */
function savingsPrefs() { try { return JSON.parse(localStorage.getItem('wealthwright-savings') || '{}'); } catch { return {}; } }
const savingsOn = (page) => savingsPrefs()[page] !== false;
const withSavings = (url, page) => (savingsOn(page) ? url : url + (url.includes('?') ? '&' : '?') + 'savings=0');
function savingsSwitch(page) {
  const names = state.categories.filter((c) => c.savings).map((c) => c.name);
  if (!names.length) return null;
  const cb = h('input', { type: 'checkbox', checked: savingsOn(page), onchange: () => {
    const p = savingsPrefs(); p[page] = cb.checked;
    try { localStorage.setItem('wealthwright-savings', JSON.stringify(p)); } catch { /* not remembered */ }
    render();
  } });
  return h('label', { class: 'check savings-switch', title: `Savings categories: ${names.join(', ')}. Off leaves them out of the budget’s totals.` },
    cb, cb.checked ? 'Include savings' : `Include savings (${names.length} left out)`);
}

/* ================================================================ dashboard */

function kpi(label, value, sub, cls = '') {
  return h('div', { class: 'card kpi ' + cls }, h('div', { class: 'label' }, label), h('div', { class: 'value' }, value), sub);
}

function welcome() {
  return h('div', { class: 'card empty' },
    h('h2', {}, 'Welcome to Wealthwright'),
    h('p', {}, 'Everything stays on this computer, in one file.'),
    h('div', { class: 'toolbar', style: 'justify-content:center' }, btn('Add an account', () => accountModal()),
      btn('Start the setup guide', () => { location.hash = '#/setup'; }, 'primary')));
}

async function renderDashboard() {
  if (!state.accounts.length && state.setupDone === false) { location.replace('#/setup'); return; }
  const [d, shown, setup] = await Promise.all([api('GET', '/api/dashboard'), api('GET', '/api/cards'),
    state.setupDone === false ? api('GET', '/api/setup') : null]);
  if (!state.accounts.length) return setView(welcome());
  const m = d.month;
  const kids = [h('div', { class: 'head' }, h('h1', {}, 'Dashboard'), h('span', { class: 'spacer' }),
    h('a', { class: 'btn', href: '#/accounts?update=1' }, 'Update balances'),
    h('a', { class: 'btn', href: '#/import' }, 'Import files'))];
  if (setup) kids.push(gettingStartedEl(setup));

  if (state.backupProblem) {
    kids.push(h('div', { class: 'alert' }, h('b', {}, 'Backup'), h('span', {}, state.backupProblem), h('a', { href: '#/settings?show=backups' }, 'Look')));
  }
  if (d.uncategorized.count) {
    kids.push(h('div', { class: 'alert' }, h('b', {}, `${d.uncategorized.count} uncategorized`),
      h('span', {}, `transactions in ${monthLabel(m)} (${money(d.uncategorized.outflow)} out, ${money(d.uncategorized.inflow)} in) aren't counted in spending or income yet.`),
      h('a', { href: `#/transactions?month=${m}&category_id=none` }, 'Categorize')));
  }
  if (d.returns) {
    kids.push(h('div', { class: 'alert' }, h('b', {}, `${d.returns} return${d.returns === 1 ? '' : 's'} to review`),
      h('span', {}, 'Purchases with a matching credit. Both count until you mark them a return or not.'),
      h('a', { href: '#/returns' }, 'Review')));
  }
  if (state.reviewPending) {
    kids.push(h('div', { class: 'alert' }, h('b', {}, `${plural(state.reviewPending, 'charge')} to look at`),
      h('span', {}, 'Large charges, new subscriptions or price changes from the last 60 days.'),
      h('a', { href: '#/review' }, 'Review')));
  }
  if (state.returnsPending !== d.returns) { state.returnsPending = d.returns; paintReturnsBadge(); }
  const auto = await api('GET', '/api/report/auto').catch(() => null);
  if (auto && auto.enabled && auto.state === 'waiting') {
    kids.push(h('div', { class: 'alert' }, h('b', {}, `${auto.label} report`),
      h('span', {}, `is waiting on ${auto.waiting_on.join(', ')}. It emails itself once their files are in.`),
      h('a', { href: '#/import' }, 'Import files')));
  }
  if (d.stale.length) {
    kids.push(h('div', { class: 'alert' }, h('b', {}, 'Out-of-date balances'),
      h('span', {}, `${d.stale.map((s) => s.name).join(', ')} — not updated in over a month, so net worth may be off.`),
      h('a', { href: '#/accounts?update=1' }, 'Update')));
  }

  const part = {}, half = {};
  const nwSub = d.nw_change == null
    ? h('div', { class: 'sub muted' }, 'Change shows once there’s a month of history')
    : h('div', { class: 'sub ' + (d.nw_change >= 0 ? 'pos' : 'neg') },
      `${d.nw_change >= 0 ? '▲' : '▼'} ${money(Math.abs(d.nw_change), true)} since end of ${monthLabel(monthAdd(m, -1))}`);
  part.networth = [h('div', { class: 'grid kpis' },
    kpi('Net worth', money(d.net_worth, true), nwSub, 'big'),
    kpi('Assets', money(d.assets, true)),
    kpi('Debts', money(d.liabilities, true)),
    d.owed ? kpi('Owed to you', money(d.owed), h('div', { class: 'sub muted' }, 'Reimbursable, not paid back yet')) : null)];

  const saved = d.income - d.spending;
  part.month = [h('h3', {}, monthLabel(m)), h('div', { class: 'grid kpis' },
    kpi('Income', money(d.income, true)),
    kpi('Spending', money(d.spending, true), d.budget_total
      ? h('div', { class: 'sub muted' }, `${Math.round((d.spending / d.budget_total) * 100)}% of ${money(d.budget_total, true)} budget`)
      : h('div', { class: 'sub' }, h('a', { href: '#/budget' }, 'Set a budget'))),
    kpi(saved >= 0 ? 'Saved' : 'Overspent', money(Math.abs(saved), true), null, saved >= 0 ? '' : 'neg'))];

  const nwCanvas = h('canvas', { 'aria-label': 'Net worth over time', role: 'img' });
  const cfCanvas = h('canvas', { 'aria-label': 'Income and spending by month', role: 'img' });
  half.nw_chart = h('div', { class: 'card' }, h('div', { style: 'display:flex; align-items:baseline; justify-content:space-between' }, h('h2', {}, 'Net worth'), h('a', { class: 'small', href: '#/reports?tab=networth' }, 'By account, all time →')),
      d.nw_series.length > 1 ? h('div', { class: 'chart-box' }, nwCanvas)
        : h('p', { class: 'muted' }, 'The chart fills in as you record balances. You can paste past month-end balances from an account’s history on the Accounts page.'));
  half.cashflow = h('div', { class: 'card' }, h('h2', {}, 'Income vs. spending'), h('div', { class: 'chart-box' }, cfCanvas));

  const maxCat = Math.max(1, ...d.by_category.map((c) => c.amount));
  const recent = d.recent.map((t) => h('div', { class: 'catline recent' },
    h('span', { class: 'muted small' }, shortDate(t.date)),
    h('span', { class: 'ellipsis' }, t.payee, h('span', { class: 'muted small' }, ' · ' + (t.splits.length ? 'Split' : t.category_name || 'Uncategorized'))),
    amountEl(t.amount)));
  half.categories = h('div', { class: 'card' }, h('h2', {}, `Spending by category · ${monthLabel(m)}`),
      d.by_category.length ? d.by_category.slice(0, 12).map((c) => h('a', { class: 'catline', href: `#/transactions?month=${m}&category_id=${c.category_id}` },
        h('span', { class: 'ellipsis' }, c.name),
        h('div', { class: 'bar' }, h('i', { style: `width:${(c.amount / maxCat) * 100}%` })),
        h('span', { class: 'num' }, money(c.amount, true))))
        : h('p', { class: 'muted' }, 'No categorized spending this month yet.'));
  half.recent = h('div', { class: 'card' }, h('h2', {}, 'Recent transactions'),
      recent.length ? recent : h('p', { class: 'muted' }, 'Nothing yet — import a file to get started.'),
      h('div', { style: 'margin-top:8px' }, h('a', { href: '#/transactions' }, 'All transactions →')));

  // In the chosen order, with half-width parts that follow each other side by side.
  const charts = [];
  let row = null;
  for (const p of shown.parts.filter((x) => x.on)) {
    const c = shown.cards[p.id];
    const node = half[p.id] || (c && addonCard(c, charts));
    if (part[p.id]) { kids.push(part[p.id]); row = null; }
    else if (node && c && c.size === 'full') { kids.push(h('div', { style: 'margin-bottom:14px' }, node)); row = null; }
    else if (node) { if (!row) { row = h('div', { class: 'grid two' }); kids.push(row); } row.append(node); }
  }
  setView(...kids);
  drawDashboardCharts(d, nwCanvas, cfCanvas);
  charts.forEach((draw) => draw());
}

function drawDashboardCharts(d, nwCanvas, cfCanvas) {
  if (!window.Chart) return;
  const c1 = cssVar('--chart-1'), c2 = cssVar('--chart-2'), grid = cssVar('--line'), muted = cssVar('--muted');
  Chart.defaults.color = muted;
  Chart.defaults.font.family = getComputedStyle(document.body).fontFamily;
  const money0 = (ctx) => `${ctx.dataset.label ? ctx.dataset.label + ': ' : ''}${USD0.format(ctx.parsed.y)}`;
  const yAxis = { ticks: { callback: (v) => COMPACT.format(v) }, grid: { color: grid }, border: { display: false } };
  if (d.nw_series.length > 1 && nwCanvas.isConnected) {
    state.charts.push(new Chart(nwCanvas, {
      type: 'line',
      data: {
        labels: d.nw_series.map((p) => monthLabel(p.date.slice(0, 7))),
        datasets: [{ data: d.nw_series.map((p) => p.value / 100), borderColor: c1, backgroundColor: alpha(c1, 0.12),
          fill: true, tension: 0.25, pointRadius: 2, borderWidth: 2 }],
      },
      options: { maintainAspectRatio: false, plugins: { legend: { display: false }, tooltip: { callbacks: { label: money0 } } },
        scales: { y: yAxis, x: { grid: { display: false } } } },
    }));
  }
  if (cfCanvas.isConnected) state.charts.push(new Chart(cfCanvas, {
    type: 'bar',
    data: {
      labels: d.cashflow.map((r) => MONTHS[Number(r.month.slice(5)) - 1]),
      datasets: [
        { label: 'Income', data: d.cashflow.map((r) => r.income / 100), backgroundColor: c1, borderRadius: 3 },
        { label: 'Spending', data: d.cashflow.map((r) => r.spending / 100), backgroundColor: c2, borderRadius: 3 },
      ],
    },
    options: { maintainAspectRatio: false, plugins: { legend: { position: 'bottom', labels: { boxWidth: 10 } }, tooltip: { callbacks: { label: money0 } } },
      scales: { y: yAxis, x: { grid: { display: false } } } },
  }));
}

/* ================================================================ transactions */

async function renderTransactions(params) {
  const tx = state.tx;
  if (tx.month === null) tx.month = thisMonth();
  if ([...params.keys()].length) {
    tx.month = params.get('month') || thisMonth();
    tx.start = params.get('start') || '';
    tx.end = params.get('end') || '';
    tx.period = params.get('month') ? 'month' : (tx.start || tx.end) ? 'custom' : 'all';
    tx.category_id = params.get('category_id') ?? '';
    tx.account_id = params.get('account_id') ?? '';
    tx.category_not = params.get('category_not') ?? '';
    tx.account_not = params.get('account_not') ?? '';
    tx.q = params.get('q') ?? '';
    tx.tag = params.get('tag') ?? '';
    tx.import_id = params.get('import_id') ?? '';
    tx.import_label = params.get('import_label') ?? '';
    history.replaceState(null, '', '#/transactions');
  }

  const monthLbl = h('span');
  const prev = h('button', { 'aria-label': 'Previous month', onclick: () => { tx.month = monthAdd(tx.month, -1); sync(); } }, '‹');
  const next = h('button', { 'aria-label': 'Next month', onclick: () => { tx.month = monthAdd(tx.month, 1); sync(); } }, '›');
  const monthNav = h('div', { class: 'monthnav' }, prev, monthLbl, next);
  const year = Number(state.today.slice(0, 4));
  const periodSel = h('select', { 'aria-label': 'Dates' },
    h('option', { value: 'thismonth' }, 'This month'), h('option', { value: 'lastmonth' }, 'Last month'),
    h('option', { value: 'month' }, 'Pick a month'), h('option', { value: 'last30' }, 'Last 30 days'),
    h('option', { value: 'last90' }, 'Last 90 days'), h('option', { value: 'ytd' }, 'Year to date'),
    h('option', { value: 'lastyear' }, `Last year (${year - 1})`), h('option', { value: 'all' }, 'All dates'),
    h('option', { value: 'custom' }, 'Custom dates'));
  periodSel.addEventListener('change', () => {
    const v = periodSel.value;
    if (v === 'thismonth' || v === 'lastmonth') { tx.period = 'month'; tx.month = v === 'thismonth' ? thisMonth() : monthAdd(thisMonth(), -1); }
    else if (v === 'custom') {
      // Start the custom range from whatever dates were showing.
      const r = periodRange(tx.period === 'all' ? 'last30' : tx.period);
      tx.start = r.start; tx.end = r.end; tx.period = 'custom';
    } else tx.period = v;
    sync();
  });
  const startIn = h('input', { type: 'date', 'aria-label': 'From', onchange: () => { tx.start = startIn.value; sync(); } });
  const endIn = h('input', { type: 'date', 'aria-label': 'To', onchange: () => { tx.end = endIn.value; sync(); } });
  const custom = h('div', { class: 'toolbar', style: 'margin:0; gap:6px' }, startIn, h('span', { class: 'muted' }, 'to'), endIn);

  /** Start and end dates for a canned period (inclusive), relative to today. */
  function periodRange(p) {
    const t = state.today;
    const back = (n) => {
      const d = new Date(t + 'T00:00:00'); d.setDate(d.getDate() - n);
      return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`;
    };
    switch (p) {
      case 'month': return { start: tx.month + '-01', end: monthEnd(tx.month) };
      case 'last30': return { start: back(29), end: t };
      case 'last90': return { start: back(89), end: t };
      case 'ytd': return { start: `${year}-01-01`, end: t };
      case 'lastyear': return { start: `${year - 1}-01-01`, end: `${year - 1}-12-31` };
      case 'custom': return { start: tx.start, end: tx.end };
      default: return { start: '', end: '' };
    }
  }
  // Several accounts or categories at once, or all but some: tx.account_id / account_not hold comma-separated ids.
  const list = (s) => (s ? String(s).split(',') : []);
  const acctSel = multiPicker({ noun: 'accounts',
    items: state.accounts.map((a) => ({ value: a.id, label: a.name + (a.closed ? ' (closed)' : '') })),
    values: list(tx.account_not || tx.account_id), exclude: !!tx.account_not,
    onchange: (vals, ex) => { tx.account_id = ex ? '' : vals.join(','); tx.account_not = ex ? vals.join(',') : ''; load(); } });
  const catItems = [{ value: 'none', label: 'Uncategorized' }];
  for (const t of catTree()) {
    catItems.push({ value: t.id, label: t.name, top: t.kids.length > 0 });
    for (const k of t.kids) catItems.push({ value: k.id, label: k.name, parent: t.id, parentLabel: t.name });
  }
  const catSel = multiPicker({ noun: 'categories', items: catItems,
    values: list(tx.category_not || tx.category_id), exclude: !!tx.category_not,
    onchange: (vals, ex) => { tx.category_id = ex ? '' : vals.join(','); tx.category_not = ex ? vals.join(',') : ''; load(); } });
  const hidSel = h('select', { 'aria-label': 'Hidden transactions', onchange: () => { tx.hidden = hidSel.value; load(); } },
    h('option', { value: '' }, 'Show hidden'), h('option', { value: '0' }, 'Don’t show hidden'), h('option', { value: '1' }, 'Only hidden'));
  hidSel.value = tx.hidden;
  const search = h('input', { type: 'search', placeholder: 'Search payee, notes or amount', value: tx.q, style: 'flex:1; min-width:180px',
    oninput: debounce(() => { tx.q = search.value; load(); }, 250) });
  const summary = h('div', { class: 'muted small', style: 'margin-bottom:8px' });
  // Back to this month, every account and category, no search: shown only when something's filtered.
  const FILTERS = ['account_id', 'account_not', 'category_id', 'category_not', 'q', 'hidden', 'tag', 'import_id', 'import_label', 'start', 'end'];
  const resetBtn = btn('Reset filters', () => {
    for (const k of FILTERS) tx[k] = '';
    Object.assign(tx, { period: 'month', month: thisMonth() });
    render();
  });
  const filtered = () => tx.period !== 'month' || tx.month !== thisMonth() || FILTERS.some((k) => tx[k]);
  // Showing what one import added (from Import → Recent imports): say so, with a way out.
  const importChip = h('div', { class: 'alert' + (tx.import_id ? '' : ' hidden'), style: 'margin-bottom:8px' },
    h('span', {}, `Only transactions added by importing ${tx.import_label || 'one file'}.`),
    h('button', { class: 'link', onclick: () => { tx.import_id = ''; tx.import_label = ''; importChip.classList.add('hidden'); load(); } }, 'Show all'));
  const tagRow = tagFilterRow(tx.tag, (name) => { tx.tag = name; render(); });
  const csvLink = h('a', { class: 'btn', download: '', title: 'Every transaction the filters show, with tags and notes' }, 'Save as CSV');
  const tableBox = h('div');
  const moreBox = h('div', { style: 'margin-top:10px; text-align:center' });
  const bulkCount = h('span');
  const bulkTag = h('input', { placeholder: 'Tag', 'aria-label': 'Tag', style: 'width:120px', list: 'tag-names' });
  const tagNames = h('datalist', { id: 'tag-names' });
  loadTags().then((list) => tagNames.replaceChildren(...list.map((t) => h('option', { value: t.name }))));
  async function bulkTagged(remove) {
    const name = bulkTag.value.trim();
    if (!name) return toast('Type a tag first.');
    try {
      const r = await api('POST', '/api/transactions/bulk', { ids: [...tx.selected], [remove ? 'remove_tag' : 'add_tag']: name });
      toast(`${remove ? 'Took' : 'Tagged'} ${r.updated} transaction${r.updated === 1 ? '' : 's'} ${remove ? 'out of' : 'as'} “${name}”.`);
      bulkTag.value = '';
      await loadTags(true);
      render();
    } catch (e) { fail(e); }
  }
  const bulkCat = categorySelect('', null, { blank: 'Choose category…' });
  const bulk = h('div', { class: 'bulkbar hidden' }, bulkCount, bulkCat,
    btn('Apply', async () => {
      if (!bulkCat.value) return toast('Choose a category first.');
      try {
        const r = await api('POST', '/api/transactions/bulk', { ids: [...tx.selected], category_id: Number(bulkCat.value) });
        toast(`Categorized ${r.updated} transaction${r.updated === 1 ? '' : 's'}.` + (r.updated < tx.selected.size ? ' Split ones were skipped.' : ''));
        load();
      } catch (e) { fail(e); }
    }, 'primary'),
    btn('Hide', () => bulkHidden(true)), btn('Unhide', () => bulkHidden(false)),
    h('span', { class: 'bulk-tags' }, bulkTag, tagNames, btn('Add tag', () => bulkTagged(false)), btn('Remove tag', () => bulkTagged(true))),
    btn('Clear', () => { tx.selected.clear(); tableBox.querySelectorAll('tbody input[type=checkbox]').forEach((c) => { c.checked = false; }); onSelect(); }));

  async function bulkHidden(hidden) {
    try {
      const r = await api('POST', '/api/transactions/bulk', { ids: [...tx.selected], hidden });
      toast(`${hidden ? 'Hid' : 'Unhid'} ${r.updated} transaction${r.updated === 1 ? '' : 's'}.`);
      load();
    } catch (e) { fail(e); }
  }
  function onSelect() {
    bulk.classList.toggle('hidden', tx.selected.size === 0);
    bulkCount.textContent = `${tx.selected.size} selected`;
  }
  // reload(id): refresh the list but keep your place: back to that transaction, or the next one if it's no longer listed.
  const ctx = { get month() { return tx.period === 'month' ? tx.month : ''; }, selected: tx.selected, onSelect, reload: (id) => load(false, id) };
  state.txReload = (id) => load(false, id);

  function sync() {
    const isMonth = tx.period === 'month';
    periodSel.value = !isMonth ? tx.period : tx.month === thisMonth() ? 'thismonth' : tx.month === monthAdd(thisMonth(), -1) ? 'lastmonth' : 'month';
    monthLbl.textContent = monthLabel(tx.month);
    monthNav.classList.toggle('hidden', !isMonth);
    custom.classList.toggle('hidden', tx.period !== 'custom');
    startIn.value = tx.start; endIn.value = tx.end;
    load();
  }

  let seq = 0;
  async function load(append = false, keepId = null) {
    const mine = ++seq;
    resetBtn.classList.toggle('hidden', !filtered());
    // Where you were: the transaction you changed, the ones after it, and where it sat on the screen.
    let anchor = null;
    if (keepId != null) {
      const rows = [...tableBox.querySelectorAll('tbody tr')];
      const i = rows.findIndex((r) => r._id === keepId);
      anchor = { y: window.scrollY, ids: i < 0 ? [] : rows.slice(i, i + 25).map((r) => r._id),
        top: i < 0 ? 0 : rows[i].getBoundingClientRect().top };
    }
    const pages = keepId != null ? tx.offset + 300 : 300;  // keep everything already loaded with "Load more"
    if (!append) { if (keepId == null) tx.offset = 0; tx.selected.clear(); onSelect(); }
    const p = new URLSearchParams({ limit: String(append ? 300 : pages), offset: String(append ? tx.offset : 0) });
    for (const k of ['account_id', 'account_not', 'category_id', 'category_not', 'q', 'hidden', 'tag', 'import_id']) if (tx[k]) p.set(k, tx[k]);
    const range = periodRange(tx.period);
    if (range.start) p.set('start', range.start);
    if (range.end) p.set('end', range.end);
    const csv = new URLSearchParams(p);
    csv.delete('limit'); csv.delete('offset');
    csvLink.href = '/api/export/transactions.csv?' + csv;
    let r;
    try { r = await api('GET', '/api/transactions?' + p); } catch (e) { return fail(e); }
    if (mine !== seq) return;
    const t = r.totals;
    summary.textContent = (tx.tag ? `Tagged “${tx.tag}”: ` : '') + `${t.count} transaction${t.count === 1 ? '' : 's'} · In ${money(t.inflow)} · Out ${money(-t.outflow || 0)} · Net ${money(t.inflow + t.outflow)}`
      + (t.hidden ? ` · ${t.hidden} hidden, not counted` : '');
    if (tx.tag) summary.append(' · ', h('a', { href: '#/reports?' + new URLSearchParams(range.start ? { start: range.start, end: range.end || state.today } : {}) }, 'See it in Reports'));
    if (!append) {
      if (!r.transactions.length) {
        tableBox.replaceChildren(h('div', { class: 'card empty' }, state.accounts.length
          ? [h('h2', {}, 'No transactions here'), h('p', {}, 'Try another month or clear the filters, or import a file.')]
          : [h('h2', {}, 'No accounts yet'), h('p', {}, 'Add an account first, then import its transactions.')],
        filtered() ? btn('Reset filters', () => resetBtn.click(), 'primary') : h('a', { class: 'btn', href: '#/import' }, 'Import files')));
      } else {
        const all = h('input', { type: 'checkbox', 'aria-label': 'Select all', onchange: () => {
          tableBox.querySelectorAll('tbody tr').forEach((row) => {
            row._cb.checked = all.checked;
            all.checked ? tx.selected.add(row._id) : tx.selected.delete(row._id);
          });
          onSelect();
        } });
        tableBox.replaceChildren(h('div', { class: 'table-wrap' }, h('table', {},
          h('thead', {}, h('tr', {}, h('th', { style: 'width:28px' }, all), h('th', {}, 'Date'), h('th', {}, 'Payee'),
            h('th', {}, 'Category'), h('th', {}, 'Account'), h('th', { class: 'num' }, 'Amount'), h('th', { style: 'width:70px' }))),
          h('tbody'))));
      }
    }
    const tbody = tableBox.querySelector('tbody');
    if (tbody) for (const row of r.transactions) tbody.append(txRow(row, ctx));
    moreBox.replaceChildren(r.has_more ? btn('Load more', () => { tx.offset += 300; load(true); }) : '');
    if (anchor) {
      const rows = tbody ? [...tbody.children] : [];
      const target = anchor.ids.map((id) => rows.find((r) => r._id === id)).find(Boolean);
      if (target) {
        window.scrollBy({ top: target.getBoundingClientRect().top - anchor.top, behavior: 'instant' });
        if (target._id === keepId) { target.classList.add('flash'); setTimeout(() => target.classList.remove('flash'), 1600); }
      } else window.scrollTo({ top: anchor.y, behavior: 'instant' });
    }
  }

  setView(
    h('div', { class: 'head' }, h('h1', {}, 'Transactions'), h('span', { class: 'spacer' }),
      h('a', { class: 'btn', href: '#/review' }, 'Review', h('span', { class: 'nav-badge review-n' + (state.reviewPending ? '' : ' hidden') }, String(state.reviewPending || 0))),
      h('a', { class: 'btn', href: '#/returns' }, 'Returns', state.returnsPending ? h('span', { class: 'nav-badge' }, String(state.returnsPending)) : null),
      csvLink, btn('+ Add transaction', () => txModal(null, () => load()))),
    h('div', { class: 'toolbar' }, periodSel, monthNav, custom, acctSel, catSel, hidSel, search, resetBtn),
    tagRow, importChip, summary, tableBox, moreBox, bulk);
  sync();
}

/* ================================================================ returns */

const RETURN_TABS = [
  ['likely', 'Likely', 'Same amount and the same merchant, in the same account. Each one counts as spending until you decide.'],
  ['possible', 'Possible', 'Same amount, but the names barely match or don’t. Check these closely.'],
  ['returns', 'Recorded returns', 'Pairs you marked as a return: both are hidden, so neither counts. Undo unhides both and puts the pair back to review.'],
  ['not', 'Not returns', 'Pairs you marked “not a return”. Undo puts the pair back to review.'],
];

/* The count of returns still to review, as a badge on Transactions in the sidebar. */
function navBadge(route, n, title) {
  const a = document.querySelector(`.side a[data-route="${route}"]`);
  if (!a) return;
  let b = a.querySelector('.nav-badge');
  if (!n) { if (b) b.remove(); return; }
  if (!b) { b = h('span', { class: 'nav-badge' }); a.append(b); }
  b.textContent = String(n);
  b.title = title;
}
function paintReturnsBadge() {
  // Transactions' badge counts both things waiting on it: returns, and charges on Review.
  const r = state.returnsPending || 0, v = state.reviewPending || 0;
  navBadge('transactions', r + v, [r && `${r} return${r === 1 ? '' : 's'} to review`, v && `${v} charge${v === 1 ? '' : 's'} to look at`].filter(Boolean).join(', '));
}

async function renderReturns() {
  setView(h('div', { class: 'head' }, h('h1', {}, 'Returns')), h('p', { class: 'muted' }, 'Looking for returns…'));
  let pairs, reviewed;
  const tabs = h('div', { class: 'seg', role: 'tablist' });
  const banner = h('div');
  const note = h('p', { class: 'muted', style: 'margin:10px 0' });
  const box = h('div');
  const shown = h('div', { class: 'muted small', style: 'margin-bottom:8px' });

  // Filters and sort, kept while you move between tabs. sort.key null: Wealthwright's own order (best matches first).
  const view = state.returnsView = state.returnsView || { q: '', account: '', when: '', sort: { key: null, dir: 'desc' } };
  const search = h('input', { type: 'search', placeholder: 'Search payee or amount', value: view.q, style: 'flex:1; min-width:180px',
    oninput: debounce(() => { view.q = search.value; paint(); }, 200) });
  const acctSel = h('select', { 'aria-label': 'Account', onchange: () => { view.account = acctSel.value; paint(); } });
  const whenSel = h('select', { 'aria-label': 'Reviewed', onchange: () => { view.when = whenSel.value; paint(); } },
    [['', 'Reviewed any time'], ['today', 'Reviewed today'], ['7', 'Reviewed in the last 7 days'], ['30', 'Reviewed in the last 30 days'],
      ['year', 'Reviewed this year'], ['earlier', 'Earlier (before Wealthwright kept times)']].map(([v, l]) => h('option', { value: v }, l)));
  whenSel.value = view.when;
  const clearBtn = btn('Reset filters', () => {
    Object.assign(view, { q: '', account: '', when: '', sort: { key: null, dir: 'desc' } });
    search.value = ''; acctSel.value = ''; whenSel.value = '';
    paint();
  });
  const toolbar = h('div', { class: 'toolbar' }, search, acctSel, whenSel, clearBtn);

  const daysAgo = (n) => {
    const d = new Date(state.today + 'T00:00'); d.setDate(d.getDate() - n);
    return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`;
  };
  function keep(p) {
    const b = p.purchase, c = p.credit;
    if (view.account && String(b.account_id) !== view.account) return false;
    if (view.q) {
      const q = view.q.trim().toLowerCase();
      const cents = toCents(q);
      const text = `${b.payee} ${c.payee}`.toLowerCase();
      if (!text.includes(q) && !(cents != null && /^[$\d.,\s]+$/.test(q) && Math.abs(b.amount) === Math.abs(cents))) return false;
    }
    if (view.when && 'reviewed_at' in p) {
      const r = p.reviewed_at;
      if (view.when === 'earlier') return !r;
      if (!r) return false;
      const day = r.slice(0, 10);
      if (view.when === 'today') return day === state.today;
      if (view.when === 'year') return day.slice(0, 4) === state.today.slice(0, 4);
      return day >= daysAgo(Number(view.when) - 1);
    }
    return true;
  }
  const SORTS = { reviewed: (p) => p.reviewed_at || '', account: (p) => p.purchase.account.toLowerCase(),
    bought: (p) => p.purchase.date, credited: (p) => p.credit.date, amount: (p) => Math.abs(p.purchase.amount),
    payee: (p) => p.purchase.payee.toLowerCase() };
  function sorted(rows, history) {
    const key = view.sort.key || (history ? 'reviewed' : null);
    if (!key || (!history && key === 'reviewed')) return rows;
    const f = SORTS[key], dir = view.sort.key ? (view.sort.dir === 'asc' ? 1 : -1) : -1;
    return [...rows].sort((x, y) => { const a = f(x), b = f(y); return (a < b ? -1 : a > b ? 1 : 0) * dir; });
  }
  function sortTh(label, key, history, cls = '') {
    const active = (view.sort.key || (history ? 'reviewed' : null)) === key;
    const dir = active ? (view.sort.key ? view.sort.dir : 'desc') : null;
    return h('th', { class: cls, 'aria-sort': dir ? (dir === 'asc' ? 'ascending' : 'descending') : 'none' },
      h('button', { class: 'sort' + (active ? ' on' : ''), title: `Sort by ${label.toLowerCase()}`, onclick: () => {
        view.sort = { key, dir: active && dir === 'desc' ? 'asc' : 'desc' };
        paint();
      } }, label, h('span', { 'aria-hidden': 'true' }, dir === 'asc' ? ' ▲' : dir === 'desc' ? ' ▼' : '')));
  }

  async function load() {
    [{ pairs }, reviewed] = await Promise.all([api('GET', '/api/returns'), api('GET', '/api/returns/reviewed')]);
    state.returnsPending = pairs.length;
    paintReturnsBadge();
    paint();
  }

  function paint() {
    const lists = { likely: pairs.filter((p) => p.tier === 'likely'), possible: pairs.filter((p) => p.tier === 'possible'),
      returns: reviewed.returns, not: reviewed.not_returns };
    const tab = state.returnsTab || (pairs.length ? (lists.likely.length ? 'likely' : 'possible') : 'returns');
    tabs.replaceChildren(...RETURN_TABS.map(([t, label]) => h('button', { class: tab === t ? 'on' : '', role: 'tab',
      'aria-selected': String(tab === t), onclick: () => { state.returnsTab = t; paint(); } }, `${label} (${lists[t].length})`)));
    banner.replaceChildren(pairs.length
      ? h('div', { class: 'alert' }, h('b', {}, `${pairs.length} to review`),
        h('span', {}, 'Mark each one as a return (hides both, so neither counts) or not a return. The count shows on Transactions in the sidebar until you’re through.'))
      : h('div', { class: 'alert ok' }, h('b', {}, 'All caught up'), h('span', {}, 'No purchases with a matching return left to review.')));
    note.textContent = RETURN_TABS.find(([t]) => t === tab)[2];
    const history = tab === 'returns' || tab === 'not';
    // Accounts that appear anywhere on the page.
    const accts = new Map([...pairs, ...reviewed.returns, ...reviewed.not_returns].map((p) => [String(p.purchase.account_id), p.purchase.account]));
    acctSel.replaceChildren(h('option', { value: '' }, 'All accounts'),
      ...[...accts].sort((a, b) => a[1].localeCompare(b[1])).map(([id, name]) => h('option', { value: id }, name)));
    acctSel.value = accts.has(view.account) ? view.account : '';
    whenSel.classList.toggle('hidden', !history);
    const isFiltered = view.q || view.account || (history && view.when);
    clearBtn.classList.toggle('hidden', !isFiltered && !view.sort.key);
    const all = lists[tab];
    const rows = sorted(all.filter(keep), history);
    shown.textContent = isFiltered ? `Showing ${rows.length} of ${all.length}` : '';
    if (!rows.length) {
      box.replaceChildren(h('div', { class: 'card empty' }, h('p', {}, isFiltered && all.length ? 'Nothing matches these filters.'
        : tab === 'returns' ? 'No recorded returns yet.' : tab === 'not' ? 'Nothing marked “not a return”.' : 'Nothing left in this group.')));
      return;
    }
    box.replaceChildren(h('div', { class: 'table-wrap' }, h('table', {},
      h('thead', {}, h('tr', {}, history ? sortTh('Reviewed', 'reviewed', history) : sortTh('Account', 'account', history),
        sortTh('Bought', 'bought', history), sortTh('Amount', 'amount', history, 'num'),
        sortTh('Credited', 'credited', history), h('th', { class: 'num' }, 'Amount'),
        history ? sortTh('Account', 'account', history) : h('th', {}, 'Why'), h('th', {}))),
      h('tbody', {}, rows.map((p) => (history ? historyRow(p, tab) : reviewRow(p)))))));
  }

  const side = (t) => [
    h('td', {}, h('div', {}, t.payee), h('div', { class: 'muted small' }, shortDate(t.date) + ' · ' + (t.category || 'Uncategorized'))),
    h('td', { class: 'num' }, amountEl(t.amount))];
  const showLink = (b, c) => h('a', { title: 'See both in Transactions', href: '#/transactions?' + new URLSearchParams({
    account_id: String(b.account_id), start: b.date, end: c.date, q: (c.amount / 100).toFixed(2) }) }, 'Show');
  const ids = (p) => ({ purchase_id: p.purchase.id, credit_id: p.credit.id });

  async function act(path, body, msg, undoBody) {
    try {
      await api('POST', path, body);
      await load();
      toast(msg, undoBody ? { action: { label: 'Undo', fn: async () => {
        try { await api('POST', path, undoBody); await load(); } catch (e) { fail(e); }
      } } } : {});
    } catch (e) { fail(e); }
  }

  function reviewRow(p) {
    const b = p.purchase, c = p.credit;
    return h('tr', {}, h('td', {}, b.account), ...side(b), ...side(c), h('td', { class: 'muted small', style: 'min-width:150px' }, p.why),
      h('td', { style: 'white-space:nowrap' },
        btn('Hide both', () => act('/api/returns/net-out', ids(p), 'Recorded as a return: both hidden.', { ...ids(p), undo: true }), 'primary'), ' ',
        btn('Not a return', () => act('/api/returns/dismiss', ids(p), 'Marked not a return.', { ...ids(p), undo: true })), ' ',
        showLink(b, c)));
  }

  function historyRow(p, tab) {
    const b = p.purchase, c = p.credit;
    const when = p.reviewed_at ? reviewStamp(p.reviewed_at) : 'Earlier';
    const unhidden = tab === 'returns' && (!b.hidden || !c.hidden);
    return h('tr', {},
      h('td', { style: 'white-space:nowrap', title: p.reviewed_at ? '' : 'Hidden before Wealthwright kept a history of returns, so there’s no time' },
        when, unhidden ? h('div', { class: 'small neg' }, 'Unhidden since') : null),
      ...side(b), ...side(c), h('td', {}, b.account),
      h('td', { style: 'white-space:nowrap' },
        btn('Undo', () => (tab === 'returns'
          ? act('/api/returns/net-out', { ...ids(p), undo: true }, 'Unhid both. The pair is back to review.')
          : act('/api/returns/dismiss', { ...ids(p), undo: true }, 'The pair is back to review.'))), ' ',
        showLink(b, c)));
  }

  setView(
    h('div', { class: 'head' }, h('h1', {}, 'Returns'), h('span', { class: 'spacer' }), h('a', { href: '#/transactions' }, '← Transactions')),
    h('p', { class: 'muted', style: 'margin-top:-8px' }, 'Purchases paired with a later credit of the same amount in the same account, within 120 days. ' +
      'Hidden transactions, transfers and Venmo aren’t included.'),
    banner, tabs, note, toolbar, shown, box);
  await load();
}

/* '2026-12-03 14:05:22' -> '12/3/26 2:05 PM' */
function reviewStamp(s) {
  const t = new Date(s.replace(' ', 'T'));
  return `${shortDate(s.slice(0, 10))} ${t.toLocaleTimeString('en-US', { hour: 'numeric', minute: '2-digit' })}`;
}

function ruleKey(s) {
  // Drop store numbers and what follows, and a trailing location like ", OH, US" (a comma would split the rule).
  return (s || '').replace(/[#*]?\s*\d{3,}.*$/, '').replace(/(\s*,\s*[A-Za-z]{2,3})+\s*$/, '')
    .replace(/,/g, ' ').replace(/\s+/g, ' ').trim() || s;
}

function suggestRule(t) {
  const cat = catById(t.category_id);
  if (!cat) return;
  toast(`Categorized as ${cat.name}.`, {
    action: { label: 'Always do this', fn: () => ruleModal({ match_text: ruleKey(t.original_description || t.payee), category_id: t.category_id, example_amount: t.amount, example_id: t.id }) },
  });
}

/** After something is marked as a transfer, offer to mark the other side (the card payment seen from the bank, say). */
async function offerTransferPair(t, onDone) {
  let m;
  try { ({ match: m } = await api('GET', `/api/transactions/${t.id}/transfer-match`)); } catch { return suggestRule(t); }
  if (!m) return suggestRule(t);
  toast(`Mark the matching ${m.amount > 0 ? '+' : ''}${money(m.amount)} in ${m.account_name} (${shortDate(m.date)}) as a transfer too?`, {
    action: { label: 'Yes', fn: async () => {
      try {
        await api('PUT', `/api/transactions/${m.id}`, { category_id: t.category_id });
        toast('Both sides are now a transfer, so neither counts as spending.');
        onDone && onDone();
      } catch (e) { fail(e); }
    } },
  });
}

const onlyTag = (name) => { location.hash = '#/transactions?' + new URLSearchParams({ tag: name }); };

function txRow(t, ctx) {
  const tr = h('tr');
  tr._id = t.id;
  async function save(fields) {
    try {
      const u = await api('PUT', `/api/transactions/${t.id}`, fields);
      Object.assign(t, u);
      return u;
    } catch (e) { fail(e); return null; }
  }
  const cb = h('input', { type: 'checkbox', 'aria-label': 'Select', checked: ctx.selected.has(t.id),
    onchange: () => { cb.checked ? ctx.selected.add(t.id) : ctx.selected.delete(t.id); ctx.onSelect(); } });
  tr._cb = cb;

  const moved = h('div', { class: 'txn-sub', title: 'The date the bank reported. Your date is used for budgets and reports.' });
  const showMoved = () => {
    moved.textContent = `bank date ${shortDate(t.original_date)}`;
    moved.classList.toggle('hidden', t.date === t.original_date);
  };
  showMoved();
  const date = h('input', { type: 'date', class: 'cell', value: t.date, 'aria-label': 'Date', onchange: async () => {
    if (!date.value) { date.value = t.date; return; }
    const u = await save({ date: date.value });
    if (!u) { date.value = t.date; return; }
    showMoved();
    if (ctx.month && u.date.slice(0, 7) !== ctx.month) toast(`Moved to ${monthLabel(u.date.slice(0, 7))} — it now counts in that month.`);
  } });

  const payee = h('input', { class: 'cell', value: t.payee, 'aria-label': 'Payee', title: t.original_description || '', onchange: async () => {
    if (!payee.value.trim()) { payee.value = t.payee; return; }
    if (!(await save({ payee: payee.value }))) payee.value = t.payee;
  } });
  const orig = t.original_description || '';
  const subText = orig && !orig.toLowerCase().startsWith(t.payee.toLowerCase()) ? orig : '';
  const noteLine = t.notes ? h('div', { class: 'txn-note', title: t.notes, onclick: () => noteModal(t, save, (u) => tr.replaceWith(txRow(u, ctx))) }, t.notes) : null;

  const catCell = t.splits.length
    ? h('button', { class: 'link', onclick: () => splitModal(t, () => ctx.reload(t.id)) },
      `Split · ${t.splits.length} categories` + (t.splits.some((x) => x.hidden) ? ` (${t.splits.filter((x) => x.hidden).length} hidden)` : ''))
    : categorySelect(t.category_id, async (v) => {
      const u = await save({ category_id: v ? Number(v) : null });
      if (!u || !v) return;
      if ((catById(v) || {}).kind === 'transfer') offerTransferPair(u, () => ctx.reload(t.id));
      else suggestRule(u);
    }, { cls: 'cell' });
  if (t.hidden) tr.classList.add('dim');
  const hideBtn = h('button', { class: 'icon', title: t.hidden ? 'Hidden from spending and reports. Click to count it again.' : 'Hide from spending and reports',
    'aria-label': t.hidden ? 'Unhide' : 'Hide', 'aria-pressed': t.hidden ? 'true' : 'false', onclick: async () => {
      const u = await save({ hidden: !t.hidden });
      if (u) { ctx.reload(t.id); toast(u.hidden ? 'Hidden. It no longer counts toward spending, budgets or reports.' : 'Counting it again.'); }
    } }, eyeIcon(!!t.hidden));

  tr.append(
    h('td', {}, cb),
    h('td', {}, date, moved),
    h('td', { class: 'txn-payee' }, payee, t.hidden ? h('span', { class: 'badge', style: 'margin-left:6px' }, 'hidden') : null,
      noteLine, subText ? h('div', { class: 'txn-sub', title: subText }, subText) : null,
      t.recurring || (t.tags || []).length || partTags(t).length ? h('div', { class: 'txn-tags' }, t.recurring ? recurringChip(t, () => ctx.reload(t.id)) : null,
        (t.tags || []).map((g) => tagChip(g, null, () => onlyTag(g))),
        partTags(t).map(([g, cents]) => h('span', { class: 'tag click', title: `Only ${money(Math.abs(cents))} of this is tagged ${g}. Click to see only ${g}`, onclick: () => onlyTag(g) },
          `${g} · ${money(Math.abs(cents))}`))) : null),
    h('td', { class: 'txn-cat' }, catCell),
    h('td', { class: 'muted small' }, t.account_name),
    h('td', { class: 'num' }, amountEl(t.amount)),
    h('td', { class: 'num' }, h('div', { class: 'row-icons' },
      h('button', { class: 'icon' + (t.notes ? ' on' : ''), title: t.notes ? 'Edit note' : 'Add a note', 'aria-label': t.notes ? 'Edit note' : 'Add a note',
        onclick: () => noteModal(t, save, (u) => tr.replaceWith(txRow(u, ctx))) }, noteIcon()),
      hideBtn,
      h('button', { class: 'icon', title: 'Split across categories', 'aria-label': 'Split', onclick: () => splitModal(t, () => ctx.reload(t.id)) }, scissorsIcon()),
      h('button', { class: 'icon', title: 'Details', 'aria-label': 'Details', onclick: () => txModal(t, () => ctx.reload(t.id)) }, dotsIcon()))));
  return tr;
}

/** Add, change or remove a transaction's note. `save` is the row's saver; `onSaved` repaints the row. */
function noteModal(t, save, onSaved) {
  const text = h('textarea', { rows: 4, placeholder: 'Anything worth remembering: what it was for, who it was with, return by…', style: 'width:100%' });
  text.value = t.notes || '';
  const done = async (value) => {
    const u = await save({ notes: value });
    if (!u) return;
    close();
    onSaved(u);
  };
  const close = modal(t.notes ? 'Edit note' : 'Add a note', h('div', {},
    h('p', { style: 'margin-top:0' }, h('b', {}, t.payee), h('span', { class: 'muted' }, ` · ${shortDate(t.date)} · `), amountEl(t.amount)),
    text,
    h('p', { class: 'muted small', style: 'margin-bottom:0' }, 'Notes show under the payee, and the search box on Transactions finds them.')), [
    t.notes ? h('button', { class: 'danger left', onclick: () => done('') }, 'Remove note') : null,
    btn('Cancel', () => close()),
    btn('Save note', () => done(text.value), 'primary')]);
  text.addEventListener('keydown', (e) => { if (e.key === 'Enter' && (e.ctrlKey || e.metaKey)) done(text.value); });
  text.focus();
}

function txModal(t, onDone) {
  const isNew = !t;
  t = t || { account_id: /^\d+$/.test(state.tx.account_id) ? state.tx.account_id : '', date: state.today, payee: '', amount: 0, category_id: null, notes: '', splits: [] };
  const split = t.splits.length > 0;
  const acct = accountSelect(t.account_id, null, { blank: 'Choose account…' });
  acct.disabled = !isNew;
  const date = h('input', { type: 'date', value: t.date });
  const payee = h('input', { value: t.payee, placeholder: 'Who was it?' });
  const dir = h('select', {}, h('option', { value: '-1' }, 'Money out'), h('option', { value: '1' }, 'Money in'));
  dir.value = t.amount > 0 ? '1' : '-1';
  const amt = h('input', { inputmode: 'decimal', value: t.amount ? dollars(Math.abs(t.amount)) : '', placeholder: '0.00', disabled: split });
  dir.disabled = split;
  const cat = categorySelect(t.category_id, null);
  const notes = h('textarea', { rows: 2 });
  notes.value = t.notes || '';
  const tags = tagEditor(t.tags || []);
  const hidden = h('input', { type: 'checkbox', checked: !!t.hidden });

  const body = h('div', { class: 'form' },
    field('Account', acct), field('Date', date), field('Payee', payee, 'full'),
    field('Amount', amt), field('Direction', dir),
    split ? field('Category', h('span', { style: 'padding:6px 0' }, `Split across ${t.splits.length} categories`), 'full') : field('Category', cat, 'full'),
    field('Notes', notes, 'full'),
    h('div', { class: 'field full' }, h('span', { class: 'small muted' }, 'Tags'), tags.el,
      !isNew && h('span', { class: 'small muted' }, partTags(t).length ? `On part of it: ${partTags(t).map(([g, c]) => `${g} (${money(Math.abs(c))})`).join(', ')}. Change those in Split…`
        : 'These cover the whole transaction. To tag only part of it, use Split…')),
    h('label', { class: 'check full' }, hidden, 'Hide from spending, budgets and reports'),
    !isNew && h('p', { class: 'muted small full', style: 'margin:0' },
      `From the bank: “${t.original_description || t.payee}” on ${t.original_date}` + (t.account_name ? ` · ${t.account_name}` : '')),
    // Saving the rule may change this transaction, so what's in this window would be out of date.
    !isNew && rulesFor(t, () => { close(); onDone && onDone(); }));

  async function save() {
    const cents = toCents(amt.value);
    if (!split && (cents == null || cents === 0)) return toast('Enter an amount.');
    const fields = { date: date.value, payee: payee.value, notes: notes.value, hidden: hidden.checked, tags: tags.get() };
    if (!split) Object.assign(fields, { amount: Number(dir.value) * Math.abs(cents), category_id: cat.value ? Number(cat.value) : null });
    try {
      if (isNew) await api('POST', '/api/transactions', { ...fields, account_id: Number(acct.value) });
      else await api('PUT', `/api/transactions/${t.id}`, fields);
      close();
      toast(isNew ? 'Transaction added.' : 'Saved.');
      loadTags(true);
      onDone && onDone();
    } catch (e) { fail(e); }
  }
  const buttons = [
    !isNew && h('button', { class: 'danger left', onclick: async () => {
      if (!confirm(`Delete “${t.payee}” (${money(t.amount)})? This can’t be undone.`)) return;
      try { await api('DELETE', `/api/transactions/${t.id}`); close(); toast('Deleted.'); onDone && onDone(); } catch (e) { fail(e); }
    } }, trashIcon(), 'Delete'),
    !isNew && btn([ruleIcon(), 'Make a rule…'], () => ruleModal({ match_text: ruleKey(t.original_description || t.payee), category_id: t.category_id, example_amount: t.amount, example_id: t.id })),
    !isNew && btn([scissorsIcon(), 'Split…'], () => splitModal(t, () => onDone && onDone())),
    !isNew && h('button', { title: t.recurring ? `Already recurring: ${t.recurring.how}` : 'Say it’s recurring, and how often it comes',
      onclick: () => repeatsModal(t, onDone) }, repeatIcon(), t.recurring ? 'Recurring…' : 'Repeats…'),
    !isNew && state.categories.some((c) => c.fund) && btn([bucketIcon(), 'Put into a bucket…'], () => bucketExtraModal({
      amount: Math.abs(t.amount), date: t.date, note: t.payee, transaction_id: t.id, out: false,
      counted: (() => { const c = catById(t.category_id); return c && ['expense', 'income'].includes(c.kind) ? c.name : null; })() })),
    h('div', { class: 'foot-end' }, btn('Cancel', () => close()), btn(isNew ? 'Add' : 'Save', save, 'primary')),
  ];
  const close = modal(isNew ? 'Add transaction' : 'Transaction', body, buttons, { wide: !isNew });
}

function splitModal(t, onSaved) {
  const sign = t.amount < 0 ? -1 : 1;
  const total = Math.abs(t.amount);
  let autoFirst = !t.splits.length;
  const lines = t.splits.length
    ? t.splits.map((s) => ({ category_id: s.category_id, value: sign * s.amount, memo: s.memo || '', hidden: !!s.hidden, tags: s.tags || [] }))
    : [{ category_id: t.category_id, value: total, memo: '', hidden: false, tags: [] }, { category_id: null, value: null, memo: '', hidden: false, tags: [] }];
  let whole = [...(t.tags || [])];  // tags on the whole transaction, which cover every line
  const rowsBox = h('div');
  const wholeBox = h('div', { style: 'margin-top:6px' });
  const status = h('div', { class: 'small', style: 'margin-top:6px' });
  const saveBtn = btn('Save split', save, 'primary');

  function rebalance() {
    if (!autoFirst || lines.length < 2) return;
    const rest = lines.slice(1).reduce((s, l) => s + (l.value || 0), 0);
    lines[0].value = total - rest;
    const first = rowsBox.querySelector('input.money');
    if (first) first.value = dollars(lines[0].value);
  }
  function paintStatus() {
    const sum = lines.reduce((s, l) => s + (l.value || 0), 0);
    const left = total - sum;
    status.replaceChildren(`Transaction ${money(total)} · Lines ${money(sum)} · `,
      h('b', { class: left === 0 ? 'pos' : 'neg' }, left === 0 ? 'Balanced' : `${money(Math.abs(left))} ${left > 0 ? 'left to assign' : 'too much'}`));
    saveBtn.disabled = left !== 0 || lines.length < 2 || lines.some((l) => !l.value);
  }
  /** Keep what's in each line's tag box, a half-typed tag included, before it's redrawn or saved. */
  function keepTags() {
    for (const l of lines) if (l.editor) { l.tags = l.editor.get(); l.editor = null; }
  }
  function paintRows(focus = null) {
    keepTags();
    rowsBox.replaceChildren(...lines.map((l, i) => {
      const amt = h('input', { class: 'money', inputmode: 'decimal', value: l.value == null ? '' : dollars(l.value), placeholder: '0.00', 'aria-label': 'Amount',
        oninput: () => { l.value = toCents(amt.value); if (i === 0) autoFirst = false; else rebalance(); paintStatus(); } });
      const eye = h('button', { class: 'icon' + (l.hidden ? ' on' : ''), 'aria-pressed': String(l.hidden),
        title: l.hidden ? 'Hidden: this line doesn’t count in spending, budgets or reports. Click to count it again.' : 'Hide just this line from spending, budgets and reports',
        'aria-label': l.hidden ? 'Count this line again' : 'Hide this line', onclick: () => { l.hidden = !l.hidden; paintRows(); } }, eyeIcon(l.hidden));
      const tagBtn = h('button', { class: 'icon' + (l.tags.length ? ' on' : ''), title: 'Tag just this line', 'aria-label': 'Tag just this line', 'aria-expanded': String(!!l.tagging),
        onclick: () => { l.tagging = !l.tagging; paintRows(l.tagging ? l : null); } }, tagIcon());
      if (l.tagging) l.editor = tagEditor(l.tags);
      const row = h('div', { class: 'split-row' + (l.hidden ? ' dim' : '') },
        categorySelect(l.category_id, (v) => { l.category_id = v ? Number(v) : null; }, { blank: 'Uncategorized' }),
        amt,
        h('input', { class: 'memo', value: l.memo, placeholder: 'Memo (optional)', 'aria-label': 'Memo', oninput: (e) => { l.memo = e.target.value; } }),
        tagBtn, eye,
        h('button', { class: 'icon', 'aria-label': 'Remove line', disabled: lines.length <= 2, onclick: () => { lines.splice(i, 1); rebalance(); paintRows(); } }, '✕'));
      const under = l.editor ? l.editor.el : l.tags.length ? h('div', { class: 'txn-tags' }, l.tags.map((g) => tagChip(g, () => { l.tags = l.tags.filter((x) => x !== g); paintRows(); }))) : null;
      return h('div', {}, row, under && h('div', { class: 'split-tags' }, under));
    }));
    const box = focus && focus.editor && focus.editor.el.querySelector('input');
    if (box) box.focus();
    fill(wholeBox, whole.length ? [h('span', { class: 'small muted' }, 'On the whole transaction, so on every line: '),
      whole.map((g) => tagChip(g, () => { whole = whole.filter((x) => x !== g); paintRows(); }))] : null);
    paintStatus();
  }
  async function save() {
    keepTags();
    try {
      const u = await api('PUT', `/api/transactions/${t.id}/splits`, {
        splits: lines.map((l) => ({ category_id: l.category_id, amount: sign * (l.value || 0), memo: l.memo, hidden: l.hidden, tags: l.tags })), tags: whole,
      });
      close();
      toast('Split saved.');
      loadTags(true);
      onSaved && onSaved(u);
    } catch (e) { fail(e); }
  }
  paintRows();
  const body = h('div', {},
    h('p', { style: 'margin-top:0' }, h('b', {}, t.payee), h('span', { class: 'muted' }, ` · ${shortDate(t.date)} · ${t.amount < 0 ? 'money out' : 'money in'} `), h('b', {}, money(total))),
    rowsBox,
    h('button', { class: 'link', onclick: () => {
      const left = total - lines.reduce((s, l) => s + (l.value || 0), 0);
      lines.push({ category_id: null, value: left > 0 ? left : null, memo: '', hidden: false, tags: [] });
      paintRows();
    } }, '+ Add line'),
    status, wholeBox,
    h('p', { class: 'muted small' }, 'Paid for someone else? Put their share in ', h('b', {}, 'Reimbursable'),
      '. When they pay you back (on Venmo, say), categorize that payment as Reimbursable too, and it nets to zero. The dashboard shows what you’re still owed.'),
    h('p', { class: 'muted small', style: 'margin-bottom:0' }, 'The tag on a line tags just that part, so only its amount counts for the tag. The eye hides just that part: it still balances the split, but it doesn’t count in spending, budgets, buckets or reports.'));
  const close = modal('Split transaction', body, [
    t.splits.length > 0 && h('button', { class: 'danger left', onclick: async () => {
      try { const u = await api('PUT', `/api/transactions/${t.id}/splits`, { splits: [] }); close(); toast(t.splits.some((s) => (s.tags || []).length) ? 'Split removed, along with the tags on its lines.' : 'Split removed.'); onSaved && onSaved(u); } catch (e) { fail(e); }
    } }, 'Remove split'),
    btn('Cancel', () => close()), saveBtn], { wide: true });
}

function ruleAmountText(r) {
  const lo = r.amount_min, hi = r.amount_max;
  if (lo == null && hi == null) return '';
  if (lo === hi) return `exactly ${money(lo)}`;
  if (lo == null) return `up to ${money(hi)}`;
  if (hi == null) return `${money(lo)} or more`;
  return `${money(lo)} to ${money(hi)}`;
}

/** What a rule does, in a few words: "Groceries · rename to “Costco” · tag HSA". */
function ruleDoes(r) {
  return [r.uncategorize ? 'leave uncategorized' : r.category_id ? catLabel(catById(r.category_id)) : null, r.rename_to && `rename to “${r.rename_to}”`,
    r.tag && `tag ${r.tag}`, r.hide && 'hide'].filter(Boolean).join(' · ');
}

/** The rules that match a transaction, each with a way in to edit it: the one that's used, then any it wins over. */
function rulesFor(t, onSaved) {
  const box = h('div', { class: 'field full' }, h('span', { class: 'small muted' }, 'Rule'), h('span', { class: 'small muted' }, 'Looking…'));
  const load = (open) => api('GET', `/api/transactions/${t.id}/rules`).then(({ rules }) => {
    const words = (r) => `“${r.match_text.length > 60 ? r.match_text.slice(0, 60) + '…' : r.match_text}”`;
    // Deleting stays in this window and reads the list again: the next matching rule moves up.
    const remove = async (r) => {
      if (!confirm(`Delete the rule ${words(r)} → ${ruleDoes(r)}${r.account_name ? `, only ${r.account_name}` : ''}?\n\nIt stops applying to every transaction from now on. Ones it already changed stay as they are.`)) return;
      try { await api('DELETE', `/api/rules/${r.id}`); } catch (e) { return fail(e); }
      const more = $('details', box);
      await load(!!(more && more.open));
      toast('Rule deleted.');
    };
    const line = (r) => h('div', { class: 'small' }, `${words(r)} → ${ruleDoes(r)}`,
      r.account_name ? h('span', { class: 'muted' }, ` · only ${r.account_name}`) : null,
      ruleAmountText(r) ? h('span', { class: 'muted' }, ` · ${ruleAmountText(r)}`) : null,
      ' · ', btn('Edit rule', () => ruleModal(r, onSaved), 'link'), ' · ', btn('Delete rule', () => remove(r), 'link'));
    const [used, ...rest] = rules;
    const other = used && !t.splits.length && (used.uncategorize ? t.category_id : used.category_id && used.category_id !== t.category_id);
    box.replaceChildren(...[h('span', { class: 'small muted' }, 'Rule'),
      used ? line(used) : h('span', { class: 'small muted' }, 'No rule matches this one.'),
      other ? h('div', { class: 'small muted' }, 'This one’s category isn’t the rule’s. It was set another way, or before the rule.') : null,
      rest.length ? h('details', { class: 'small', open: open || null }, h('summary', { class: 'muted' }, `${rest.length} more ${rest.length === 1 ? 'rule matches' : 'rules match'}, but the one above wins`), rest.map(line)) : null].filter(Boolean));
  }).catch(() => box.remove());
  load();
  return box;
}

function ruleModal(rule = {}, onDone) {
  const text = h('input', { value: rule.match_text || '', placeholder: 'e.g. walmart, wal-mart, wm supercenter' });
  const cat = categorySelect(rule.category_id, null, { blank: 'Don’t change the category' });
  cat.options[0].after(h('option', { value: 'clear' }, 'Leave uncategorized (I’ll sort each one)'));
  if (rule.uncategorize) cat.value = 'clear';
  const acct = accountSelect(rule.account_id || '', null, { blank: 'Any account' });
  const rename = h('input', { value: rule.rename_to || '', placeholder: 'Leave blank to keep the bank’s name' });
  const tag = h('input', { value: rule.tag || '', placeholder: 'e.g. Tax-deductible, HSA, Deck project', list: 'rule-tags' });
  const ruleTags = h('datalist', { id: 'rule-tags' });
  loadTags().then((list) => ruleTags.replaceChildren(...list.map((t) => h('option', { value: t.name }))));
  const hide = h('input', { type: 'checkbox', checked: !!rule.hide });
  // Optional amount: any, exactly, or between (either end may be left blank). Money in or out alike.
  const lo = rule.amount_min, hi = rule.amount_max;
  const amtMode = h('select', { 'aria-label': 'Amount' }, h('option', { value: '' }, 'Any amount'),
    h('option', { value: 'exact' }, 'Exactly'), h('option', { value: 'range' }, 'Between'));
  amtMode.value = lo == null && hi == null ? '' : lo === hi ? 'exact' : 'range';
  const amtA = h('input', { class: 'money', inputmode: 'decimal', placeholder: '0.00', 'aria-label': 'Amount',
    value: lo != null ? dollars(lo) : hi != null ? '' : rule.example_amount ? dollars(Math.abs(rule.example_amount)) : '' });
  const amtB = h('input', { class: 'money', inputmode: 'decimal', placeholder: 'no limit', 'aria-label': 'Up to', value: hi != null && lo !== hi ? dollars(hi) : '' });
  const andLbl = h('span', { class: 'muted' }, 'and');
  const paintAmt = () => {
    amtA.hidden = !amtMode.value;
    amtB.hidden = andLbl.hidden = amtMode.value !== 'range';
    amtA.placeholder = amtMode.value === 'range' ? 'no limit' : '0.00';
  };
  const amounts = () => {
    const a = amtMode.value ? toCents(amtA.value) : null;
    if (amtMode.value === 'exact') return { amount_min: a, amount_max: a };
    return { amount_min: a, amount_max: amtMode.value === 'range' ? toCents(amtB.value) : null };
  };
  paintAmt();
  const preview = h('div', { class: 'small full', style: 'min-height:2.6em' });
  const mode = h('select', {},
    h('option', { value: 'uncategorized' }, 'New imports, plus past uncategorized ones'),
    h('option', { value: 'all' }, 'New imports, plus all past matches (replace their category)'),
    h('option', { value: '' }, 'New imports only'));
  mode.value = rule.id ? '' : 'uncategorized';
  // Clearing categories only does anything to past transactions that have one.
  cat.addEventListener('change', () => { if (cat.value === 'clear' && mode.value === 'uncategorized') mode.value = 'all'; });
  // A new tag is meant for past ones too, and replaces nothing. The menu shows the change; a choice made in it stands.
  let chose = false;
  mode.addEventListener('change', () => { chose = true; });
  tag.addEventListener('input', () => { if (rule.id && !chose) mode.value = tag.value.trim() && tag.value.trim() !== (rule.tag || '') ? 'uncategorized' : ''; });

  let seq = 0;
  const refresh = debounce(async () => {
    const mine = ++seq;
    if (!text.value.trim()) { preview.replaceChildren(); return; }
    // Commas separate alternatives, so "RIVERTON, OH, US" is three terms. Say which ones are too short to use.
    const ignoredNote = (list) => (list && list.length ? h('div', { class: 'small', style: 'color:var(--warn)' },
      `Ignored: ${list.map((t) => `“${t}”`).join(', ')}, too short to match on. Commas separate alternatives; put text with a comma in double quotes to match it as one.`) : '');
    let p;
    try { p = await api('POST', '/api/rules/preview', { match_text: text.value, account_id: acct.value || null, ...amounts() }); } catch { return; }
    if (mine !== seq) return;
    if (!p.count) { preview.replaceChildren(h('span', { class: 'muted' }, 'Matches nothing yet. It will still apply to future imports.'), ignoredNote(p.ignored)); return; }
    preview.replaceChildren(
      h('b', {}, `Matches ${p.count} past transaction${p.count === 1 ? '' : 's'}`),
      h('span', { class: 'muted' }, ` (now: ${p.categories.map((c) => `${c.name} ${c.count}`).join(', ')})`),
      h('div', { class: 'muted txn-sub', style: 'padding:0; max-width:none' }, 'e.g. ' + p.examples.join(' · ')), ignoredNote(p.ignored));
  }, 250);
  text.addEventListener('input', refresh);
  acct.addEventListener('change', refresh);
  amtMode.addEventListener('change', () => { paintAmt(); refresh(); if (amtMode.value) amtA.focus(); });
  amtA.addEventListener('input', refresh);
  amtB.addEventListener('input', refresh);
  refresh();

  const body = h('div', { class: 'form' },
    field('When the bank’s description contains (separate spellings with commas)', text, 'full'),
    preview,
    field('Set the category to', cat), field('Only in this account', acct),
    field('Only when the amount is (money in or out)', h('div', { style: 'display:flex; gap:8px; align-items:center' }, amtMode, amtA, andLbl, amtB), 'full'),
    field('Rename the payee to', rename, 'full'),
    field('Add a tag (optional)', h('div', {}, tag, ruleTags), 'full'),
    h('label', { class: 'check full' }, hide, 'Hide matching transactions from spending and reports'),
    field('Apply to', h('div', {}, mode, h('div', { class: 'muted small', style: 'margin-top:4px' },
      'With either of the choices that include past ones, a tag goes on every past match, categorized or not.')), 'full'),
    h('p', { class: 'muted small full', style: 'margin:0' },
      'Case, spaces and punctuation don’t matter, so “walmart” also catches “WAL-MART #1234”. When several rules match, the one with the longest matching text wins; if that’s a tie, a rule with an amount wins. So “zelle” for $15.99 can be Netflix while other Zelle payments follow a different rule.'));
  const close = modal(rule.id ? 'Edit rule' : 'New rule', body, [
    btn('Cancel', () => close()),
    btn('Save rule', async () => {
      const data = { match_text: text.value, category_id: cat.value && cat.value !== 'clear' ? Number(cat.value) : null,
        uncategorize: cat.value === 'clear',
        account_id: acct.value ? Number(acct.value) : null, rename_to: rename.value, tag: tag.value, hide: hide.checked, apply: mode.value, ...amounts() };
      if (amtMode.value && data.amount_min == null && data.amount_max == null) { fail(new Error('Type the amount, or choose “Any amount”.')); return; }
      try {
        const r = await api(rule.id ? 'PUT' : 'POST', rule.id ? `/api/rules/${rule.id}` : '/api/rules', data);
        const plural = (n) => `${n} past transaction${n === 1 ? '' : 's'}`;
        const g = r.tags || {};
        const tagged = !g.tag ? '' : (g.added ? ` It tagged ${plural(g.added)} “${g.tag}”.` : g.had ? ` ${g.had === 1 ? 'Its past match' : `All ${g.had} past matches`} already had the tag “${g.tag}”.` : '')
          + (g.lost ? ` ${g.lost} more match, but another rule wins on ${g.lost === 1 ? 'it' : 'them'}, so ${g.lost === 1 ? 'it wasn’t' : 'they weren’t'} tagged.` : '');
        toast(!mode.value ? 'Rule saved for new imports. Past transactions weren’t changed.' : 'Rule saved.' + (r.applied || !tagged ? ` It updated ${plural(r.applied)}.` : '') + tagged + (r.skipped
          ? ` ${r.skipped} other match${r.skipped === 1 ? '' : 'es'} already had a category and kept it. To change ${r.skipped === 1 ? 'it' : 'them'} too, edit the rule and set “Apply to” to all past matches.` : ''), { timeout: r.skipped || g.lost ? 12000 : 6000 });
        close();
        onDone ? onDone() : (location.hash.startsWith('#/transactions') && (state.txReload ? state.txReload(rule.example_id ?? null) : render()));
      } catch (e) { fail(e); }
    }, 'primary')]);
  text.focus();
}

/* ================================================================ checklist */

async function renderChecklist() {
  const d = await api('GET', '/api/checklist');
  const editing = !!state.checklistEdit;
  const shortDay = (iso) => new Date(iso + 'T00:00').toLocaleDateString('en-US', { weekday: 'short', month: 'short', day: 'numeric' });
  const linkEl = (l) => (l.url.startsWith('#/') ? h('a', { href: l.url }, l.label)
    : h('a', { href: l.url, target: '_blank', rel: 'noopener noreferrer' }, l.label + ' ↗'));

  function hintEl(it) {
    const x = it.hint;
    if (!x) return null;
    if (it.auto === 'invest') {
      return h('div', { class: 'ck-hint todo' }, `${monthLabel(d.month.month)}: income ${money(x.income, true)} − spending ${money(x.spending, true)} = `,
        h('b', { class: x.amount < 0 ? 'neg' : 'pos' }, money(x.amount, true)), ' to invest',
        h('span', { class: 'muted' }, ' (spending includes what went into the buckets, not what was spent from them)'),
        x.uncategorized ? h('span', { class: 'muted' }, ` · ${x.uncategorized} uncategorized not counted yet`) : null,
        ' · ', h('a', { href: '#/reports?tab=months' }, 'see the trend'));
    }
    // A percent of the income since the last time, like tithing.
    if (x.pct) {
      const from = x.last ? `since ${shortDate(x.since)}, the last ${x.category}` : `this month (no ${x.category} yet)`;
      const loose = x.uncategorized ? h('span', { class: 'muted' }, ' · ',
        h('a', { href: `#/transactions?category_id=none&start=${x.since}` }, `${x.uncategorized} uncategorized deposit${x.uncategorized === 1 ? '' : 's'}`), ' not counted yet') : null;
      if (!x.amount) return h('div', { class: 'ck-hint ' + (x.ok ? 'ok' : 'todo') }, `${x.ok ? '✓ ' : ''}No income ${from}`, loose);
      return h('div', { class: 'ck-hint todo' }, 'Give ', h('b', {}, money(x.amount)), `: ${x.pct}% of `,
        h('a', { href: `#/transactions?category_id=${x.income_ids.join(',')}&start=${x.since}`, title: 'See the income this counts' }, `${money(x.income)} income`),
        ` ${from}`, loose);
    }
    // A bucket: what to move out of it, and a way to put money in (or take some out) once, like a bonus.
    const bucket = it.auto && it.auto.startsWith('bucket:') ? Number(it.auto.slice(7)) : null;
    const once = bucket ? [' · ', btn('Change this month’s amount…', () => putInModal(thisMonth(), bucket), 'link'), ' · ', Object.assign(btn('Put money in once…', () => bucketExtraModal({ category_id: bucket }), 'link'),
      { title: 'A one-off amount on top of the monthly one, like a bonus or a gift' })] : null;
    if (bucket && x.owed) {
      return h('div', { class: 'ck-hint todo' }, 'Move ', h('b', {}, money(x.owed)), ` to checking (spent since ${shortDate(x.since)}) · `,
        Object.assign(btn('Record the move…', () => movedModal({ category_id: bucket, name: x.name, fund: { owed: x.owed, drained: x.since, carry: x.carry } }), 'link'),
          { title: 'Once you’ve moved the money at your bank' }), ' · ', h('a', { href: '#/budget' }, 'Budget'), once);
    }
    return h('div', { class: 'ck-hint ' + (x.ok ? 'ok' : x.ok === false ? 'todo' : '') }, (x.ok ? '✓ ' : '') + x.text,
      it.auto === 'balances' ? [' · ', btn('Update balances', updateBalancesModal, 'link')] : null, once);
  }

  function itemEl(it) {
    if (editing) return editRow(it);
    const cb = h('input', { type: 'checkbox', checked: it.done, 'aria-label': it.text, onchange: async () => {
      try {
        await api('PUT', `/api/checklist/${it.id}`, { done: cb.checked, period: it.period });
        it.done = cb.checked;
        li.classList.toggle('done', it.done);
        paintProgress();
      } catch (e) { cb.checked = !cb.checked; fail(e); }
    } });
    const li = h('li', { class: it.done ? 'done' : '' }, h('div', { class: 'ck-row' }, cb,
      h('div', { style: 'flex:1' }, h('div', { class: 'ck-text' }, it.text),
        it.links.length ? h('div', { class: 'ck-links' }, it.links.map(linkEl)) : null,
        hintEl(it))));
    return li;
  }

  function editRow(it) {
    const text = h('input', { value: it.text, 'aria-label': 'Item' });
    const freq = h('select', { 'aria-label': 'How often' }, h('option', { value: 'weekly' }, 'Every week'), h('option', { value: 'monthly' }, 'End of month'));
    freq.value = it.freq;
    const links = h('textarea', { rows: 2, placeholder: 'Links, one per line: Label | https://…', 'aria-label': 'Links' });
    links.value = it.links.map((l) => `${l.label} | ${l.url}`).join('\n');
    // Items with another live note (or a bucket's) keep it; the rest can work out an amount to give.
    const [, giveCat, givePct] = /^give:(\d+):(.+)$/.exec(it.auto || '') || [];
    const canGive = !it.auto || !!giveCat;
    const pct = h('input', { type: 'number', min: '0.01', max: '100', step: 'any', value: givePct || '10', 'aria-label': 'Percent of income' });
    const cat = h('select', { 'aria-label': 'Category it goes in' }, h('option', { value: '' }, 'no amount'),
      state.categories.filter((c) => c.kind === 'expense').map((c) => h('option', { value: String(c.id) }, catLabel(c))));
    cat.value = giveCat || '';
    const give = canGive ? h('div', { class: 'ck-give small' }, 'Work out an amount: ', pct, ' % of income since the last ', cat) : null;
    pct.disabled = !cat.value;
    const save = async () => {
      pct.disabled = !cat.value;
      const ls = links.value.split('\n').map((x) => x.trim()).filter(Boolean).map((x) => {
        const i = x.lastIndexOf('|');
        return i < 0 ? { label: '', url: x } : { label: x.slice(0, i).trim(), url: x.slice(i + 1).trim() };
      });
      try { await api('PUT', `/api/checklist/${it.id}`, { text: text.value, freq: freq.value, links: ls, ...(canGive ? { auto: cat.value ? `give:${cat.value}:${pct.value}` : null } : {}) }); if (freq.value !== it.freq) render(); it.freq = freq.value; }
      catch (e) { fail(e); }
    };
    [text, freq, links, pct, cat].forEach((x) => x.addEventListener('change', save));
    const move = (step) => async () => { try { await api('PUT', `/api/checklist/${it.id}`, { move: step }); render(); } catch (e) { fail(e); } };
    const indent = (on) => async () => { try { await api('PUT', `/api/checklist/${it.id}`, { indent: on }); render(); } catch (e) { fail(e); } };
    if (it.parent_id) freq.disabled = true;  // a sub-item comes up with its main item
    return h('li', {}, h('div', { class: 'ck-row' },
      h('div', { class: 'ck-edit' }, text, freq, links, give),
      h('div', { style: 'display:flex; flex-direction:column' },
        it.parent_id ? h('button', { class: 'icon', title: 'Make it a main item', 'aria-label': 'Make it a main item', onclick: indent(false) }, '←')
          : h('button', { class: 'icon', title: 'Make it a sub-item of the item above', 'aria-label': 'Make it a sub-item', onclick: indent(true) }, '→'),
        h('button', { class: 'icon', title: 'Move up', 'aria-label': 'Move up', onclick: move(-1) }, '↑'),
        h('button', { class: 'icon', title: 'Move down', 'aria-label': 'Move down', onclick: move(1) }, '↓'),
        h('button', { class: 'icon', title: 'Delete', 'aria-label': 'Delete item', onclick: async () => {
          if (!confirm(`Delete “${it.text}” from the checklist?`)) return;
          try { await api('DELETE', `/api/checklist/${it.id}`); render(); } catch (e) { fail(e); }
        } }, '✕'))));
  }

  const progress = {};
  function section(freq, title, sub) {
    const items = d.items.filter((i) => i.freq === freq);
    progress[freq] = { el: h('span', { class: 'muted small' }), items };
    if (!items.length && !editing) return null;
    return h('div', { class: 'card checklist', style: 'margin-bottom:14px' },
      h('div', { style: 'display:flex; align-items:baseline; gap:10px' }, h('b', {}, title), h('span', { class: 'muted small' }, sub),
        h('span', { class: 'spacer', style: 'flex:1' }), progress[freq].el),
      h('ul', {}, items.filter((i) => !i.parent_id || !items.some((p) => p.id === i.parent_id)).map((top) => {
        const li = itemEl(top);
        const kids = items.filter((k) => k.parent_id === top.id);
        if (kids.length) li.append(h('ul', { class: 'ck-sub' }, kids.map(itemEl)));
        return li;
      })),
      editing ? btn('+ Add item', async () => {
        try { await api('POST', '/api/checklist', { text: 'New item', freq }); render(); } catch (e) { fail(e); }
      }, 'link') : null);
  }
  function paintProgress() {
    for (const p of Object.values(progress)) {
      const done = p.items.filter((i) => i.done).length;
      p.el.textContent = editing || !p.items.length ? '' : done === p.items.length ? 'All done ✓' : `${done} of ${p.items.length} done`;
    }
  }

  const weekly = section('weekly', 'This week', `${shortDay(d.week.start)} – ${shortDay(d.week.end)}`);
  const monthly = section('monthly', 'End of month', monthLabel(d.month.month));
  setView(
    h('div', { class: 'head' }, h('h1', {}, 'Checklist'), h('span', { class: 'spacer' }),
      btn(editing ? 'Done editing' : 'Edit list', () => { state.checklistEdit = !editing; render(); }, editing ? 'primary' : '')),
    !d.items.length && !editing ? h('div', { class: 'card empty' }, 'Your checklist is empty. Click ', h('b', {}, 'Edit list'), ' to add items.') : null,
    weekly, monthly,
    h('p', { class: 'muted small' }, editing
      ? 'Changes save as you go. Links go one per line as “Label | address”; start an address with #/ for a page in Wealthwright (like #/import).'
      : 'Weekly items start fresh every Monday. End-of-month items are for last month until the 25th, then for this month. Notes under an item come from your Wealthwright data.'));
  paintProgress();
}

/* ================================================================ budget */

function budgetViewTabs() {
  const tab = (key, label) => h('button', { class: state.budgetView === key ? 'on' : '', 'aria-pressed': String(state.budgetView === key),
    onclick: () => { state.budgetView = key; render(); } }, label);
  return h('div', { class: 'seg' }, tab('budget', 'Budget'), tab('compare', 'Compare months'));
}

async function renderBudget(params) {
  state.budgetMonth = params.get('month') || state.budgetMonth || thisMonth();
  if (params.get('view')) state.budgetView = params.get('view');
  const month = state.budgetMonth;
  if (state.budgetView === 'compare') return renderCompare(month);
  const b = await api('GET', withSavings('/api/budget?month=' + month, 'budget'));
  const go = (n) => { state.budgetMonth = monthAdd(month, n); render(); };
  const tops = (kind) => b.rows.filter((r) => r.kind === kind && !r.parent_id);
  const kidsOf = (r) => b.rows.filter((k) => k.parent_id === r.category_id);
  // A top-level budget covers its sub-categories; without one, the sub-category budgets add up.
  const subSum = (r) => kidsOf(r).reduce((s, k) => s + (k.budget || 0), 0);
  const effBudget = (r) => (r.parent_id ? r.budget : r.budget || subSum(r) || null);

  const totals = { budget: h('td', { class: 'num' }), actual: h('td', { class: 'num' }), left: h('td', { class: 'num' }), bar: h('td') };
  const kBudget = h('div', { class: 'value' }), kSpent = h('div', { class: 'value' }), kLeft = h('div', { class: 'value' });
  const painters = [];
  function paintAll() {
    painters.forEach((p) => p());
    let bud = 0, inBudget = 0, act = 0;
    for (const t of tops('expense')) {
      act += t.counted;
      if (t.budget) { bud += t.budget; inBudget += t.counted; } else {
        for (const k of kidsOf(t)) if (k.budget) { bud += k.budget; inBudget += k.counted; }
      }
    }
    totals.budget.textContent = money(bud, true);
    totals.actual.textContent = money(act, true);
    totals.left.textContent = bud ? money(bud - inBudget, true) : '—';
    totals.left.className = 'num ' + (bud - inBudget < 0 ? 'neg' : '');
    totals.bar.replaceChildren(progress(inBudget, bud));
    kBudget.textContent = money(bud, true);
    kSpent.textContent = money(act, true);
    kLeft.textContent = bud ? money(bud - inBudget, true) : '—';
    kLeft.className = 'value ' + (bud && bud - inBudget < 0 ? 'neg' : '');
  }
  function progress(actual, budget) {
    if (!budget) return '';
    const pct = Math.max(0, actual / budget);
    return h('div', { class: 'bar' + (pct > 1 ? ' over' : ''), title: `${Math.round(pct * 100)}% used` }, h('i', { style: `width:${Math.min(100, pct * 100)}%` }));
  }
  function budgetInput(r, label, after) {
    const shownBudget = r.fund ? r.fund.monthly : r.budget;  // a bucket's budget this month also holds what was put in once
    const input = h('input', { class: 'cell money', inputmode: 'decimal', value: shownBudget ? dollars(shownBudget) : '', placeholder: '—', 'aria-label': `${label} for ${r.name}`,
      onchange: async () => {
        const cents = toCents(input.value);
        if (r.fund) {  // a savings bucket: this is what goes in each month
          try {
            await api('PUT', `/api/categories/${r.category_id}/fund`, { monthly: cents && cents > 0 ? cents : null });
            render();
          } catch (e) { fail(e); }
          return;
        }
        if (r.seasonal) {  // sets this month of the year; blank goes back to the amount from history
          try {
            await api('PUT', `/api/categories/${r.category_id}/seasonal`, { months: { [Number(month.slice(5))]: cents && cents > 0 ? cents : null } });
            render();
          } catch (e) { fail(e); }
          return;
        }
        try {
          await api('PUT', `/api/categories/${r.category_id}`, { budget: cents && cents > 0 ? cents : '' });
          r.budget = cents && cents > 0 ? cents : null;
          input.value = r.budget ? dollars(r.budget) : '';
          const c = catById(r.category_id); if (c) c.budget = r.budget;
          after();
        } catch (e) { fail(e); }
      } });
    return input;
  }
  function row(r) {
    const isTop = !r.parent_id;
    const hasKids = isTop && r.has_children;
    const left = h('td', { class: 'num' }), bar = h('td');
    const input = budgetInput(r, 'Budget', paintAll);
    if (r.seasonal) input.title = `Seasonal: ${MONTH_NAMES[Number(month.slice(5)) - 1]}’s budget. A number you type here is used every ${MONTH_NAMES[Number(month.slice(5)) - 1]}; clear it to go back to your history. The budget type button shows all 12 months.`;
    if (r.fund) input.title = 'Savings bucket: what goes into it each month. This is what counts toward your budget.' +
      (r.fund.extra ? ` This month also counts ${money(Math.abs(r.fund.extra))} ${r.fund.extra > 0 ? 'put in' : 'taken out'} once.` : '');
    const typeBtn = h('button', { class: 'icon' + (r.seasonal || r.fund ? ' on' : ''), title: 'Budget type: the same every month, seasonal, or a savings bucket',
      'aria-label': `Budget type for ${r.name}`, onclick: () => budgetTypeModal(r) }, budgetTypeIcon());
    // A savings bucket counts what goes in; its own row shows the real spending and the balance.
    const shown = r.fund ? r.actual : r.counted;
    const tr = h('tr', { class: isTop ? 'cat-top' : 'cat-sub' },
      h('td', {}, r.name, r.seasonal ? h('span', { class: 'badge', style: 'margin-left:6px' }, 'seasonal') : null,
        r.fund ? h('span', { class: 'badge', style: 'margin-left:6px' }, 'savings bucket') : null),
      h('td', { class: 'num', style: 'white-space:nowrap' }, input, typeBtn),
      h('td', { class: 'num' }, h('a', { href: `#/transactions?month=${month}&category_id=${r.category_id}`,
        title: r.fund ? 'Spent from the bucket this month' : '' }, money(shown, true))),
      left, bar,
      h('td', { class: 'num muted' }, r.avg3 ? money(r.avg3, true) : '—'));
    painters.push(() => {
      const eff = effBudget(r);
      if (hasKids) {
        input.placeholder = !r.budget && subSum(r) ? dollars(subSum(r)) : '—';
        input.title = r.budget ? 'This budget covers all its sub-categories.' : 'Blank: the sub-category budgets add up. Type a number to budget the whole group instead.';
      }
      if (r.fund) {
        left.replaceChildren(r.fund.end == null ? h('a', { href: 'javascript:void 0', onclick: () => budgetTypeModal(r), title: 'Enter the balance from your bank' }, 'set balance')
          : h('span', { title: 'Balance in the bucket at the end of this month' }, money(r.fund.end, true)));
        left.className = 'num ' + (r.fund.end != null && r.fund.end < 0 ? 'neg' : '');
        bar.replaceChildren(h('span', { class: 'muted small' }, 'balance'));
        return;
      }
      left.textContent = eff ? money(eff - shown, true) : '—';
      left.className = 'num ' + (eff && eff - shown < 0 ? 'neg' : '');
      bar.replaceChildren(progress(shown, eff));
      tr.classList.toggle('dim', !eff && !shown && !r.avg3);
    });
    return tr;
  }
  const expRows = tops('expense').flatMap((t) => [row(t), ...kidsOf(t).map(row)]);
  const expTable = h('div', { class: 'table-wrap' }, h('table', {},
    h('thead', {}, h('tr', {}, h('th', {}, 'Category'), h('th', { class: 'num' }, 'Monthly budget'), h('th', { class: 'num' }, 'Spent'),
      h('th', { class: 'num' }, 'Left'), h('th', { style: 'width:22%' }, ''), h('th', { class: 'num' }, '3-month avg'))),
    h('tbody', {}, expRows, h('tr', { class: 'total' }, h('td', {}, 'Total'), totals.budget, totals.actual, totals.left, totals.bar, h('td')))));

  const incRow = (r) => h('tr', { class: r.parent_id ? 'cat-sub' : 'cat-top' }, h('td', {}, r.name),
    h('td', { class: 'num' }, budgetInput(r, 'Expected', () => {})),
    h('td', { class: 'num' }, h('a', { href: `#/transactions?month=${month}&category_id=${r.category_id}` }, money(r.actual, true))),
    h('td', { class: 'num muted' }, r.avg3 ? money(r.avg3, true) : '—'));
  const incRows = tops('income').flatMap((t) => [incRow(t), ...kidsOf(t).map(incRow)]);
  const incomeTotal = tops('income').reduce((s, r) => s + r.actual, 0);

  setView(
    h('div', { class: 'head' }, h('h1', {}, 'Budget'),
      h('div', { class: 'monthnav' }, h('button', { 'aria-label': 'Previous month', onclick: () => go(-1) }, '‹'), h('span', {}, monthLabel(month)),
        h('button', { 'aria-label': 'Next month', onclick: () => go(1) }, '›')),
      month !== thisMonth() && btn('This month', () => { state.budgetMonth = thisMonth(); render(); }),
      budgetViewTabs(), savingsSwitch('budget'),
      h('span', { class: 'spacer' }),
      btn('Update budgets from averages…', () => budgetsFromAverages(b.rows, month)),
      btn('Email report…', () => reportModal(month), 'primary')),
    b.uncategorized.count ? h('div', { class: 'alert' }, h('b', {}, `${b.uncategorized.count} uncategorized`),
      h('span', {}, `transactions (${money(b.uncategorized.outflow)} out) aren't counted below yet.`),
      h('a', { href: `#/transactions?month=${month}&category_id=none` }, 'Categorize')) : null,
    h('div', { class: 'grid kpis' },
      h('div', { class: 'card kpi' }, h('div', { class: 'label' }, 'Budgeted'), kBudget),
      h('div', { class: 'card kpi' }, h('div', { class: 'label' }, 'Spent'), kSpent),
      h('div', { class: 'card kpi' }, h('div', { class: 'label' }, 'Left in budgeted categories'), kLeft),
      h('div', { class: 'card kpi' }, h('div', { class: 'label' }, 'Income'), h('div', { class: 'value' }, money(incomeTotal, true)))),
    fundsCard(b.rows.filter((r) => r.fund), month),
    expTable,
    h('h3', {}, 'Income'),
    h('div', { class: 'table-wrap' }, h('table', {},
      h('thead', {}, h('tr', {}, h('th', {}, 'Category'), h('th', { class: 'num' }, 'Expected'), h('th', { class: 'num' }, 'Received'), h('th', { class: 'num' }, '3-month avg'))),
      h('tbody', {}, incRows))),
    h('p', { class: 'muted small' }, 'Budgets repeat every month. Budget a whole group (Food) or its sub-categories (Groceries, Dining Out): a group budget covers everything under it; leave it blank and the sub-category budgets add up. Transfers, Reimbursable and hidden transactions aren’t spending. Add or rename categories on the Rules & categories page.'));
  paintAll();
}

/** Savings buckets this month: what went in, what came out, what's left, and what to move out to cover purchases. */
function fundsCard(funds, month) {
  if (!funds.length) return null;
  const now = month === thisMonth();
  const cell = (v, cls = '') => h('td', { class: 'num ' + cls }, v == null ? '—' : money(v, true));
  const owedCell = (r) => {
    const f = r.fund;
    if (f.owed == null) return h('td', { class: 'num muted' }, '—');
    if (f.owed < 0) return h('td', { class: 'num muted', title: `You’ve moved ${money(-f.owed)} more than you’ve spent from it. It comes off what there is to move next.` }, `${money(-f.owed)} ahead`);
    if (!f.owed) return h('td', { class: 'num muted', title: `Nothing spent from it since ${shortDate(f.drained)}` }, '$0');
    return h('td', { class: 'num', style: 'white-space:nowrap' },
      h('a', { href: `#/transactions?category_id=${r.category_id}&start=${f.drained}&end=${state.today}`,
        title: `Spent from ${r.name} since you last moved money out (${shortDate(f.drained)})${!f.carry ? '' : f.carry > 0 ? `, plus ${money(f.carry)} from before that it didn’t cover` : `, less ${money(-f.carry)} moved ahead`}` }, h('b', {}, money(f.owed))),
      ' ', btn('Moved…', () => movedModal(r), 'link'));
  };
  return h('div', { class: 'card', style: 'margin-bottom:14px' },
    h('div', { style: 'display:flex; align-items:baseline; gap:10px' }, h('b', {}, 'Savings buckets'),
      h('span', { class: 'muted small', style: 'flex:1' }, `${monthLabel(month)}: what goes in counts toward the budget; what's spent from a bucket comes off its balance instead of counting as over budget. “To move” is what you've spent from it since you last moved money from savings to checking.`),
      now ? btn('Match my bank…', () => bucketBalancesModal()) : null,
      btn('Change amounts…', () => putInModal(month)),
      btn('Put money in once…', () => bucketExtraModal({ date: now ? state.today : `${month}-01` }))),
    h('table', { class: 'small', style: 'margin-top:6px' },
      h('thead', {}, h('tr', {}, h('th', {}, 'Bucket'), h('th', { class: 'num' }, 'Start of month'), h('th', { class: 'num' }, 'Put in'),
        h('th', { class: 'num' }, 'Spent'), h('th', { class: 'num' }, 'Balance'), h('th', { class: 'num' }, 'To move to checking'))),
      h('tbody', {}, funds.map((r) => h('tr', {},
        h('td', {}, r.name),
        cell(r.fund.start, 'muted'),
        h('td', { class: 'num', style: 'white-space:nowrap' },
          Object.assign(btn([money(r.fund.added, true), r.fund.extra || r.fund.put !== r.fund.monthly ? '*' : ''], () => putInModal(month, r.category_id), 'link pos'),
            { title: `${r.fund.put !== r.fund.monthly ? `${money(r.fund.put)} instead of the usual ${money(r.fund.monthly)}` : `${money(r.fund.monthly)} a month`}${
              r.fund.extra ? `, ${r.fund.extra > 0 ? 'plus' : 'less'} ${money(Math.abs(r.fund.extra))} once` : ''}. Click to change what went in.` }),
          ' ', Object.assign(btn('+', () => bucketExtraModal({ category_id: r.category_id, date: now ? state.today : `${month}-01` }), 'link'),
            { title: `Put money into ${r.name} once, or take some out` })),
        h('td', { class: 'num' }, h('a', { href: `#/transactions?month=${month}&category_id=${r.category_id}` }, money(r.fund.spent, true))),
        r.fund.end == null ? h('td', { class: 'num' }, h('a', { href: 'javascript:void 0', onclick: () => budgetTypeModal(r) }, 'set balance'))
          : h('td', { class: 'num ' + (r.fund.end < 0 ? 'neg' : ''),
            title: now && r.fund.owed > 0 ? `Until you move the ${money(r.fund.owed)}, your bank shows about ${money(r.fund.end + r.fund.owed)}` : '' },
          now ? Object.assign(btn(money(r.fund.end, true), () => bucketBalancesModal(r.category_id), 'link' + (r.fund.end < 0 ? ' neg' : '')),
            { title: `${money(r.fund.end)} available${r.fund.owed > 0 ? `; until you move the ${money(r.fund.owed)}, your bank shows about ${money(r.fund.end + r.fund.owed)}` : ''}. Click if your bank says something else.` })
            : money(r.fund.end, true)),
        owedCell(r))))),
    funds.some((r) => r.fund.put !== r.fund.monthly) ? h('div', { class: 'small', style: 'margin:6px 0 0' },
      h('span', { class: 'muted' }, '* Not the usual amount this month: '),
      funds.filter((r) => r.fund.put !== r.fund.monthly).map((r) => h('span', { style: 'margin-right:12px; white-space:nowrap' },
        `${r.name} ${money(r.fund.put)} `, h('span', { class: 'muted' }, `instead of ${money(r.fund.monthly)}`)))) : null,
    funds.some((r) => r.fund.extras.length) ? h('div', { class: 'small', style: 'margin:6px 0 0' },
      h('span', { class: 'muted' }, '* Put in or taken out once this month: '),
      funds.flatMap((r) => r.fund.extras.map((x) => h('span', { style: 'margin-right:12px; white-space:nowrap' },
        `${r.name} ${x.amount > 0 ? '+' : '−'}${money(Math.abs(x.amount))}`, x.note ? h('span', { class: 'muted' }, ` (${x.note})`) : null,
        ' ', h('span', { class: 'muted' }, shortDate(x.date)), ' ',
        btn('Remove', async () => {
          if (!confirm(`Remove ${money(Math.abs(x.amount))} ${x.amount > 0 ? 'put into' : 'taken out of'} ${r.name}?`)) return;
          try { await api('DELETE', `/api/fund-extras/${x.id}`); toast('Removed.'); render(); } catch (e) { fail(e); }
        }, 'link'))))) : null,
    funds.some((r) => r.fund.owed > 0) ? h('p', { class: 'muted small', style: 'margin:6px 0 0' },
      `Total to move: ${money(funds.reduce((s, r) => s + Math.max(0, r.fund.owed || 0), 0))}. After the transfer, click Moved and enter what you moved; any difference carries over.`) : null);
}

/** Put money into a savings bucket once (a bonus, a gift), or take some out without buying anything. It counts in
 *  the month it's dated, on top of the monthly amount: the bucket's balance, its budget, Trends, Reports and To invest. */
function bucketExtraModal(pre = {}) {
  const funds = state.categories.filter((c) => c.fund);
  if (!funds.length) return toast('Make a category a savings bucket first (Budget page, budget type button).');
  const which = h('select', { 'aria-label': 'Bucket' }, funds.map((c) => h('option', { value: c.id, selected: c.id === pre.category_id || null }, c.parent_name ? `${c.parent_name} › ${c.name}` : c.name)));
  let out = !!pre.out;
  const dir = h('div', { class: 'seg', role: 'group', 'aria-label': 'Put in or take out' });
  const paint = () => dir.replaceChildren(...[[false, 'Put in'], [true, 'Take out']].map(([v, t]) =>
    h('button', { type: 'button', class: out === v ? 'on' : '', 'aria-pressed': String(out === v), onclick: () => { out = v; paint(); } }, t)));
  paint();
  const amount = h('input', { type: 'text', inputmode: 'decimal', value: pre.amount ? dollars(pre.amount) : '', placeholder: '500.00', 'aria-label': 'Amount' });
  const date = h('input', { type: 'date', value: pre.date || state.today, 'aria-label': 'Date' });
  const note = h('input', { type: 'text', value: pre.note || '', maxlength: 200, placeholder: 'Bonus', 'aria-label': 'Note' });
  const close = modal('Put money into a bucket, once', h('div', {},
    h('p', { class: 'muted small', style: 'margin-top:0' }, 'On top of its monthly amount. It counts as set aside in the month of its date: the bucket’s balance and budget go up, and To invest goes down by it. Take out is for moving money out of a bucket without buying anything.'),
    pre.transaction_id ? h('p', { class: 'small', style: 'margin-top:0' }, `From the transaction “${pre.note || ''}” on ${shortDate(pre.date)}. The transaction itself stays as it is.`) : null,
    pre.counted ? h('div', { class: 'alert', style: 'margin:0 0 10px' }, `It’s in ${pre.counted}, so it already counts there. Give it a transfer category (like a move to savings) so it isn’t counted twice.`) : null,
    field('Bucket', which), h('div', { style: 'margin:4px 0 10px' }, dir), field('Amount', amount), field('Date', date), field('Note (optional)', note)), [
    btn('Cancel', () => close()),
    btn('Save', async () => {
      const c = toCents(amount.value);
      if (!c || c < 0) { amount.focus(); return toast('Enter an amount above zero.'); }
      try {
        await api('POST', '/api/fund-extras', { category_id: Number(which.value), amount: out ? -c : c, date: date.value || state.today,
          note: note.value, transaction_id: pre.transaction_id || null });
        close();
        const name = which.selectedOptions[0].textContent;
        toast(out ? `${money(c)} taken out of ${name}.` : `${money(c)} put into ${name}.`);
        if (/^#\/(budget|checklist)/.test(location.hash)) render();
      } catch (e) { fail(e); }
    }, 'primary')]);
  amount.focus();
}

/** Type what the bank shows in each bucket today; only the ones that differ are changed. */
async function bucketBalancesModal(focus) {
  let funds;
  try { funds = (await api('GET', '/api/budget?month=' + thisMonth())).rows.filter((r) => r.fund); } catch (e) { return fail(e); }
  const rows = funds.map((r) => {
    const expect = r.fund.end == null ? null : r.fund.end + (r.fund.owed || 0);
    const x = { r, expect, off: h('td', { class: 'num muted' }),
      input: h('input', { class: 'cell money', inputmode: 'decimal', value: expect == null ? '' : dollars(expect), placeholder: '0.00', 'aria-label': `${r.name} at the bank`, oninput: () => paint(x) }) };
    return x;
  });
  function paint(x) {
    const v = toCents(x.input.value), d = v == null || x.expect == null ? 0 : v - x.expect;
    x.off.textContent = d ? `${d > 0 ? '+' : '−'}${money(Math.abs(d))}` : '';
  }
  const waiting = funds.filter((r) => r.fund.owed > 0);
  const close = modal('Match your bank’s bucket balances', h('div', {},
    h('p', { class: 'muted small', style: 'margin-top:0' }, 'Type what your bank shows in each bucket today. Wealthwright carries on from there; past months keep their numbers.'),
    h('table', {}, h('thead', {}, h('tr', {}, h('th', {}, 'Bucket'), h('th', { class: 'num' }, 'Expected at the bank'), h('th', { class: 'num' }, 'Your bank shows'), h('th', { class: 'num' }, 'Difference'))),
      h('tbody', {}, rows.map((x) => h('tr', {}, h('td', {}, x.r.name), h('td', { class: 'num muted' }, x.expect == null ? '—' : money(x.expect)), h('td', { class: 'num' }, x.input), x.off)))),
    waiting.length ? h('p', { class: 'muted small', style: 'margin-bottom:0' }, `Your bank still holds what you haven’t moved to checking (${waiting.map((r) => `${r.name} ${money(r.fund.owed)}`).join(', ')}), so it shows more than the balance on the Budget page. If you’ve moved it already, click Moved… first.`) : null), [
    btn('Cancel', () => close()),
    btn('Save', async () => {
      const changed = rows.filter((x) => x.input.value.trim() && toCents(x.input.value) !== x.expect);
      const bad = changed.find((x) => toCents(x.input.value) == null);
      if (bad) { bad.input.focus(); return toast(`Enter an amount for ${bad.r.name}.`); }
      if (!changed.length) return close();
      try {
        for (const x of changed) {
          await api('PUT', `/api/categories/${x.r.category_id}/fund`, { balance: toCents(x.input.value), as_of: state.today, drained: x.r.fund.drained || state.today });
        }
        close();
        toast(`Updated ${changed.map((x) => x.r.name).join(', ')}.`);
        await refreshMeta();
        render();
      } catch (e) { fail(e); }
    }, 'primary')]);
  const first = rows.find((x) => x.r.category_id === focus) || rows[0];
  if (first) { first.input.focus(); first.input.select(); }
}

/** What really went into each bucket in a month, when it wasn't the planned amount: for that month, or from now on. */
async function putInModal(month, focus) {
  let funds;
  try { funds = (await api('GET', '/api/budget?month=' + month)).rows.filter((r) => r.fund); } catch (e) { return fail(e); }
  if (!funds.length) return toast('Make a category a savings bucket first (Budget page, budget type button).');
  const now = month === thisMonth(), total = h('td', { class: 'num' }), diff = h('td', { class: 'num muted' });
  const rows = funds.map((r) => ({ r, off: h('td', { class: 'num muted' }),
    input: h('input', { class: 'cell money', inputmode: 'decimal', value: dollars(r.fund.put), 'aria-label': `Put into ${r.name}`, oninput: () => paint() }) }));
  const cents = (x) => (x.input.value.trim() ? toCents(x.input.value) : 0);
  const gap = (d) => (d ? `${d > 0 ? '+' : '−'}${money(Math.abs(d))}` : '');
  function paint() {
    for (const x of rows) x.off.textContent = gap((cents(x) || 0) - x.r.fund.monthly);
    const sum = rows.reduce((s, x) => s + (cents(x) || 0), 0);
    total.textContent = money(sum);
    diff.textContent = gap(sum - funds.reduce((s, r) => s + r.fund.monthly, 0));
  }
  paint();
  const pick = (v, text) => h('label', { style: 'display:block; margin:4px 0' }, h('input', { type: 'radio', name: 'putin-for', value: v, checked: v === 'once' || null }), ' ', text);
  const when = h('div', { style: 'margin-top:10px' }, pick('once', `Just ${monthLabel(month)}`), pick('on', 'Every month from now on'));
  const fixed = funds.filter((r) => (r.fund.balance_as_of || '').slice(0, 7) === month);
  const close = modal(`What went into your buckets · ${monthLabel(month)}`, h('div', {},
    h('p', { class: 'muted small', style: 'margin-top:0' }, 'Type what you really put in. The balances, the month’s budget and To invest follow it.'),
    h('table', {}, h('thead', {}, h('tr', {}, h('th', {}, 'Bucket'), h('th', { class: 'num' }, 'Planned'), h('th', { class: 'num' }, 'Put in'), h('th', { class: 'num' }, 'Difference'))),
      h('tbody', {}, rows.map((x) => h('tr', {}, h('td', {}, x.r.name, x.r.fund.extra ? h('div', { class: 'muted small' }, `and ${money(Math.abs(x.r.fund.extra))} ${x.r.fund.extra > 0 ? 'put in' : 'taken out'} once`) : null),
        h('td', { class: 'num muted' }, money(x.r.fund.monthly)), h('td', { class: 'num' }, x.input), x.off))),
      h('tfoot', {}, h('tr', { class: 'total' }, h('td', {}, 'Total'), h('td', { class: 'num' }, money(funds.reduce((s, r) => s + r.fund.monthly, 0))), total, diff))),
    now ? when : null,
    fixed.length ? h('p', { class: 'muted small', style: 'margin-bottom:0' }, `You typed in the balance of ${fixed.map((r) => r.name).join(', ')} this month, so that balance stays as it is; the budget and To invest still change.`) : null), [
    btn('Cancel', () => close()),
    btn('Save', async () => {
      const bad = rows.find((x) => cents(x) == null || cents(x) < 0);
      if (bad) { bad.input.focus(); return toast(`Enter an amount of zero or more for ${bad.r.name}.`); }
      const on = now && when.querySelector('input:checked').value === 'on';
      const changed = rows.filter((x) => cents(x) !== x.r.fund.put || on && cents(x) !== x.r.fund.monthly);
      if (!changed.length) return close();
      try {
        await api('PUT', '/api/fund-months', { month, from_now_on: on, amounts: Object.fromEntries(changed.map((x) => [x.r.category_id, cents(x)])) });
        close();
        toast(on ? 'Saved as the monthly amounts from now on.' : `Saved for ${monthLabel(month)}.`);
        await refreshMeta();
        if (/^#\/(budget|checklist)/.test(location.hash)) render();
      } catch (e) { fail(e); }
    }, 'primary')]);
  const first = rows.find((x) => x.r.category_id === focus) || rows[0];
  first.input.focus(); first.input.select();
}

/** Record that money was moved out of a bucket to cover its purchases. The balance doesn't change: they're already
 *  taken off. Moving more or less than was spent carries the difference over to the next move. */
function movedModal(r) {
  const f = r.fund;
  const date = h('input', { type: 'date', value: state.today, min: f.drained, max: state.today, 'aria-label': 'Moved on' });
  const amount = h('input', { type: 'text', inputmode: 'decimal', value: dollars(f.owed), 'aria-label': 'Amount moved', oninput: () => paint() });
  const after = h('p', { class: 'muted small', style: 'margin-bottom:0', 'aria-live': 'polite' });
  function paint() {
    const left = f.owed - (toCents(amount.value) || 0);
    after.textContent = !left ? 'That covers all of it.' : left > 0 ? `${money(left)} stays in “To move” for next time.`
      : `That’s ${money(-left)} more than you spent. It comes off what there is to move next. If you took it out for something else, record that part with Put money in once, Take out.`;
  }
  paint();
  const close = modal(`Moved money out of ${r.name}`, h('div', {},
    h('p', { style: 'margin-top:0' }, `There’s `, h('b', {}, money(f.owed)), ` to move out of ${r.name} for what you’ve spent since ${shortDate(f.drained)}${
      !f.carry ? '' : f.carry > 0 ? `, including ${money(f.carry)} from before then` : `, after the ${money(-f.carry)} you moved ahead`}. Enter what you moved from savings to checking.`),
    field('Amount moved', amount), field('Moved on', date), after), [
    btn('Cancel', () => close()),
    btn('Record it', async () => {
      const c = toCents(amount.value);
      if (!c || c < 0) { amount.focus(); return toast('Enter an amount above zero.'); }
      try {
        await api('PUT', `/api/categories/${r.category_id}/fund`, { drained: date.value || state.today, moved: true, amount: c });
        close();
        toast(`Recorded: ${money(c)} moved out of ${r.name}.`);
        render();
      } catch (e) { fail(e); }
    }, 'primary')]);
}

const COMPARE_PRESETS = [
  ['prev1', 'Month before', (m) => [monthAdd(m, -1)]],
  ['prev3', 'Previous 3 months', (m) => [1, 2, 3].map((k) => monthAdd(m, -k))],
  ['prev6', 'Previous 6 months', (m) => [1, 2, 3, 4, 5, 6].map((k) => monthAdd(m, -k))],
  ['prev12', 'Previous 12 months', (m) => Array.from({ length: 12 }, (_, k) => monthAdd(m, -k - 1))],
  ['yoy', 'Same month last year', (m) => [monthAdd(m, -12)]],
  ['custom', 'Pick months…', null],
];

async function renderCompare(month) {
  const cs = state.compare;
  const go = (n) => { state.budgetMonth = monthAdd(month, n); render(); };
  const preset = COMPARE_PRESETS.find(([k]) => k === cs.preset) || COMPARE_PRESETS[1];
  if (preset[0] === 'custom' && !cs.months.length) cs.months = [monthAdd(month, -1)];
  const others = (preset[2] ? preset[2](month) : cs.months).filter((m) => m !== month).sort();
  const d = await api('GET', withSavings('/api/compare?months=' + [month, ...others].join(','), 'budget'));
  const base = (vals) => vals[0];
  const rest = (vals) => vals.slice(1);
  const avg = (vals) => (vals.length > 1 ? Math.round(rest(vals).reduce((s, v) => s + v, 0) / (vals.length - 1)) : 0);
  const partial = month === thisMonth();
  const short = (m) => monthLabel(m) + (m === thisMonth() ? ' (so far)' : '');

  // Controls
  const presetSel = h('select', { 'aria-label': 'Compare with' }, COMPARE_PRESETS.map(([k, l]) => h('option', { value: k }, l)));
  presetSel.value = preset[0];
  presetSel.addEventListener('change', () => {
    cs.preset = presetSel.value;
    if (cs.preset === 'custom') { cs.months = others.length ? others : [monthAdd(month, -1)]; pickMonths(); } else render();
  });
  function pickMonths() {
    const choices = Array.from({ length: 36 }, (_, i) => monthAdd(thisMonth(), -i)).filter((m) => m !== month);
    const boxes = choices.map((m) => h('label', { class: 'check', style: 'width:110px' },
      h('input', { type: 'checkbox', value: m, checked: cs.months.includes(m) }), monthLabel(m)));
    const close = modal(`Compare ${monthLabel(month)} with…`, h('div', {},
      h('p', { class: 'muted small', style: 'margin-top:0' }, 'Tick any months, up to 24.'),
      h('div', { style: 'display:flex; flex-wrap:wrap; gap:8px 6px' }, boxes)), [
      btn('Cancel', () => close()),
      btn('Compare', () => {
        const picked = boxes.map((b) => b.querySelector('input')).filter((i) => i.checked).map((i) => i.value).slice(0, 24);
        if (!picked.length) return toast('Tick at least one month.');
        cs.preset = 'custom'; cs.months = picked; close(); render();
      }, 'primary')]);
  }
  // "All Food" for a group with sub-categories; no Uncategorized choice here.
  const focusSel = categorySelect(cs.focus, (v) => { cs.focus = v; render(); }, { all: true });
  focusSel.querySelector('option[value="none"]').remove();
  focusSel.options[0].textContent = 'Everything';
  focusSel.setAttribute('aria-label', 'Focus on a category');

  // Rows
  const byId = new Map(d.rows.map((r) => [r.category_id, r]));
  const kidsOf = (r) => d.rows.filter((k) => k.parent_id === r.category_id);
  const effBudget = (r) => (r.parent_id ? r.budget : r.budget || kidsOf(r).reduce((s, k) => s + (k.budget || 0), 0) || null);
  const nonzero = (r) => r.values.some((v) => v);
  const focus = cs.focus ? byId.get(Number(cs.focus)) : null;

  function diffCell(vals, kind) {
    if (vals.length < 2) return h('td', { class: 'num muted' }, '—');
    const a = avg(vals), diff = base(vals) - a;
    if (!diff) return h('td', { class: 'num muted' }, 'same');
    const good = kind === 'income' ? diff > 0 : diff < 0;
    const p = a ? Math.round(Math.abs(diff / a) * 100) : null;
    const pct = p == null ? '' : ` (${diff > 0 ? '+' : '−'}${p || '<1'}%)`;
    return h('td', { class: 'num ' + (good ? 'pos' : 'neg') }, `${diff > 0 ? '+' : '−'}${money(Math.abs(diff), true)}${pct}`);
  }
  const months = d.months;
  const cell = (v, m, cid, i) => h('td', { class: 'num' + (i === 0 ? ' base' : '') },
    v ? (cid != null ? h('a', { href: `#/transactions?month=${m}&category_id=${cid}` }, money(v, true)) : money(v, true)) : h('span', { class: 'muted' }, '·'));
  const line = (label, vals, kind, cls, cid) => h('tr', { class: cls }, h('td', {}, label),
    vals.map((v, i) => cell(v, months[i], cid, i)), h('td', { class: 'num muted' }, vals.length > 1 ? money(avg(vals), true) : '—'), diffCell(vals, kind));
  const catRow = (r) => line(r.name, r.values, r.kind, r.parent_id ? 'cat-sub' : 'cat-top', r.category_id);

  let body = [];
  if (focus) {
    const top = focus.parent_id ? byId.get(focus.parent_id) : focus;
    body.push(top === focus ? catRow(top) : null, ...(top === focus ? kidsOf(top).filter(nonzero) : [focus]).map(catRow));
  } else {
    const net = d.income.map((v, i) => v - d.spending[i]);
    body.push(line('Total spending', d.spending, 'expense', 'total'), line('Income', d.income, 'income', 'total'),
      line('Income − spending', net, 'income', 'total'));
    for (const kind of ['expense', 'income']) {
      const tops = d.rows.filter((r) => r.kind === kind && !r.parent_id && nonzero(r));
      if (!tops.length) continue;
      body.push(h('tr', { class: 'group' }, h('td', { colspan: months.length + 3 }, kind === 'expense' ? 'Spending by category' : 'Income by category')));
      for (const t of tops) body.push(catRow(t), ...kidsOf(t).filter(nonzero).map(catRow));
    }
  }
  body = body.filter(Boolean);

  // Chart: the focused line (or total spending) month by month, oldest first.
  const series = focus ? focus.values : d.spending;
  const order = months.map((m, i) => [m, series[i]]).sort((a, b) => a[0].localeCompare(b[0]));
  const bud = focus ? (focus.kind === 'expense' ? effBudget(focus) : null) : d.budget_total;
  const canvas = h('canvas', { role: 'img', 'aria-label': `${focus ? focus.name : 'Total spending'} by month` });
  const a = avg(series);
  const headline = others.length ? (() => {
    const diff = base(series) - a;
    const what = focus ? focus.name : 'spending';
    const isIncome = focus && focus.kind === 'income';
    if (!diff) return `${monthLabel(month)} ${what} matched the average of the months you picked.`;
    return `${partial ? 'So far, ' : ''}${monthLabel(month)} ${what} was ${money(Math.abs(diff), true)} ${diff > 0 ? (isIncome ? 'higher' : 'more') : (isIncome ? 'lower' : 'less')} than the ${others.length > 1 ? `${others.length}-month average` : monthLabel(others[0])} (${money(base(series), true)} vs ${money(a, true)}).`;
  })() : '';

  setView(
    h('div', { class: 'head' }, h('h1', {}, 'Budget'),
      h('div', { class: 'monthnav' }, h('button', { 'aria-label': 'Previous month', onclick: () => go(-1) }, '‹'), h('span', {}, monthLabel(month)),
        h('button', { 'aria-label': 'Next month', onclick: () => go(1) }, '›')),
      month !== thisMonth() && btn('This month', () => { state.budgetMonth = thisMonth(); render(); }),
      budgetViewTabs(), savingsSwitch('budget')),
    h('div', { class: 'toolbar' }, field('Compare ' + monthLabel(month) + ' with', presetSel),
      preset[0] === 'custom' && h('div', { style: 'align-self:flex-end' }, btn(`${others.length} month${others.length === 1 ? '' : 's'} · change`, pickMonths, 'link')),
      field('Show', focusSel)),
    headline && h('p', { style: 'margin:0 0 12px; font-size:15px' }, headline),
    h('div', { class: 'card', style: 'margin-bottom:14px' }, h('div', { class: 'chart-box', style: 'height:220px' }, canvas)),
    h('div', { class: 'table-wrap' }, h('table', { class: 'compare' },
      h('thead', {}, h('tr', {}, h('th', {}, focus ? focus.name : 'Category'),
        months.map((m, i) => h('th', { class: 'num' + (i === 0 ? ' base' : '') }, short(m))),
        h('th', { class: 'num' }, others.length > 1 ? 'Average' : ''), h('th', { class: 'num' }, `${MONTHS[Number(month.slice(5)) - 1]} vs ${others.length > 1 ? 'average' : 'then'}`))),
      h('tbody', {}, body))),
    h('p', { class: 'muted small' }, 'Bold rows include their sub-categories. Click an amount to see its transactions. Green means you spent less (or earned more) than the comparison.'
      + (d.uncategorized.some((n) => n) ? ' Uncategorized transactions aren’t included.' : '')
      + (partial ? ' This month isn’t over yet, so it will usually look lower.' : '')));

  if (!window.Chart) return;
  const c1 = cssVar('--chart-1'), c3 = cssVar('--chart-3'), grid = cssVar('--line');
  Chart.defaults.color = cssVar('--muted');
  Chart.defaults.font.family = getComputedStyle(document.body).fontFamily;
  const datasets = [{ type: 'bar', label: focus ? focus.name : 'Spending', data: order.map(([, v]) => v / 100),
    backgroundColor: order.map(([m]) => (m === month ? c1 : alpha(c3, 0.7))), borderRadius: 3 }];
  if (bud) datasets.push({ type: 'line', label: 'Budget', data: order.map(() => bud / 100), borderColor: cssVar('--chart-2'),
    borderDash: [5, 4], borderWidth: 1.5, pointRadius: 0 });
  state.charts.push(new Chart(canvas, {
    data: { labels: order.map(([m]) => monthLabel(m)), datasets },
    options: { maintainAspectRatio: false, plugins: { legend: { display: !!bud, position: 'bottom', labels: { boxWidth: 10 } },
      tooltip: { callbacks: { label: (ctx) => `${ctx.dataset.label}: ${USD0.format(ctx.parsed.y)}` } } },
      scales: { y: { beginAtZero: true, ticks: { callback: (v) => COMPACT.format(v) }, grid: { color: grid }, border: { display: false } }, x: { grid: { display: false } } } },
  }));
}

const MONTH_NAMES = ['January', 'February', 'March', 'April', 'May', 'June', 'July', 'August', 'September', 'October', 'November', 'December'];

function budgetTypeIcon() {
  const ns = 'http://www.w3.org/2000/svg';
  const svg = document.createElementNS(ns, 'svg');
  for (const [k, v] of Object.entries({ width: 15, height: 15, viewBox: '0 0 24 24', fill: 'none', stroke: 'currentColor',
    'stroke-width': 2, 'stroke-linecap': 'round', 'stroke-linejoin': 'round', 'aria-hidden': 'true' })) svg.setAttribute(k, v);
  for (const d of ['M4 7h10', 'M18 7h2', 'M4 17h4', 'M12 17h8', 'M16 5v4', 'M10 15v4']) {
    const p = document.createElementNS(ns, 'path'); p.setAttribute('d', d); svg.append(p);
  }
  return svg;
}

/** A category's budget type: one amount every month, seasonal (follows the time of year), or a savings bucket. */
async function budgetTypeModal(r) {
  let plan;
  try { plan = await api('GET', `/api/categories/${r.category_id}/seasonal`); } catch (e) { return fail(e); }
  const cat = catById(r.category_id) || {};
  const current = r.fund ? 'fund' : plan.seasonal ? 'seasonal' : 'regular';
  const radio = (value, label, sub) => h('label', { class: 'check', style: 'align-items:flex-start; margin:4px 0' },
    h('input', { type: 'radio', name: 'btype', value, checked: value === current, style: 'margin-top:3px' }),
    h('span', {}, h('b', {}, label), h('div', { class: 'muted small' }, sub)));
  const choices = h('div', {},
    radio('regular', 'The same every month', 'One monthly budget, like most categories.'),
    radio('seasonal', 'Seasonal', 'Changes with the time of year: each month follows that month in past years. Good for power and gas bills.'),
    radio('fund', 'Savings bucket', 'Set an amount aside every month and spend it in bigger chunks (kids, home, travel, emergencies). Shows a running balance instead of “over budget”.'));
  const type = () => choices.querySelector('input:checked').value;

  // Seasonal: the next 12 months
  const rows = plan.months.map((m) => {
    const input = h('input', { class: 'money', inputmode: 'decimal', value: m.set != null ? dollars(m.set) : '',
      placeholder: m.auto != null ? dollars(m.auto) : plan.fixed_budget ? dollars(plan.fixed_budget) : '—', 'aria-label': `Budget for ${monthLabel(m.month)}` });
    const from = m.auto != null
      ? `${money(m.auto, true)} (${m.years === 1 ? monthLabel(monthAdd(m.month, -12)) : `average of ${m.years} years`})`
      : 'no history yet';
    return { m, input, tr: h('tr', {}, h('td', {}, monthLabel(m.month)), h('td', { class: 'muted' }, from), h('td', { class: 'num' }, input)) };
  });
  const seasonalPanel = h('div', {},
    h('p', { class: 'muted small' },
      'Each month’s budget is what you spent in that month last year (averaged when there are more years), rounded up to $10. ',
      'Type an amount to set a month yourself; it’s used for that month every year. Leave it blank to follow your history. ',
      plan.fixed_budget ? `With no history for a month, it uses ${money(plan.fixed_budget, true)}.` : ''),
    h('table', { class: 'small' },
      h('thead', {}, h('tr', {}, h('th', {}, 'Month'), h('th', {}, 'From your history'), h('th', { class: 'num' }, 'Budget'))),
      h('tbody', {}, rows.map((x) => x.tr))));

  // Savings bucket: how much goes in each month, and the balance today
  const f = r.fund || {};
  const monthly = h('input', { class: 'money', inputmode: 'decimal', placeholder: '0.00', 'aria-label': 'Set aside each month',
    value: cat.fund_monthly != null ? dollars(cat.fund_monthly) : r.budget && !r.seasonal ? dollars(r.budget) : '' });
  const inBank = f.end != null ? f.end + (f.owed || 0) : null;
  const balance = h('input', { class: 'money', inputmode: 'decimal', placeholder: inBank != null ? dollars(inBank) : '0.00', 'aria-label': 'Balance at the bank' });
  const asOf = h('input', { type: 'date', value: state.today, max: state.today, 'aria-label': 'Balance as of' });
  const drained = h('input', { type: 'date', value: f.drained || state.today, max: state.today, 'aria-label': 'Last moved money out' });
  const fundPanel = h('div', { class: 'form', style: 'margin-top:8px' },
    field('Set aside each month', monthly),
    field('Last moved money out of it to cover purchases', drained),
    field(inBank != null ? `Balance at the bank (Wealthwright expects ${money(inBank)}; type to correct it)` : 'Balance in the bucket at the bank', balance),
    field('As of', asOf),
    h('p', { class: 'muted small full', style: 'margin:0' },
      'Wealthwright adds the monthly amount each month and takes off what you spend in this category. Purchases since you last moved money out show as “To move to checking” until you do. ',
      'A new monthly amount applies from this month on; earlier months keep theirs. The monthly amount counts toward your budget; spending from the bucket doesn’t count as over budget.'));

  const panels = h('div', {});
  const paint = () => panels.replaceChildren(type() === 'seasonal' ? seasonalPanel : type() === 'fund' ? fundPanel : h('p', { class: 'muted small' },
    'One budget every month. Type it in the Monthly budget column.'));
  choices.addEventListener('change', paint);
  paint();

  const close = modal(`Budget type · ${plan.name}`, h('div', {}, choices, h('hr', { style: 'border:0; border-top:1px solid var(--line); margin:10px 0' }), panels), [
    btn('Cancel', () => close()),
    btn('Save', async () => {
      const t = type();
      try {
        if (t === 'seasonal') {
          const months = {};
          for (const x of rows) { const v = toCents(x.input.value); months[x.m.month_num] = v && v > 0 ? v : null; }
          await api('PUT', `/api/categories/${r.category_id}/fund`, { fund: false });
          await api('PUT', `/api/categories/${r.category_id}/seasonal`, { seasonal: true, months });
        } else if (t === 'fund') {
          const body = { fund: true, monthly: toCents(monthly.value) };
          if (balance.value.trim()) { body.balance = toCents(balance.value) || 0; body.as_of = asOf.value || state.today; }
          if (drained.value && (body.balance != null || drained.value !== (f.drained || ''))) body.drained = drained.value;
          await api('PUT', `/api/categories/${r.category_id}/fund`, body);
        } else {
          await api('PUT', `/api/categories/${r.category_id}/fund`, { fund: false });
          await api('PUT', `/api/categories/${r.category_id}/seasonal`, { seasonal: false });
        }
        close();
        toast(t === 'fund' ? `${plan.name} is a savings bucket.` : t === 'seasonal' ? `${plan.name} now has a seasonal budget.` : `${plan.name} has one budget every month.`);
        await refreshMeta();
        render();
      } catch (e) { fail(e); }
    }, 'primary')]);
}

/** Set some or all budgets to their 3-month average, whether or not they already have one. */
function budgetsFromAverages(rows, month) {
  // The buckets that actually hold a budget: a group with its own budget, or a category whose group has none.
  const exp = rows.filter((r) => r.kind === 'expense');
  const groupBudgeted = new Set(exp.filter((r) => !r.parent_id && r.budget).map((r) => r.category_id));
  const buckets = [];
  for (const t of exp.filter((r) => !r.parent_id)) {
    if (groupBudgeted.has(t.category_id) || !t.has_children) buckets.push(t);
    else exp.filter((r) => r.parent_id === t.category_id).forEach((k) => buckets.push(k));
  }
  const shown = buckets.filter((r) => !r.seasonal && !r.fund && (r.budget || r.avg3 > 0));  // seasonal ones and savings buckets have their own
  if (!shown.length) return toast('There’s no spending in the last 3 months to average yet.');
  const parentName = (r) => (r.parent_id ? (exp.find((x) => x.category_id === r.parent_id) || {}).name : '');
  const roundUp = h('input', { type: 'checkbox', checked: true });
  const target = (r) => { const a = Math.max(0, r.avg3); return roundUp.checked ? Math.ceil(a / 1000) * 1000 : Math.round(a / 100) * 100; };
  const items = shown.map((r) => {
    const cb = h('input', { type: 'checkbox', 'aria-label': `Update ${r.name}`, checked: !r.budget && r.avg3 > 0 });
    const input = h('input', { class: 'money', inputmode: 'decimal', 'aria-label': `New budget for ${r.name}` });
    const it = { r, cb, input, typed: false };
    input.addEventListener('input', () => { it.typed = true; cb.checked = true; paint(); });
    cb.addEventListener('change', paint);
    return it;
  });
  const fill = () => items.forEach((it) => { if (!it.typed) it.input.value = target(it.r) ? dollars(target(it.r)) : ''; });
  roundUp.addEventListener('change', () => { fill(); paint(); });
  const summary = h('div', { class: 'small', style: 'margin-top:8px' });
  function paint() {
    const picked = items.filter((it) => it.cb.checked);
    const before = items.reduce((s, it) => s + (it.r.budget || 0), 0);
    const after = items.reduce((s, it) => s + (it.cb.checked ? toCents(it.input.value) || 0 : it.r.budget || 0), 0);
    summary.replaceChildren(h('b', {}, `${picked.length} selected`),
      h('span', { class: 'muted' }, ` · these budgets total ${money(before, true)} now, ${money(after, true)} after`));
    save.disabled = !picked.length;
  }
  const pick = (fn) => { items.forEach((it) => { it.cb.checked = fn(it.r); }); paint(); };
  const months = [3, 2, 1].map((k) => monthAdd(month, -k));
  const table = h('table', { class: 'small' },
    h('thead', {}, h('tr', {}, h('th', {}), h('th', {}, 'Category'), h('th', { class: 'num' }, 'Budget now'),
      h('th', { class: 'num' }, '3-month avg'), h('th', { class: 'num' }, 'New budget'))),
    h('tbody', {}, items.map((it) => h('tr', {},
      h('td', {}, it.cb),
      h('td', {}, it.r.name, parentName(it.r) ? h('span', { class: 'muted' }, ` · ${parentName(it.r)}`) : null),
      h('td', { class: 'num' }, it.r.budget ? money(it.r.budget, true) : h('span', { class: 'muted' }, '—')),
      h('td', { class: 'num' }, money(Math.max(0, it.r.avg3), true)),
      h('td', { class: 'num' }, it.input)))));
  const save = btn('Update budgets', async () => {
    const picked = items.filter((it) => it.cb.checked);
    try {
      for (const it of picked) {
        const v = toCents(it.input.value);
        await api('PUT', `/api/categories/${it.r.category_id}`, { budget: v && v > 0 ? v : '' });
      }
      close();
      toast(`Updated ${picked.length} budget${picked.length === 1 ? '' : 's'}.`);
      await refreshMeta();
      render();
    } catch (e) { fail(e); }
  }, 'primary');
  fill();
  paint();
  const close = modal('Update budgets from averages', h('div', {},
    h('p', { class: 'muted small', style: 'margin-top:0' },
      `Averages are ${monthLabel(months[0])} to ${monthLabel(months[2])}. Tick the budgets to update; you can change any new amount before saving. A blank new amount clears that budget.`),
    h('div', { class: 'toolbar' }, h('span', { class: 'muted small' }, 'Select:'),
      btn('Empty ones', () => pick((r) => !r.budget && r.avg3 > 0), 'link'),
      btn('All', () => pick(() => true), 'link'),
      btn('None', () => pick(() => false), 'link'),
      h('span', { class: 'spacer' }),
      h('label', { class: 'check small' }, roundUp, 'Round up to the next $10')),
    table, summary), [btn('Cancel', () => close()), save]);
}

async function reportModal(month) {
  let settings = {};
  try { settings = await api('GET', '/api/settings'); } catch { /* use blanks */ }
  const monthSel = h('select', {}, Array.from({ length: 13 }, (_, i) => monthAdd(thisMonth(), -i)).map((m) => h('option', { value: m }, monthLabel(m))));
  monthSel.value = month || monthAdd(thisMonth(), -1);
  const to = h('input', { type: 'email', multiple: true, value: settings.report_to || '', placeholder: 'name@example.com, another@example.com' });
  const note = h('textarea', { rows: 2, placeholder: 'Optional note at the top, e.g. “Big month for car repairs, back on track in December.”' });
  const subject = h('div', { class: 'small muted' });
  const frame = h('iframe', { title: 'Report preview', sandbox: 'allow-same-origin allow-modals',
    style: 'width:100%; height:440px; border:1px solid var(--line); border-radius:10px; background:#f4f5f2' });
  const attached = h('p', { class: 'small', style: 'margin:8px 0 0' });
  let seq = 0;
  const refresh = debounce(async () => {
    const mine = ++seq;
    try {
      const r = await api('POST', '/api/report', { month: monthSel.value, note: note.value });
      if (mine !== seq) return;
      frame.srcdoc = r.html;
      subject.textContent = 'Subject: ' + r.subject;
      attached.replaceChildren(...(r.attached ? ['Attached: ', h('a', { href: `/api/report/transactions.pdf?month=${r.month}` }, r.attached)] : []));
    } catch (e) { fail(e); }
  }, 300);
  monthSel.addEventListener('change', refresh);
  note.addEventListener('input', refresh);
  refresh();

  async function download() {
    if (!to.value.trim()) return toast('Add who the report goes to first.');
    try {
      const res = await fetch('/api/report/eml', { method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ month: monthSel.value, note: note.value, to: to.value }) });
      if (!res.ok) throw new Error(((await res.json().catch(() => ({}))).error) || 'Couldn’t build the email.');
      const url = URL.createObjectURL(await res.blob());
      const a = h('a', { href: url, download: `Spending report ${monthLabel(monthSel.value)}.eml` });
      document.body.append(a); a.click(); a.remove();
      setTimeout(() => URL.revokeObjectURL(url), 10000);
      toast('Email draft downloaded. Open it to review and send.');
    } catch (e) { fail(e); }
  }
  async function sendNow() {
    if (!to.value.trim()) return toast('Add who the report goes to first.');
    if (!confirm(`Email the ${monthLabel(monthSel.value)} report to ${to.value.trim()} now?`)) return;
    try {
      const r = await api('POST', '/api/report/send', { month: monthSel.value, note: note.value, to: to.value });
      close();
      toast(`Sent to ${r.sent_to}.`);
    } catch (e) { fail(e); }
  }
  const canSend = !!settings.report_from;
  const close = modal('Email the monthly report', h('div', {},
    h('div', { class: 'form' }, field('Month', monthSel), field('Send to', to), field('Note (optional)', note, 'full')),
    h('div', { style: 'margin:12px 0 6px' }, subject), frame, attached,
    h('p', { class: 'muted small' }, canSend
      ? `“Send now” emails it from ${settings.report_from}. “Download email draft” saves an .eml file to open and send from your mail app instead.`
      : 'This downloads an email draft (.eml) that’s already addressed with the report inside. Open it and it appears in your mail app ready to send. To send straight from Wealthwright, connect Gmail in the setup guide or on Reports → Emailed report.')), [
    h('button', { class: 'left', onclick: () => frame.contentWindow && frame.contentWindow.print() }, 'Print / save as PDF'),
    btn('Close', () => close()),
    btn('Download email draft', download, canSend ? '' : 'primary'),
    canSend && btn('Send now', sendNow, 'primary')]);
}

/** Every emailed report: sent, on its way, waiting, or missed, and why. */
function reportHistory(st) {
  if (!st.history.length) return null;
  const at = (iso) => new Date(iso).toLocaleString('en-US', { month: 'short', day: 'numeric', hour: 'numeric', minute: '2-digit' });
  const LOOK = { sent: ['ok', 'Sent'], waiting: ['warn', 'Waiting'], due: ['warn', 'Going out'], scheduled: ['', 'Coming up'], missed: ['bad', 'Not sent'],
    failed: ['bad', 'Failed'], empty: ['', 'Nothing to send'] };
  const why = (i) => ({
    sent: i.sent_at ? `${at(i.sent_at)}${i.how === 'you' ? ', by you' : ''}${i.sent_to ? `, to ${i.sent_to}` : ''}${i.waited && i.how === 'auto' ? `. It waited for ${i.waited}.` : ''}${i.error ? ` ${i.error}` : ''}` : 'Sent before this list was kept, so the time isn’t known.',
    waiting: `Needs newer files for ${i.waited}. It goes within half an hour of importing them.`,
    due: 'It goes within half an hour, while this PC is on.',
    scheduled: !st.wait ? 'That day, or as soon as this PC is on after it.' : i.kind === 'month' ? 'Once every account’s files for the month are in.' : 'Once every account has a file from the week before.',
    missed: i.error ? `The last try failed: ${i.error} Then the next one took over.` : i.waited ? `Still waiting for ${i.waited} when the next one took over.`
      : 'It wasn’t ready or this PC was off at check time, and then the next one took over.',
    failed: `${i.error} It tries again every half hour while this PC is on.`,
    empty: 'Nothing has been brought in for that month yet. It goes once there is.' })[i.state] || '';
  const last = st.last_run;
  return h('div', { style: 'margin-top:16px' }, h('h3', { style: 'margin:0 0 6px' }, 'Sent and not sent'),
    last ? h('p', { class: 'muted small', style: 'margin:0 0 6px' }, `Last looked for reports to send: ${at(last.at)}.`) : null,
    h('div', { class: 'table-wrap' }, h('table', { class: 'small' }, h('thead', {}, h('tr', {}, h('th', {}, 'Report'), h('th', {}, 'Due'), h('th', {}, 'Status'), h('th'))),
      h('tbody', {}, st.history.map((i) => h('tr', {}, h('td', {}, i.label), h('td', { class: 'nowrap' }, i.due ? shortDate(i.due) : ''),
        h('td', { class: 'nowrap' }, h('span', { class: 'badge ' + (LOOK[i.state] || ['', ''])[0] }, (LOOK[i.state] || ['', i.state])[1])), h('td', { class: 'muted' }, why(i))))))));
}

/** Gmail sending and the automatic monthly send, on Reports → Emailed report. */
function reportCard(settings) {
  const box = h('div', { class: 'card' });
  const reportTo = h('input', { type: 'email', multiple: true, value: settings.report_to || '', placeholder: 'name@example.com', style: 'min-width:340px', title: 'More than one? Put a comma between them.',
    onchange: async () => { try { await api('PUT', '/api/settings', { report_to: reportTo.value }); toast('Saved.'); paint(); } catch (e) { fail(e); } } });

  const saveWords = async () => { try { await api('PUT', '/api/settings', { household: household.value.trim(), report_voice: voice.value }); toast('Saved.'); refreshMeta(); } catch (e) { fail(e); } };
  const household = h('input', { value: settings.household || '', placeholder: 'For example: The Garcia Family', maxlength: 60, style: 'min-width:260px', onchange: saveWords });
  const voice = h('select', { onchange: saveWords }, h('option', { value: 'we' }, '“We spent…”'), h('option', { value: 'i' }, '“I spent…”'));
  voice.value = settings.report_voice || 'we';

  const details = h('input', { type: 'checkbox', checked: settings.report_details === '1',
    onchange: async () => { try { await api('PUT', '/api/settings', { report_details: details.checked ? '1' : '' }); toast('Saved.'); } catch (e) { details.checked = !details.checked; fail(e); } } });

  async function paint() {
    let st;
    try { st = await api('GET', '/api/report/auto'); } catch (e) { return fail(e); }
    const ready = st.connected;
    const gmail = ready
      ? h('p', { style: 'margin:0' }, 'Sends from ', h('b', {}, st.from), st.method === 'google' ? ' through Gmail (signed in with Google). ' : ' through Gmail (app password). ',
        btn('Disconnect', async () => {
          if (!confirm('Disconnect Gmail from Wealthwright? Automatic sending turns off too. You can connect again any time.')) return;
          try { await api('DELETE', '/api/report/gmail'); paint(); } catch (e) { fail(e); }
        }, 'link'))
      : h('div', {}, googleForm(), h('details', { style: 'margin-top:10px' },
        h('summary', { class: 'small', style: 'cursor:pointer' }, 'Or use a Gmail app password instead (about 3 minutes)'), gmailForm(paint)));

    const day = h('select', { 'aria-label': 'Day of the month' }, Array.from({ length: 28 }, (_, i) => h('option', { value: String(i + 1) }, ordinal(i + 1))));
    day.value = String(st.day);
    const toggle = h('input', { type: 'checkbox', checked: st.enabled, disabled: !ready });
    const pdays = h('input', { value: (st.progress.days || []).join(', '), placeholder: 'e.g. 15, 25', style: 'width:110px',
      'aria-label': 'Days for so-far reports', disabled: !st.enabled });
    const wait = h('input', { type: 'checkbox', checked: st.wait, disabled: !st.enabled });
    const saveAuto = async () => {
      try { await api('PUT', '/api/report/auto', { enabled: toggle.checked, day: day.value, progress_days: pdays.value, wait: wait.checked }); paint(); } catch (e) { fail(e); paint(); }
    };
    toggle.addEventListener('change', saveAuto);
    day.addEventListener('change', saveAuto);
    pdays.addEventListener('change', saveAuto);
    wait.addEventListener('change', saveAuto);
    const p = st.progress;
    const dayLabel = (iso) => `the ${ordinal(Number(iso.slice(8)))}`;
    const thisOne = p.date && p.date.slice(0, 7) === thisMonth();
    const progressText = !st.enabled || p.state === 'off' ? null
      : p.state === 'scheduled' ? `${thisOne ? 'This' : 'Next'} month’s so-far report goes out on ${dayLabel(p.date)}.`
      : p.state === 'sent' ? `So-far report for ${dayLabel(p.date)} sent.` + (p.next ? ` Next one: ${dayLabel(p.next)}.` : '')
      : p.state === 'waiting' ? `So-far report for ${dayLabel(p.date)} is waiting on files from the last week: ${p.waiting_on.join(', ')}.`
      : p.state === 'empty' ? 'No transactions yet this month, so there’s no so-far report to send.'
      : `So-far report for ${dayLabel(p.date)} goes out within half an hour, while this PC is on.`;

    const statusText = !st.enabled ? null
      : st.state === 'sent' ? `${st.label} report sent. Next one goes out on or after the ${ordinal(st.day)}.`
      : st.state === 'scheduled' ? `${st.label} report goes out on or after the ${ordinal(st.day)}${st.wait ? `, once every account has its ${st.label.split(' ')[0]} file` : ''}.`
      : st.state === 'later' ? `Starts with the ${st.first} report, on or after the ${ordinal(st.day)} of the month after.`
      : st.state === 'waiting' ? `${st.label} report is waiting on: ${st.waiting_on.join(', ')}. Import their files and it sends within half an hour.`
      : st.state === 'empty' ? `Wealthwright has no ${st.label} transactions, so there’s no report to send for it. ${monthLabel(monthAdd(st.month, 1))}’s report goes out on or after the ${ordinal(st.day)} of the month after.`
      : `${st.label} report goes out within half an hour, while this PC is on.`;
    const lastRun = st.last_run && st.last_run.result.startsWith('failed')
      ? h('p', { class: 'small', style: 'color:var(--neg); margin:6px 0 0' }, `Last try (${st.last_run.at.replace('T', ' ')}): ${st.last_run.result}`) : null;

    box.replaceChildren(...[
      h('div', { class: 'toolbar', style: 'margin:0 0 10px' }, field('Name at the top', household), field('Written as', voice)),
      h('p', { class: 'muted small', style: 'margin:0 0 10px' }, 'Choose what’s in it on the ', h('a', { href: '#/customize?show=report' }, 'Customize page'), '.'),
      h('div', { class: 'toolbar', style: 'margin:0 0 10px' }, field('Send the reports to (commas between addresses)', reportTo),
        btn('Preview or send a report', () => reportModal(st.month))),
      h('div', { class: 'toolbar', style: 'margin:0' }, h('label', { class: 'check' }, details, 'Include the transactions behind each category'),
        h('a', { class: 'small', href: `/api/report/transactions.pdf?month=${st.month}` }, 'See the PDF')),
      h('p', { class: 'muted small', style: 'margin:6px 0 0' }, 'They’re in an attached PDF, so the email stays short. Everyone the report goes to can see every purchase, except hidden transactions.'),
      h('details', { class: 'help', style: 'margin:6px 0 12px' }, h('summary', {}, 'Tap a category right in the email (Gmail only)'),
        h('p', { class: 'small', style: 'margin:6px 0' }, 'Gmail can open each category’s transactions inside the email, but only from senders you’ve allowed. Everyone who gets the report does this once, in Gmail on a computer:'),
        h('ol', { class: 'small' },
          h('li', {}, 'Open ', h('b', {}, 'Settings → See all settings → General'), ' and find ', h('b', {}, 'Dynamic email'), '. Tick ', h('b', {}, 'Enable dynamic email'), '.'),
          h('li', {}, 'Click ', h('b', {}, 'Developer settings'), ' under it, add ', st.from ? h('b', {}, st.from) : 'the address the report comes from', ', and click OK.'),
          h('li', {}, 'Click ', h('b', {}, 'Save Changes'), ' at the bottom, then open the report again.')),
        h('p', { class: 'muted small', style: 'margin:6px 0' }, 'If the report also goes to the address it’s sent from, that copy stays the ordinary email with the PDF. It works for 30 days after the email arrives. After that, in other mail apps, and when it’s forwarded, it’s the ordinary email with the PDF.')),
      gmail,
      h('div', { class: 'toolbar', style: 'margin:12px 0 0' },
        h('label', { class: 'check' }, toggle, 'Email last month’s report automatically, on or after the'), day),
      h('p', { class: 'muted small', style: 'margin:6px 0 0' }, ready
        ? 'It goes out that day while this PC is on, or as soon as it’s on after that. Wealthwright doesn’t need to be open.'
        : 'Set up Gmail above to turn this on.'),
      statusText && h('p', { class: 'small', style: 'margin:6px 0 0' }, h('b', {}, statusText)),
      h('div', { class: 'toolbar', style: 'margin:12px 0 0' },
        h('span', { class: st.enabled ? '' : 'muted' }, 'Also email how the current month is going (spent so far vs. budget) on the'), pdays,
        h('span', { class: 'muted small' }, 'days of the month, separated by commas')),
      h('p', { class: 'muted small', style: 'margin:6px 0 0' }, 'If one hasn’t gone when the next day comes, or the month ends, it’s skipped for the newer report.'),
      progressText && h('p', { class: 'small', style: 'margin:6px 0 0' }, h('b', {}, progressText)),
      h('div', { class: 'toolbar', style: 'margin:12px 0 0' }, h('label', { class: 'check' }, wait, 'Wait until every account’s files are in')),
      h('p', { class: 'muted small', style: 'margin:6px 0 0' }, 'Ticked, a month’s report waits for a file from after the month ended, and a so-far report for one from the last week. Unticked, they go on their day with what’s there, and say which accounts are behind.'),
      lastRun, reportHistory(st)].filter(Boolean));
  }
  paint();
  return box;
}

/** `before` runs first (to save what's typed on the page, since Google takes over the tab); `back` says where to return. */
function googleForm({ before = null, back = '' } = {}) {
  const link = (href, text) => h('a', { href, target: '_blank', rel: 'noopener noreferrer' }, text + ' ↗');
  const cid = h('input', { placeholder: '…apps.googleusercontent.com, or paste the downloaded JSON', autocomplete: 'off', style: 'width:340px' });
  const secret = h('input', { type: 'password', placeholder: 'GOCSPX-…', autocomplete: 'new-password', style: 'width:200px' });
  return h('div', {},
    h('p', { style: 'margin:0 0 8px' }, h('b', {}, 'Connect Gmail with Google sign-in. '),
      'Wealthwright uses your own private Google Cloud app, so only you can use it, and it can only ', h('i', {}, 'send'), ' mail: it can’t read your inbox.'),
    h('details', { class: 'help', style: 'margin:0 0 10px', open: true }, h('summary', {}, 'One-time setup in Google Cloud (about 15 minutes)'),
      h('ol', { class: 'small' },
        h('li', {}, 'Open ', link('https://console.cloud.google.com/projectcreate', 'Google Cloud: new project'), ', sign in with your Gmail, name the project “Wealthwright”, and click Create. It’s free and needs no card.'),
        h('li', {}, 'Open ', link('https://console.cloud.google.com/apis/library/gmail.googleapis.com', 'Gmail API'), ', check that Wealthwright is the selected project at the top, and click ', h('b', {}, 'Enable'), '.'),
        h('li', {}, 'Open ', link('https://console.cloud.google.com/auth/overview', 'Google Auth Platform'), ' and click ', h('b', {}, 'Get started'), '. App name: Wealthwright. Support email: your Gmail. Audience: ', h('b', {}, 'External'), '. Contact email: your Gmail. Agree and click Create.'),
        h('li', {}, 'Go to ', link('https://console.cloud.google.com/auth/audience', 'Audience'), ' and click ', h('b', {}, 'Publish app'), ', then Confirm. (In “Testing”, Google signs Wealthwright out every 7 days and the automatic email would stop. Publishing doesn’t make anything public.)'),
        h('li', {}, 'Go to ', link('https://console.cloud.google.com/auth/clients/create', 'Clients → Create client'), '. Application type: ', h('b', {}, 'Desktop app'), '. Name: Wealthwright. Click Create, then copy the ', h('b', {}, 'Client ID'), ' and ', h('b', {}, 'Client secret'), ' (or download the JSON) into the boxes below.'),
        h('li', {}, 'Click ', h('b', {}, 'Sign in with Google'), ' below and pick your Gmail. Google will say it “hasn’t verified this app”, because it’s yours and private: click ', h('b', {}, 'Advanced → Go to Wealthwright'), ', tick ', h('b', {}, 'Send email on your behalf'), ', and Continue.'))),
    h('div', { class: 'toolbar', style: 'margin:0' }, field('Client ID', cid), field('Client secret', secret),
      btn('Sign in with Google', async (ev) => {
        ev.target.disabled = true;
        try {
          if (before) await before();
          const r = await api('POST', '/api/report/google', { client_id: cid.value, client_secret: secret.value, back });
          location.href = r.url;  // Google brings the browser back to Wealthwright when you're done
        } catch (e) { fail(e); ev.target.disabled = false; }
      }, 'primary')),
    h('p', { class: 'muted small', style: 'margin:6px 0 0' }, 'The sign-in is kept in Windows Credential Manager, not in Wealthwright’s data file. Disconnecting cancels it at Google too.'));
}

function gmailForm(done) {
  const from = h('input', { type: 'email', placeholder: 'you@gmail.com', autocomplete: 'off' });
  const pw = h('input', { type: 'password', placeholder: '16 letters', autocomplete: 'new-password', style: 'width:180px' });
  return h('div', { style: 'margin-top:8px' },
    h('p', { style: 'margin:0 0 6px' }, 'An app password is an extra password you make for one program, so you never type your real one here. You can cancel it at Google any time.'),
    h('ol', { class: 'small', style: 'margin:0 0 10px; padding-left:20px' },
      h('li', {}, 'Open ', h('a', { href: 'https://myaccount.google.com/apppasswords', target: '_blank', rel: 'noopener noreferrer' }, 'Google’s app passwords page ↗'), ' and sign in with the Gmail the report should come from.'),
      h('li', {}, 'If Google says it isn’t available, turn on ', h('a', { href: 'https://myaccount.google.com/signinoptions/two-step-verification', target: '_blank', rel: 'noopener noreferrer' }, '2-Step Verification ↗'), ' and open the page again. Some accounts never offer it; use Google sign-in for those.'),
      h('li', {}, 'Type ', h('b', {}, 'Wealthwright'), ' as the name and click ', h('b', {}, 'Create'), '. Google shows 16 letters, once.'),
      h('li', {}, 'Paste them here and click ', h('b', {}, 'Connect'), '.')),
    h('p', { class: 'muted small', style: 'margin:0 0 8px' }, 'Wealthwright only uses it to send your reports, but Google doesn’t limit what an app password can do, so don’t share it. It’s kept in Windows Credential Manager, not in your data file.'),
    h('div', { class: 'toolbar', style: 'margin:0' }, field('Gmail address', from), field('App password', pw),
      btn('Connect', async (ev) => {
        ev.target.disabled = true;
        try {
          await api('PUT', '/api/report/gmail', { from: from.value, password: pw.value });
          toast('Gmail connected.');
          done();
        } catch (e) { fail(e); ev.target.disabled = false; }
      }, 'primary')));
}

function ordinal(n) {
  const s = n % 100 >= 11 && n % 100 <= 13 ? 'th' : ({ 1: 'st', 2: 'nd', 3: 'rd' })[n % 10] || 'th';
  return n + s;
}

/* ================================================================ trends */

async function renderTrends(top) {
  const [t, inv] = await Promise.all([api('GET', '/api/trends?months=12'), api('GET', '/api/invest?months=12')]);
  const months = t.months;
  const head = h('tr', {}, h('th', {}, 'Category'), months.map((m) => h('th', { class: 'num' }, MONTHS[Number(m.slice(5)) - 1] + (m.endsWith('-01') ? ` ’${m.slice(2, 4)}` : ''))),
    h('th', { class: 'num' }, 'Avg'), h('th', { class: 'num' }, 'Total'));
  const catRow = (r) => {
    const max = Math.max(1, ...r.values);
    return h('tr', { class: r.is_parent ? 'cat-top' : 'cat-sub' }, h('td', {}, r.name),
      r.values.map((v, i) => h('td', { class: 'num' }, v ? h('a', { class: 'heat', href: `#/transactions?month=${months[i]}&category_id=${r.category_id}`,
        style: `color:var(--text); text-decoration:none; background:color-mix(in srgb, var(--accent) ${Math.round((v / max) * 28)}%, transparent)` }, money(v, true)) : h('span', { class: 'muted' }, '·'))),
      h('td', { class: 'num muted' }, money(r.avg, true)), h('td', { class: 'num' }, money(r.total, true)));
  };
  const body = t.rows.map(catRow);
  const sum = (a) => a.reduce((s, v) => s + v, 0);
  const avg = (a) => (a.length > 1 ? Math.round(sum(a.slice(0, -1)) / (a.length - 1)) : 0);
  const net = t.income.map((v, i) => v - t.spending[i] - t.savings[i]);
  const totalRow = (label, vals, cls = '', rowCls = 'total') => h('tr', { class: rowCls }, h('td', {}, label),
    vals.map((v) => h('td', { class: 'num ' + (cls === 'net' ? (v < 0 ? 'neg' : 'pos') : '') }, v ? money(v, true) : h('span', { class: 'muted' }, '·'))),
    h('td', { class: 'num muted' }, money(avg(vals), true)), h('td', { class: 'num' }, money(sum(vals), true)));
  const investCanvas = h('canvas', { 'aria-label': 'Left to invest each month' });
  const investCard = investCardEl(inv.months, investCanvas);
  setView(
    top || h('div', { class: 'head' }, h('h1', {}, 'Trends')),
    h('p', { class: 'muted', style: 'margin-top:0' }, 'The last 12 months, category by category. Click an amount to see its transactions.'),
    investCard,
    h('h3', {}, 'Spending by category'),
    t.rows.length ? h('div', { class: 'table-wrap' }, h('table', {}, h('thead', {}, head),
      h('tbody', {}, body,
        // With buckets: spending before them, plus what was set aside, makes Total spending (what everything below uses).
        t.into_buckets.some((v) => v) ? [
          totalRow('Spending before buckets', t.spending.map((v, i) => v - t.into_buckets[i]), '', 'total subtotal'),
          totalRow('+ Set aside in buckets', t.into_buckets, '', 'cat-top')] : null,
        totalRow('Total spending', t.spending), t.has_savings ? totalRow('Savings', t.savings) : null,
        totalRow('Income', t.income), totalRow(t.has_savings ? 'Income − spending − savings' : 'Income − spending', net, 'net'))))
      : h('div', { class: 'card empty' }, h('h2', {}, 'Nothing to show yet'), h('p', {}, 'Import and categorize some transactions first.')),
    h('p', { class: 'muted small' }, 'Bold rows include their sub-categories. The average leaves out the current month, since it isn’t finished. ' +
      'Savings buckets count what you set aside in them each month, not what was spent from them (that’s below).' +
      (t.has_savings ? ' Savings categories aren’t spending here: they’re the Savings line.' : '')),
    t.buckets.length ? [
      h('h3', {}, 'Pulled from savings buckets'),
      h('div', { class: 'table-wrap' }, h('table', {}, h('thead', {}, head.cloneNode(true)),
        h('tbody', {}, t.buckets.map(catRow), totalRow('Total pulled', t.buckets.reduce((acc, r) => acc.map((v, i) => v + r.values[i]), months.map(() => 0)))))),
      h('p', { class: 'muted small' }, 'What was spent from each bucket. Not counted in the totals above, since the money was already set aside.')] : null);
  drawInvestChart(inv.months, investCanvas);
}

/** What's left to invest each month: income − spending (bucket set-asides in, bucket purchases and hidden ones out). */
function investCardEl(months, canvas) {
  const done = months.slice(0, -1).filter((m) => m.income || m.spending);
  const last = done[done.length - 1];
  const now = months[months.length - 1];
  const avg = done.length ? Math.round(done.reduce((s, m) => s + m.amount, 0) / done.length) : 0;
  const total = done.reduce((s, m) => s + m.amount, 0);
  const stat = (label, v, sub) => h('div', {}, h('div', { class: 'muted small' }, label),
    h('div', { style: 'font-size:20px; font-weight:700', class: v < 0 ? 'neg' : '' }, money(v, true)), sub ? h('div', { class: 'muted small' }, sub) : null);
  return h('div', { class: 'card', style: 'margin-bottom:14px' },
    h('div', { style: 'display:flex; align-items:baseline; gap:10px' }, h('h2', { style: 'margin:0' }, 'To invest'),
      h('span', { class: 'muted small' }, 'Income minus spending. Spending includes what went into the savings buckets, but not what was spent from them, transfers or hidden transactions.')),
    h('div', { style: 'display:flex; gap:32px; margin:10px 0' },
      last ? stat(monthLabel(last.month), last.amount, `${money(last.income, true)} in − ${money(last.spending, true)} out`) : null,
      stat(`${monthLabel(now.month)} so far`, now.amount, 'not finished'),
      done.length > 1 ? stat(`Average, ${done.length} months`, avg) : null,
      done.length > 1 ? stat('Total', total) : null),
    h('div', { class: 'chart-box', style: 'height:200px' }, canvas),
    months.some((m) => m.uncategorized) ? h('p', { class: 'muted small', style: 'margin:6px 0 0' },
      'Uncategorized transactions aren’t counted until you categorize them, so a month with many of them can look better than it is.') : null);
}

function drawInvestChart(months, canvas) {
  if (!window.Chart || !canvas.isConnected) return;
  const pos = cssVar('--pos'), neg = cssVar('--neg'), grid = cssVar('--line');
  Chart.defaults.color = cssVar('--muted');
  Chart.defaults.font.family = getComputedStyle(document.body).fontFamily;
  const last = months.length - 1;
  state.charts.push(new Chart(canvas, {
    type: 'bar',
    data: { labels: months.map((m, i) => monthLabel(m.month) + (i === last ? ' (so far)' : '')),
      datasets: [{ label: 'To invest', data: months.map((m) => m.amount / 100), borderRadius: 3,
        backgroundColor: months.map((m, i) => alpha(m.amount < 0 ? neg : pos, i === last ? 0.45 : 0.85)) }] },
    options: { maintainAspectRatio: false,
      onClick: (e, els) => { if (els.length) location.hash = `#/budget?month=${months[els[0].index].month}`; },
      plugins: { legend: { display: false }, tooltip: { callbacks: {
        label: (ctx) => `To invest: ${USD0.format(ctx.parsed.y)}`,
        afterLabel: (ctx) => { const m = months[ctx.dataIndex]; return `Income ${money(m.income, true)} − spending ${money(m.spending, true)}`; } } } },
      scales: { y: { ticks: { callback: (v) => COMPACT.format(v) }, grid: { color: grid }, border: { display: false } }, x: { grid: { display: false } } } },
  }));
}

/* ================================================================ accounts */

const TYPE_GROUPS = [
  ['Cash', ['checking', 'savings', 'cash', 'venmo']], ['Credit cards', ['credit_card']], ['Investments', ['brokerage', 'hsa']],
  ['Retirement', ['retirement']], ['Education', ['education']], ['Property', ['property']], ['Loans', ['loan', 'mortgage']], ['Other', ['other']],
];
const typeLabel = (k) => (state.accountTypes.find(([key]) => key === k) || [k, k])[1];

async function renderAccounts(params) {
  await refreshMeta();
  const open = state.accounts.filter((a) => !a.closed);
  const closed = state.accounts.filter((a) => a.closed);
  const assets = open.filter((a) => !a.is_liability).reduce((s, a) => s + (a.balance || 0), 0);
  const debts = open.filter((a) => a.is_liability).reduce((s, a) => s + (a.balance || 0), 0);

  const row = (a) => {
    const age = a.balance_date ? daysSince(a.balance_date) : null;
    return h('tr', { class: a.closed ? 'dim' : '' },
      h('td', {}, h('div', {}, h('b', {}, a.name)), h('div', { class: 'muted small' }, [a.institution, typeLabel(a.type)].filter(Boolean).join(' · '))),
      h('td', { class: 'num' }, a.balance == null ? h('span', { class: 'muted' }, 'No balance') : h('span', { class: a.is_liability ? 'neg' : '' }, money(a.balance))),
      h('td', {}, a.balance_date ? h('span', { class: 'badge' + (age > 35 && !a.closed ? ' warn' : '') }, age === 0 ? 'today' : `${shortDate(a.balance_date)}`) : ''),
      h('td', { class: 'num small' }, a.txn_count ? h('a', { href: `#/transactions?account_id=${a.id}` }, `${a.txn_count} transactions`) : h('span', { class: 'muted' }, a.track_spending ? 'no transactions' : 'balance only')),
      h('td', { class: 'num' },
        btn('History', () => historyModal(a), 'link'),
        btn('Edit', () => accountModal(a), 'link')));
  };
  const sections = [];
  for (const [label, types] of TYPE_GROUPS) {
    const list = open.filter((a) => types.includes(a.type));
    if (!list.length) continue;
    const total = list.reduce((s, a) => s + (a.balance || 0), 0);
    sections.push(h('tr', { class: 'group' }, h('td', {}, label), h('td', { class: 'num' }, money(total, true)), h('td', { colspan: 3 })), list.map(row));
  }
  if (closed.length) sections.push(h('tr', { class: 'group' }, h('td', { colspan: 5 }, 'Closed')), closed.map(row));

  setView(
    h('div', { class: 'head' }, h('h1', {}, 'Accounts'), h('span', { class: 'spacer' }),
      state.accounts.length ? btn('Update balances', updateBalancesModal) : null,
      btn('+ Add account', () => accountModal(), 'primary')),
    state.accounts.length ? [
      h('div', { class: 'grid kpis' }, kpi('Net worth', money(assets - debts, true), null, 'big'), kpi('Assets', money(assets, true)), kpi('Debts', money(debts, true))),
      h('div', { class: 'table-wrap' }, h('table', {}, h('tbody', {}, sections))),
      h('p', { class: 'muted small' }, 'Balances come from imported files (QFX/OFX, Venmo, Chase checking, Fidelity positions) or what you type in. For credit cards and loans, enter what you owe as a positive number.'),
      statementsCard(),
    ] : welcome());
  if (params.get('update') && state.accounts.length) {
    history.replaceState(null, '', '#/accounts');
    updateBalancesModal();
  }
}

function accountModal(a, onSaved, preset = {}) {
  const isNew = !a;
  a = a || { name: preset.name || '', institution: '', type: preset.type || 'checking', external_id: preset.external_id || '', track_spending: null, closed: 0 };
  const name = h('input', { value: a.name, placeholder: 'e.g. Chase Sapphire' });
  const inst = h('input', { value: a.institution || '', list: 'institutions', placeholder: 'e.g. Chase' });
  const type = h('select', {}, state.accountTypes.map(([k, l]) => h('option', { value: k }, l)));
  type.value = a.type;
  let touched = !isNew;
  const track = h('input', { type: 'checkbox', checked: a.track_spending == null ? SPENDING_TYPES.includes(a.type) : !!a.track_spending, onchange: () => { touched = true; } });
  const ext = h('input', { value: a.external_id || '', placeholder: 'Last 4 digits is enough' });
  const link = h('input', { value: a.download_url || '', placeholder: 'Paste the page where you download activity' });
  const balLabel = h('span');
  const bal = h('input', { inputmode: 'decimal', placeholder: '0.00' });
  const balDate = h('input', { type: 'date', value: state.today });
  const closed = h('input', { type: 'checkbox', checked: !!a.closed });
  const syncType = () => {
    balLabel.textContent = isLiability(type.value) ? 'Amount owed today' : 'Balance today';
    if (!touched) track.checked = SPENDING_TYPES.includes(type.value);
  };
  type.addEventListener('change', syncType);
  syncType();
  const body = h('div', { class: 'form' },
    field('Name', name, 'full'), field('Institution', inst), field('Type', type),
    isNew && field(balLabel, bal), isNew && field('As of', balDate),
    field('Account number (to match downloaded files; for Venmo, the @username)', ext, 'full'),
    field('Link to its site (Open site on Import and Update balances)', link, 'full'),
    h('label', { class: 'check full' }, track, 'Count this account’s transactions in spending and budgets'),
    !isNew && h('label', { class: 'check full' }, closed, 'Account is closed (keeps its history, stops counting toward net worth)'),
    !isNew && a.type === 'credit_card' && h('div', { class: 'full' }, btn('Statement and due dates…', () => { close(); cardDatesModal(a.id); }, 'link')),
    h('datalist', { id: 'institutions' }, ['Ally Bank', 'American Express', 'Bank of America', 'Capital One', 'Chase', 'Citi', 'Discover', 'Empower', 'Fidelity', 'Schwab', 'U.S. Bank', 'Vanguard', 'Venmo', 'Wells Fargo'].map((n) => h('option', { value: n }))));
  async function save() {
    const data = { name: name.value, institution: inst.value, type: type.value, track_spending: track.checked, external_id: ext.value, closed: closed.checked, download_url: link.value };
    if (isNew && bal.value.trim()) {
      const c = toCents(bal.value);
      if (c == null) return toast('The balance isn’t a number.');
      Object.assign(data, { balance: Math.abs(c) * (isLiability(type.value) ? 1 : Math.sign(c) || 1), balance_date: balDate.value });
    }
    try {
      const r = isNew ? await api('POST', '/api/accounts', data) : await api('PUT', `/api/accounts/${a.id}`, data);
      close();
      await refreshMeta();
      toast(isNew ? `Added ${data.name}.` : 'Saved.');
      onSaved ? onSaved(r.id) : render();
    } catch (e) { fail(e); }
  }
  const close = modal(isNew ? 'Add account' : 'Edit account', body, [
    !isNew && h('button', { class: 'danger left', onclick: async () => {
      if (!confirm(`Delete ${a.name}, its ${a.txn_count} transactions and its balance history? This can’t be undone. (To keep history, mark it closed instead.)`)) return;
      try { await api('DELETE', `/api/accounts/${a.id}`); close(); await refreshMeta(); toast('Account deleted.'); render(); } catch (e) { fail(e); }
    } }, 'Delete'),
    btn('Cancel', () => close()), btn(isNew ? 'Add account' : 'Save', save, 'primary')]);
  name.focus();
}

function updateBalancesModal() {
  const date = h('input', { type: 'date', value: state.today });
  const inputs = [];
  // Over a week old (or never set) first; ones updated lately, usually by an import, folded away below.
  const age = (a) => (a.balance_date ? daysBetween(a.balance_date.slice(0, 10), state.today) : Infinity);
  const open = state.accounts.filter((a) => !a.closed).sort((a, b) => age(b) - age(a));
  const row = (a) => {
    const input = h('input', { class: 'money', inputmode: 'decimal', placeholder: a.balance == null ? '0.00' : dollars(a.balance), 'aria-label': `New balance for ${a.name}` });
    inputs.push([a, input]);
    const old = age(a) > 7, url = siteFor(a);  // the same link as Import's Downloads list
    return h('tr', {}, h('td', {}, a.name, h('div', { class: 'muted small' }, isLiability(a.type) ? 'amount owed' : typeLabel(a.type),
      url ? [' · ', h('a', { href: url, target: '_blank', rel: 'noopener noreferrer', 'aria-label': `Open the site for ${a.name}` }, 'Open site ↗')] : null)),
      h('td', { class: 'num small' }, a.balance == null ? '—' : `${money(a.balance)}`,
        h('div', { class: old ? 'neg' : 'muted' }, !a.balance_date ? 'never set' : old ? `${shortDate(a.balance_date)} · over a week old` : shortDate(a.balance_date))),
      h('td', { class: 'num' }, input));
  };
  const head = () => h('thead', {}, h('tr', {}, h('th', {}, 'Account'), h('th', { class: 'num' }, 'Last'), h('th', { class: 'num' }, 'New')));
  const stale = open.filter((a) => age(a) > 7), fresh = open.filter((a) => age(a) <= 7);
  const close = modal('Update balances', h('div', {},
    h('p', { style: 'margin-top:0' }, 'Type the balance each site shows today. Leave a box empty to skip it. “Open site” uses the link you saved with “Set link” on Import, or in the account’s Edit window on Accounts.'),
    field('Date', date),
    stale.length ? h('table', { style: 'margin-top:10px' }, head(), h('tbody', {}, stale.map(row)))
      : h('p', { class: 'muted' }, '✓ Every balance is from the last week.'),
    fresh.length ? h('details', { style: 'margin-top:10px', open: !stale.length || null },
      h('summary', {}, `Updated in the last week (${fresh.length})`),
      h('table', { style: 'margin-top:6px' }, head(), h('tbody', {}, fresh.map(row)))) : null), [
    btn('Cancel', () => close()),
    btn('Save balances', async () => {
      let n = 0;
      try {
        for (const [a, input] of inputs) {
          if (!input.value.trim()) continue;
          const c = toCents(input.value);
          if (c == null) { input.focus(); return toast(`${a.name}: not a number.`); }
          await api('POST', `/api/accounts/${a.id}/balances`, { date: date.value, balance: c });
          n++;
        }
        close();
        toast(`Saved ${n} balance${n === 1 ? '' : 's'}.`);
        await refreshMeta();
        render();
      } catch (e) { fail(e); }
    }, 'primary')]);
  inputs[0] && inputs[0][1].focus();
}

async function historyModal(a) {
  const list = await api('GET', `/api/accounts/${a.id}/balances`);
  const date = h('input', { type: 'date', value: state.today });
  const amt = h('input', { inputmode: 'decimal', placeholder: '0.00', class: 'money' });
  const paste = h('textarea', { rows: 4, placeholder: '2025-01-31, 12500.00\n2025-02-28, 12750.00' });
  const reopen = () => historyModal(acctById(a.id) || a);
  async function add(entries) {
    try {
      await api('POST', `/api/accounts/${a.id}/balances`, { entries });
      await refreshMeta();
      toast(`Saved ${entries.length} balance${entries.length === 1 ? '' : 's'}.`);
      reopen();
    } catch (e) { fail(e); }
  }
  function parseDate(s) {
    s = s.trim();
    if (/^\d{4}-\d{2}-\d{2}$/.test(s)) return s;
    const m = s.match(/^(\d{1,2})\/(\d{1,2})\/(\d{2,4})$/);
    if (!m) return null;
    const y = m[3].length === 2 ? '20' + m[3] : m[3];
    return `${y}-${m[1].padStart(2, '0')}-${m[2].padStart(2, '0')}`;
  }
  const table = list.length ? h('table', {}, h('tbody', {}, list.map((b) => h('tr', {},
    h('td', {}, b.date), h('td', { class: 'num' }, money(b.balance)), h('td', { class: 'muted small' }, b.source || ''),
    h('td', { class: 'num' }, h('button', { class: 'icon', 'aria-label': 'Delete balance', onclick: async () => {
      try { await api('DELETE', `/api/balances/${b.id}`); await refreshMeta(); reopen(); } catch (e) { fail(e); }
    } }, '✕')))))) : h('p', { class: 'muted' }, 'No balances recorded yet.');
  const close = modal(`${a.name} · balance history`, h('div', {},
    h('div', { class: 'toolbar' }, date, amt, btn('Add', () => {
      const c = toCents(amt.value);
      if (c == null) return toast('Enter a balance.');
      add([{ date: date.value, balance: c }]);
    })),
    h('div', { class: 'scroll', style: 'max-height:260px; margin-bottom:12px' }, table),
    field('Paste history (one “date, balance” per line — handy for copying month-end balances from another app)', paste),
    h('div', { style: 'margin-top:8px' }, btn('Add pasted balances', () => {
      const entries = [];
      for (const line of paste.value.split(/\r?\n/)) {
        if (!line.trim()) continue;
        const [d, ...rest] = line.split(/\t|,(?=\s*[-$\d(])/);
        const dd = parseDate(d || ''), c = toCents(rest.join('').replace(/[()]/g, ''));
        if (!dd || c == null) return toast(`Couldn’t read: “${line}”`);
        entries.push({ date: dd, balance: c });
      }
      if (entries.length) add(entries);
    }))), [btn('Done', () => { close(); render(); })]);
}

/* ================================================================ import */

function b64(buf) {
  const bytes = new Uint8Array(buf);
  let s = '';
  for (let i = 0; i < bytes.length; i += 0x8000) s += String.fromCharCode.apply(null, bytes.subarray(i, i + 0x8000));
  return btoa(s);
}

function dropZone(input) {
  const drop = h('div', { class: 'drop', tabindex: 0, role: 'button', onclick: () => input.click(),
    onkeydown: (e) => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); input.click(); } } },
    h('b', {}, 'Drop bank files here, or click to choose'),
    h('div', { class: 'muted small' }, 'CSV, QFX or OFX from any bank, and statement PDFs from Chase, Discover and Ally. For another bank’s PDF, see “Teach it another bank’s files” below.'));
  drop.addEventListener('dragover', (e) => { e.preventDefault(); drop.classList.add('over'); });
  drop.addEventListener('dragleave', () => drop.classList.remove('over'));
  drop.addEventListener('drop', (e) => { e.preventDefault(); drop.classList.remove('over'); addFiles(e.dataTransfer.files); });
  return drop;
}

async function renderImport(params) {
  await refreshMeta();
  const input = h('input', { type: 'file', multiple: true, accept: '.csv,.ofx,.qfx,.qbo,.txt,.pdf,.qif,.zip', class: 'hidden',
    onchange: () => { addFiles(input.files); input.value = ''; } });
  const drop = dropZone(input);
  const cardsBox = h('div', { id: 'cards', style: 'margin-top:14px' });
  const historyBox = h('div', { id: 'history-box' });
  const autoBox = h('div', { id: 'auto-box' });
  const syncBox = h('div', { id: 'sf-box' });

  setView(
    h('div', { class: 'head' }, h('h1', {}, 'Import'), h('span', { class: 'spacer' })),
    !state.accounts.length && h('div', { class: 'alert' }, h('b', {}, 'Tip:'), h('span', {}, 'add your accounts first so files can be matched to them — or create one from the import screen.'),
      h('a', { href: '#/accounts' }, 'Accounts')),
    missingDaysNote(params), autoBox, syncBox, checklistEl(),
    h('h3', {}, 'Import files yourself'),
    otherAppsCard(),
    drop, input, cardsBox,
    teachHelp(false),
    h('h3', {}, 'Recent imports'), historyBox,
    importHelp());
  paintCards();
  loadHistory(historyBox);
  paintAuto(autoBox);
  paintSimplefin(syncBox);
}

// Where each account's site lives, until you paste the exact download-page link on the account.
const SITE_DEFAULTS = [[/chase/i, 'https://www.chase.com'], [/amex|american express/i, 'https://www.americanexpress.com'],
  [/ally/i, 'https://www.ally.com'], [/discover/i, 'https://www.discover.com'], [/venmo/i, 'https://venmo.com'],
  [/fidelity/i, 'https://www.fidelity.com'], [/empower/i, 'https://www.empower.com'], [/529/i, 'https://my529.org']];
const siteFor = (a) => a.download_url || (SITE_DEFAULTS.find(([rx]) => rx.test(`${a.institution || ''} ${a.name}`)) || [])[1];

// The kind of file to download next time, from the file that last imported into the account.
const FILE_KINDS = { ofx: 'Quicken (QFX)', amex: 'CSV, with extra transaction details', chase_card: 'CSV', chase_bank: 'CSV',
  ally: 'CSV', venmo: 'statement CSV', fidelity_positions: 'Positions CSV', fidelity_activity: 'Activity CSV', mapped: 'CSV', simplefin: 'nothing, it syncs by itself' };

function checklistEl() {
  const open = state.accounts.filter((a) => !a.closed);
  if (!open.length) return null;
  const ago = (d) => { const n = daysSince(d.slice(0, 10)); return n === 0 ? 'today' : n === 1 ? 'yesterday' : `${n} days ago`; };
  const rows = open.map((a) => {
    // Due when the last day it's known to be complete (or, for a balance-only account, the balance) is over a week ago,
    // the same rule as the Checklist's notes (_checklist_hint in store.py). When a file was imported doesn't matter: an old
    // one can be imported today. A file with nothing new counts as far as it reaches; "Nothing new" counts to that day.
    const old = (d) => !d || daysSince(d.slice(0, 10)) > 7;
    const due = a.track_spending ? !a.last_import || old(a.covered_through) : old(a.balance_date);
    const fed = a.track_spending && a.last_import, through = a.covered_through;
    const file = [a.last_import, a.file_checked].filter(Boolean).sort().pop();
    const byYou = fed && a.you_checked && a.you_checked.slice(0, 10) === through && through > (a.data_through || '');
    const what = fed
      ? [through ? `complete through ${shortDate(through)} (${ago(through)})` : null,
        a.data_through && through > a.data_through ? `nothing new since ${shortDate(a.data_through)}` : null,
        byYou ? 'you checked' : `file from ${ago(file)}`].filter(Boolean).join(', ')
      : a.track_spending ? 'never imported' : a.balance_date ? `balance from ${ago(a.balance_date)}` : 'no balance yet';
    const check = (method, said) => async () => {
      try { await api(method, `/api/accounts/${a.id}/nothing-new`); await refreshMeta(); render(); toast(said); } catch (e) { fail(e); }
    };
    const url = siteFor(a);
    return h('tr', {},
      h('td', {}, h('b', {}, a.name), h('div', { class: 'muted small' },
        FILE_KINDS[a.last_format] ? [h('span', { style: 'color:var(--text)' }, `Download: ${FILE_KINDS[a.last_format]}`), ' · '] : null, what)),
      h('td', {}, h('span', { class: 'badge ' + (due ? 'warn' : 'ok') }, due ? 'due' : 'up to date')),
      h('td', { class: 'num', style: 'white-space:nowrap' },
        url ? h('a', { href: url, target: '_blank', rel: 'noopener noreferrer' }, 'Open site ↗') : null,
        !a.track_spending ? btn('Update balance', updateBalancesModal, 'link') : null,
        fed && due ? btn('Nothing new', check('POST', `${a.name} is up to date.`), 'link') : null,
        byYou ? btn('Undo check', check('DELETE', `${a.name} goes by its files again.`), 'link') : null,
        btn('Set link', () => accountModal(a, () => render()), 'link')));
  });
  const dueCount = rows.filter((r) => r.querySelector('.badge.warn')).length;
  return h('details', { class: 'card', style: 'margin-bottom:14px', open: dueCount > 0 },
    h('summary', { style: 'cursor:pointer; font-weight:600' }, `Downloads · ${dueCount ? `${dueCount} due` : 'all up to date'}`),
    h('p', { class: 'muted small' }, 'An account is due when nothing says it’s complete for the last week. Open its site, download the file, and come back. With automatic import on, that’s all. If the site has nothing new to download, click “Nothing new” and it’s up to date for a week. “Set link” saves the exact download page so it’s one click next time.'),
    h('table', { class: 'small' }, h('tbody', {}, rows)));
}

async function paintAuto(box) {
  let d;
  try { d = await api('GET', '/api/inbox'); } catch (e) { return box.replaceChildren(); }
  const save = async (data) => {
    try {
      const r = await api('PUT', '/api/inbox/settings', data);
      if (r.new && r.new.length) { await refreshMeta(); return render(); }
      paintAuto(box);
    } catch (e) { fail(e); paintAuto(box); }
  };
  const toggle = h('input', { type: 'checkbox', checked: d.enabled, onchange: () => save({ enabled: toggle.checked }) });
  const folder = h('input', { value: d.folder, style: 'flex:1; min-width:240px', 'aria-label': 'Folder to watch' });
  const label = { imported: ['ok', 'imported'], review: ['warn', 'needs a look'], error: ['bad', 'couldn’t read'], dismissed: ['', 'dismissed'] };
  const items = d.items.slice(0, 8).map((i) => h('tr', {},
    h('td', { style: 'white-space:nowrap' }, h('span', { class: 'badge ' + label[i.status][0] }, label[i.status][1])),
    h('td', {}, h('div', {}, i.filename), h('div', { class: 'muted small' }, i.message)),
    h('td', { class: 'muted small', style: 'white-space:nowrap' }, (i.seen_at || '').slice(5, 16).replace('-', '/')),
    h('td', { class: 'num', style: 'white-space:nowrap' }, i.status === 'review' || i.status === 'error' ? [
      i.status === 'review' && btn('Review', () => reviewInboxFile(i), 'link'),
      btn('Dismiss', async () => { try { await api('POST', `/api/inbox/${i.id}/status`, { status: 'dismissed' }); paintAuto(box); } catch (e) { fail(e); } }, 'link'),
    ] : null)));
  box.replaceChildren(h('div', { class: 'card', style: 'margin-bottom:14px' },
    h('div', { class: 'toolbar', style: 'margin-bottom:6px' }, h('h2', { style: 'margin:0' }, 'Automatic import'), h('span', { class: 'spacer', style: 'flex:1' }),
      h('label', { class: 'check' }, toggle, 'Watch a folder for bank files')),
    h('p', { class: 'muted small', style: 'margin-top:0' }, 'Download files from your banks as usual. When you come back to Wealthwright, any file it can match to an account by its account number imports by itself. The first file from each account waits here for one click; after that, it’s automatic. Other files in the folder are ignored and never changed.'),
    d.enabled && h('div', { class: 'toolbar' }, folder, btn('Save folder', () => save({ folder: folder.value })),
      btn('Check now', async () => { await scanInbox(true); paintAuto(box); })),
    d.error ? h('div', { class: 'alert' }, d.error) : null,
    items.length ? h('table', {}, h('tbody', {}, items)) : (d.enabled ? h('p', { class: 'muted small' }, 'No bank files picked up yet.') : null)));
}

async function reviewInboxFile(item) {
  try {
    const f = await api('GET', `/api/inbox/${item.id}/file`);
    const card = { name: f.filename, content: f.content, downloaded: f.downloaded, flip: false, mapping: null, accounts: {}, account_map: {}, category_map: {},
      preview: null, selected: [], done: {}, loading: true, error: null, showMapping: false, inboxId: item.id };
    state.cards.unshift(card);
    previewCard(card);
    $('#cards') && $('#cards').scrollIntoView({ behavior: 'smooth', block: 'start' });
  } catch (e) { fail(e); }
}

function importHelp() {
  const item = (name, text) => h('li', {}, h('b', {}, name + ': '), text);
  return h('details', { class: 'help card' }, h('summary', {}, 'Where to download files from each site'),
    h('ul', {},
      item('Chase', 'open the card from Accounts (not Statements, which only has PDFs), click the download icon above the transactions, pick a date range, and choose CSV. It brings Chase’s categories, and the file name carries the card’s last 4 digits. Each card and bank account downloads separately. Chase only goes back 2 years there; for older history, download the card’s statement PDFs from Statements (7 years back) and drop them here.'),
      item('American Express', 'Statements & Activity → Download → CSV. Tick the option to include extra transaction details so Amex’s categories come along.'),
      item('Ally', 'open the account → Download transactions → Quicken (QFX). Ally’s CSV doesn’t say which account it’s from, so with checking and savings only QFX imports by itself. QFX only goes back so far; for older history, download the monthly statement PDFs from Statements & Documents and drop them here. One statement covers all your Ally accounts.'),
      item('Discover', 'open Statements and download each month’s PDF, then drop them here. They bring Discover’s categories and the balance on each closing date.'),
      item('Any other bank or credit union', 'look for Export or Download on the account history page. Choose QFX/OFX/Quicken when offered — it carries the balance and a unique ID for every transaction, which makes duplicates impossible.'),
      item('Venmo', 'on venmo.com, open Statements, pick the month, and download the CSV. It has the notes and the ending balance. Bank-side “VENMO” charges are treated as transfers so nothing is counted twice.'),
      item('Fidelity', 'on the Positions page, use the Download button. That one file updates the balance of every Fidelity account at once. For a cash management account’s transactions, download from Activity & Orders.'),
      item('Retirement, 529, loans and anything else', 'use Update balances on the Accounts page once a month. It takes about a minute.'),
      item('Moving from another budgeting app', 'see “Moving from another app?” above. Monarch, YNAB, Quicken (QIF), Mint, Copilot and Empower files are read as they are; any other CSV works once you pick its columns.')),
    h('p', { class: 'muted small' }, 'Duplicates are skipped automatically, so overlapping date ranges are fine. Every import can be undone below. For files that import by themselves, prefer QFX/OFX: it carries the account number, so it matches on its own.'));
}

/** Put a file on the page and read it. Resolves to its card once it's been read (or couldn't be). */
async function addFile(file) {
  const card = { name: file.name, content: null, downloaded: file.lastModified ? file.lastModified / 1000 : null, flip: false, mapping: null, accounts: {}, account_map: {}, category_map: {},
    preview: null, selected: [], done: {}, loading: true, error: null, showMapping: false };
  state.cards.unshift(card);
  paintCards();
  try {
    card.content = b64(await file.arrayBuffer());
    await previewCard(card);
  } catch (e) { card.error = e.message; card.loading = false; paintCards(); }
  return card;
}

function addFiles(files) { for (const file of files) addFile(file); }

function payloadOf(card, extra = {}) {
  return { filename: card.name, content: card.content, downloaded: card.downloaded, flip: card.flip, mapping: card.mapping,
    accounts: card.accounts, account_map: card.account_map, category_map: card.category_map, ...extra };
}

async function previewCard(card) {
  card.loading = true;
  paintCards();
  try {
    card.preview = await api('POST', '/api/import/preview', payloadOf(card));
    card.selected = card.preview.sections.map((s) => new Set(s.rows.filter((r) => r.status !== 'duplicate').map((r) => r.i)));
    card.error = null;
  } catch (e) { card.error = e.message; }
  card.loading = false;
  paintCards();
}

function paintCards() {
  const box = $('#cards');
  if (box) box.replaceChildren(...state.cards.map(cardEl));
}

function cardEl(card) {
  const p = card.preview;
  const hasRows = p && p.sections.some((s) => s.kind !== 'balance');
  const head = h('div', { class: 'meta' }, h('strong', {}, card.name),
    p && h('span', { class: 'badge' }, p.format_label), p && p.saved && h('span', { class: 'badge ok' }, 'remembered columns'),
    card.loading && h('span', { class: 'muted small' }, 'Reading…'),
    h('span', { style: 'flex:1' }),
    p && p.format === 'mapped' && !p.needs_mapping && btn(card.showMapping ? 'Hide columns' : 'Change columns', () => { card.showMapping = !card.showMapping; paintCards(); }, 'link'),
    hasRows && h('label', { class: 'check small', title: 'Use this if purchases show up as money in' },
      h('input', { type: 'checkbox', checked: card.flip, onchange: (e) => { card.flip = e.target.checked; previewCard(card); } }), 'Flip signs'),
    h('button', { class: 'icon', 'aria-label': 'Remove file', onclick: () => { state.cards = state.cards.filter((c) => c !== card); paintCards(); } }, '✕'));
  const kids = [head];
  if (card.error) kids.push(h('div', { class: 'alert' }, h('b', {}, 'Couldn’t read this file.'), h('span', {}, card.error)));
  if (p) {
    for (const w of p.warnings || []) kids.push(h('div', { class: 'muted small', style: 'margin-bottom:6px' }, w));
    if (p.unknown || p.unsure || p.needs_mapping) {
      kids.push(h('div', { class: 'alert' }, h('span', {}, p.needs_mapping ? 'Match the columns below, or if the file is unusual, let an AI work it out from a copy with everything private hidden.'
        : 'An AI can teach the app to read this bank’s files, from a copy with everything private hidden.'),
        h('span', { style: 'margin-left:auto' }, btn(p.unsure ? 'Fix it with AI' : 'Teach it this bank', () => teachModal(card)))));
    }
    if (p.needs_mapping || card.showMapping) kids.push(mappingEl(card));
    for (const s of p.sections) kids.push(sectionEl(card, s));
    if (!p.needs_mapping && !p.unknown && !p.sections.length && !card.error) kids.push(h('p', { class: 'muted' }, 'No transactions found in this file.'));
  }
  return h('div', { class: 'card import-card' }, kids);
}

function mappingEl(card) {
  const p = card.preview;
  const m = { ...(p.mapping || {}) };
  const headers = p.headers.filter((x) => x.key);
  const fields = [['date', 'Date *'], ['description', 'Description *'], ['amount', 'Amount (one column, signed)'],
    ['debit', 'Or: money-out column'], ['credit', 'Or: money-in column'], ['category', 'Category (optional)'],
    ['account', 'Account name (optional, for files with several accounts)'], ['notes', 'Notes (optional)']];
  const sels = fields.map(([k, label]) => {
    const s = h('select', {}, h('option', { value: '' }, '—'), headers.map((x) => h('option', { value: x.key }, x.label)));
    s.value = m[k] || '';
    s.addEventListener('change', () => { if (s.value) m[k] = s.value; else delete m[k]; });
    return field(label, s);
  });
  return h('div', {},
    h('p', { style: 'margin:4px 0' }, 'Tell Wealthwright which column is which. It remembers this for the next file with the same columns.'),
    h('div', { class: 'mapping' }, sels),
    p.sample && p.sample.length ? h('div', { class: 'table-wrap scroll', style: 'max-height:180px; margin-bottom:10px' }, h('table', { class: 'small' },
      h('thead', {}, h('tr', {}, p.headers.map((x) => h('th', {}, x.label)))),
      h('tbody', {}, p.sample.map((r) => h('tr', {}, p.headers.map((_, i) => h('td', {}, r[i] ?? ''))))))) : null,
    btn('Preview with these columns', () => { card.mapping = m; card.showMapping = false; previewCard(card); }, 'primary'));
}

/** The Transactions page, showing only what one import added. */
function importLink(id, label) {
  return '#/transactions?' + new URLSearchParams({ import_id: String(id), import_label: label || '' });
}

function sectionEl(card, s) {
  const done = card.done[s.index];
  if (done) {
    const imp = card.doneImport && card.doneImport[s.index];
    return h('div', { class: 'alert', style: 'background:var(--accent-soft)' }, h('b', {}, '✓'), h('span', {}, done),
      imp ? h('a', { href: importLink(imp.id, imp.label) }, 'See what came in') : null,
      h('a', { href: '#/transactions?category_id=none' }, 'Review uncategorized'));
  }
  const multi = Object.keys(s.account_names || {}).length > 0;
  const acctSel = accountSelect(s.account_id || '', (v) => {
    if (v === '__new') {
      acctSel.value = s.account_id || '';
      const guess = card.preview.format === 'venmo' ? { name: 'Venmo', type: 'venmo' }
        : { name: s.label === 'Transactions' ? '' : s.label, external_id: s.account_ref || '' };
      return accountModal(null, (id) => { card.accounts[s.index] = id; previewCard(card); }, guess);
    }
    card.accounts[s.index] = v ? Number(v) : null;
    previewCard(card);
  }, { blank: 'Choose account…', allowNew: true });
  const sel = card.selected[s.index] || new Set();
  const counts = s.counts || {};
  const balanceLine = s.balance && h('span', { class: 'small' }, `Balance ${money(s.balance.amount)} on ${shortDate(s.balance.date)}`);

  const meta = h('div', { class: 'meta' }, h('b', {}, s.label), s.account_ref && h('span', { class: 'muted small' }, `acct …${String(s.account_ref).slice(-4)}`),
    !multi && acctSel, balanceLine,
    !s.account_id && !multi && h('span', { class: 'badge warn' }, 'choose an account'));

  if (s.kind === 'balance') {
    return h('div', { style: 'padding:8px 0; border-top:1px solid var(--line)' }, meta,
      btn('Save balance', () => commitSection(card, s), 'primary'));
  }

  const kids = [meta];
  if (multi) {
    kids.push(h('p', { class: 'small', style: 'margin:4px 0' }, 'This file has several accounts. Match each one:'),
      h('table', { class: 'small', style: 'max-width:640px; margin-bottom:10px' }, h('tbody', {}, Object.entries(s.account_names).map(([name, target]) => {
        const sel2 = h('select', {}, h('option', { value: 'new' }, `Create new account “${name}”`), state.accounts.map((a) => h('option', { value: String(a.id) }, a.name)));
        sel2.value = String(target);
        sel2.addEventListener('change', () => { card.account_map[name] = sel2.value; previewCard(card); });
        return h('tr', {}, h('td', {}, name), h('td', {}, '→'), h('td', {}, sel2));
      }))));
  }
  if (s.category_names && Object.keys(s.category_names).length) kids.push(categoryMapEl(card, s));
  else if (s.new_categories && s.new_categories.length) {
    kids.push(h('p', { class: 'small muted', style: 'margin:4px 0' }, `New categories will be created: ${s.new_categories.join(', ')}. You can merge them into Wealthwright’s categories later on the Rules & categories page.`));
  }
  if (s.statement) {
    kids.push(h('p', { class: 'small muted', style: 'margin:4px 0' }, `The statement’s balances (${shortDate(s.statement.start)} to ${shortDate(s.statement.end)}) are kept too, to check this account against on the Accounts page.`));
  }
  kids.push(h('div', { class: 'toolbar small' },
    h('span', { class: 'badge ok' }, `${counts.new || 0} new`),
    counts.duplicate ? h('span', { class: 'badge' }, `${counts.duplicate} already imported`) : null,
    counts.possible ? h('span', { class: 'badge warn', title: 'Same amount within 3 days of an existing transaction, but a different description' }, `${counts.possible} possible duplicates`) : null));

  const shown = s.rows.slice(0, 400);
  const all = h('input', { type: 'checkbox', 'aria-label': 'Select all', checked: sel.size === s.rows.length, onchange: () => {
    s.rows.forEach((r) => (all.checked ? sel.add(r.i) : sel.delete(r.i)));
    paintCards();
  } });
  // A function, not shared nodes: a DOM node can only sit in one row.
  const statusBadge = (r) => (r.status === 'duplicate' ? h('span', { class: 'badge', title: r.twin ? 'The same charge is already in from another kind of file' : null }, 'already imported')
    : r.status === 'possible' ? h('span', { class: 'badge warn' }, 'possible duplicate') : null);
  kids.push(h('div', { class: 'table-wrap scroll' }, h('table', {},
    h('thead', {}, h('tr', {}, h('th', {}, all), h('th', {}, 'Date'), h('th', {}, 'Description'), multi && h('th', {}, 'Account'),
      h('th', {}, 'Category'), h('th', { class: 'num' }, 'Amount'), h('th', {}))),
    h('tbody', {}, shown.map((r) => {
      const cb = h('input', { type: 'checkbox', checked: sel.has(r.i), 'aria-label': 'Include', onchange: () => { cb.checked ? sel.add(r.i) : sel.delete(r.i); paintButton(); } });
      return h('tr', { class: r.status === 'duplicate' ? 'dim' : '' }, h('td', {}, cb), h('td', { class: 'small' }, shortDate(r.date)),
        h('td', {}, r.payee, r.payee !== r.description ? h('div', { class: 'txn-sub', style: 'padding:0' }, r.description) : null),
        multi && h('td', { class: 'small muted' }, r.account_name),
        h('td', { class: 'small' + (r.category ? '' : ' muted') }, r.category || '—',
          r.paired ? h('span', { class: 'badge ok', style: 'margin-left:6px', title: 'Matches a transfer already in another account' }, 'paired transfer') : null,
          r.hidden ? h('span', { class: 'badge', style: 'margin-left:6px' }, 'hidden by rule') : null),
        h('td', { class: 'num' }, amountEl(r.amount)),
        h('td', {}, statusBadge(r)));
    })))));
  if (s.rows.length > shown.length) kids.push(h('p', { class: 'muted small' }, `Showing the first ${shown.length} of ${s.rows.length}. The rest are included unless already imported.`));
  const go = h('button', { class: 'primary', onclick: () => commitSection(card, s) });
  function paintButton() {
    const n = sel.size;
    const nothing = !n && !s.balance && !multi && s.account_id && s.rows.length && s.rows.every((r) => r.status === 'duplicate');
    go.textContent = nothing ? 'Nothing new: mark as checked'
      : `Import ${n} transaction${n === 1 ? '' : 's'}` + (s.balance && s.account_id ? ' and the balance' : '');
    go.disabled = !nothing && ((!n && !(s.balance && s.account_id)) || (!multi && !s.account_id));
  }
  paintButton();
  kids.push(h('div', { style: 'margin-top:10px' }, go));
  return h('div', { style: 'padding-top:8px; border-top:1px solid var(--line)' }, kids);
}

async function commitSection(card, s) {
  if (!s.account_id && !Object.keys(s.account_names || {}).length) return toast('Choose which account this belongs to.');
  try {
    const r = await api('POST', '/api/import/commit', payloadOf(card, { section: s.index, selected: [...(card.selected[s.index] || [])] }));
    const acct = acctById(s.account_id);
    const parts = [];
    const had = (s.counts && s.counts.duplicate) || 0;
    if (r.added) parts.push(`Imported ${r.added} transaction${r.added === 1 ? '' : 's'}` + (acct ? ` into ${acct.name}` : '') + '.');
    else parts.push(had ? `Nothing new: all ${had} transaction${had === 1 ? ' was' : 's were'} already in Wealthwright.` : 'No transactions imported.');
    if (r.added && had) parts.push(`${had} ${had === 1 ? 'was' : 'were'} already in Wealthwright.`);
    if (r.balance) parts.push(`Saved a balance of ${money(r.balance.amount)}` + (acct ? ` for ${acct.name}` : '') + ` on ${shortDate(r.balance.date)}.`);
    if (r.created_accounts.length) parts.push(`New accounts: ${r.created_accounts.join(', ')}.`);
    if (r.created_categories.length) parts.push(`New categories: ${r.created_categories.join(', ')}.`);
    if (r.statement) parts.push('The statement’s balances were saved for checking on Accounts.');
    card.done[s.index] = parts.join(' ');
    card.doneImport = card.doneImport || {};
    card.doneImport[s.index] = r.import_id ? { id: r.import_id, label: card.name || card.filename || 'this file' } : null;
    if (card.inboxId && Object.keys(card.done).length === card.preview.sections.length) {
      await api('POST', `/api/inbox/${card.inboxId}/status`, { status: 'imported' }).catch(() => {});
      const ab = $('#auto-box');
      if (ab) paintAuto(ab);
    }
    await refreshMeta();
    paintCards();
    const hb = $('#history-box');
    if (hb) loadHistory(hb);
  } catch (e) { fail(e); }
}

async function loadHistory(box) {
  let list;
  try { list = await api('GET', '/api/imports'); } catch (e) { return fail(e); }
  box.replaceChildren(list.length ? h('div', { class: 'table-wrap', id: 'import-history' }, h('table', {},
    h('thead', {}, h('tr', {}, h('th', {}, 'When'), h('th', {}, 'File'), h('th', {}, 'Account'), h('th', { class: 'num' }, 'Transactions'), h('th', {}))),
    h('tbody', {}, list.map((i) => h('tr', {},
      h('td', { class: 'small' }, (i.imported_at || '').replace('T', ' ').slice(0, 16)),
      h('td', {}, i.filename), h('td', { class: 'muted' }, i.account_name || '—'),
      h('td', { class: 'num' }, i.remaining ? h('a', { href: importLink(i.id, i.filename), title: 'See the transactions this import added' },
        i.remaining === i.added ? String(i.added) : `${i.remaining} of ${i.added}`) : (i.added ? `0 of ${i.added}` : '0')),
      h('td', { class: 'num' }, i.remaining ? h('button', { class: 'link', onclick: async () => {
        if (!confirm(`Remove the ${i.remaining} transactions imported from ${i.filename}? Any edits you made to them are lost.`)) return;
        try { const r = await api('DELETE', `/api/imports/${i.id}`); toast(`Removed ${r.removed} transactions.`); await refreshMeta(); loadHistory(box); } catch (e) { fail(e); }
      } }, 'Undo') : h('span', { class: 'muted small' }, 'undone'))))))) : h('p', { class: 'muted' }, 'No imports yet.'));
}

/* ================================================================ rules & categories */

const KINDS = [['expense', 'Spending'], ['income', 'Income'], ['transfer', 'Transfer (not spending)'], ['reimburse', 'Reimbursable (owed to you)']];

/** Backups: the daily copies here, and a second set in a folder the person picks. */
function backupsEl(look) {
  const el = h('div', { id: 'backups' }, h('p', {}, 'Daily backups: ', h('code', {}, state.backupDir)));
  const paint = (st) => {
    const where = h('input', { value: st.folder, placeholder: 'e.g. D:\\Backups', 'aria-label': 'Second backup folder', style: 'flex:1; min-width:260px' });
    const save = async (folder) => {
      try { const r = await api('PUT', '/api/backups', { folder }); state.backupProblem = ''; paint(r); toast(folder ? 'Saved, and backed up there.' : 'Turned off. The copies already there stay.'); } catch (e) { fail(e); }
    };
    const offers = st.folder ? [] : st.suggestions.map((s) => btn(`Use my ${s.name}`, () => save(s.folder), 'primary'));
    el.replaceChildren(
      h('p', {}, 'Backups: every day while it’s open, and before a new version first opens your data. The last 30 days are kept in ', h('code', {}, st.here), '.'),
      h('p', { style: 'margin-bottom:6px' }, h('b', {}, 'Second copy somewhere else. '),
        st.folder ? `Last saved there ${st.folder_last ? reviewStamp(st.folder_last) : 'never'}. It’s refreshed every half hour while something changes, and when you quit.`
          : 'If this computer breaks, backups on it go too. Pick a personal cloud folder or another drive.'),
      ...(st.problem ? [h('p', { class: 'neg small', style: 'margin:0 0 6px' }, st.problem)] : []),
      h('div', { class: 'toolbar' }, ...offers, where, btn('Save', () => save(where.value)),
        st.folder ? btn('Back up now', async () => { try { const r = await api('POST', '/api/backups'); state.backupProblem = ''; paint(r); toast('Backed up.'); } catch (e) { fail(e); } }) : null,
        st.folder ? btn('Turn off', () => save(''), 'link') : null),
      h('p', { class: 'muted small', style: 'margin:6px 0 12px' }, 'Backups hold all your transactions and aren’t locked with a password, so use a folder only you can open. Saved sign-ins aren’t in them.'));
  };
  api('GET', '/api/backups').then((st) => { paint(st); if (look) el.scrollIntoView({ block: 'center' }); }).catch(() => {});
  return el;
}

async function renderRules() {
  await refreshMeta();
  const rules = await api('GET', '/api/rules');
  const tree = catTree();
  const save = async (c, data, rerender = false) => {
    try {
      await api('PUT', `/api/categories/${c.id}`, data);
      await refreshMeta();
      if (rerender) renderRules();
    } catch (e) { fail(e); renderRules(); }
  };
  const budgetInput = (c) => {
    if (c.seasonal || c.fund) return h('a', { href: '#/budget', class: 'small', title: 'Change it on the Budget page (budget type button).' }, c.fund ? 'Savings bucket' : 'Seasonal');
    const input = h('input', { class: 'cell money', inputmode: 'decimal', value: c.budget ? dollars(c.budget) : '', placeholder: '—', 'aria-label': `Monthly budget for ${c.name}`,
      onchange: () => { const v = toCents(input.value); save(c, { budget: v && v > 0 ? v : '' }); } });
    return input;
  };
  const nameInput = (c) => {
    const input = h('input', { class: 'cell', value: c.name, 'aria-label': 'Name', onchange: () => save(c, { name: input.value }, true) });
    return input;
  };
  const delBtn = (c) => h('button', { class: 'icon', 'aria-label': `Delete ${c.name}`, title: 'Delete', onclick: () => deleteCategoryModal(c) }, '✕');
  // Savings: money put away rather than spent. Dashboard, Budget and Trends each get a switch to leave these out.
  const savingsBox = (c, parent) => {
    if (c.kind !== 'expense') return '';
    if (parent && parent.savings) return h('input', { type: 'checkbox', checked: true, disabled: true, title: `${parent.name} is savings, so its sub-categories are too`, 'aria-label': `${c.name} is savings` });
    const cb = h('input', { type: 'checkbox', checked: !!c.savings, 'aria-label': `${c.name} is savings`, title: 'Savings: shown as its own line on Reports (Month by month), and Budget can leave it out',
      onchange: () => save(c, { savings: cb.checked }, true) });
    return cb;
  };

  const catRows = [];
  for (const t of tree) {
    const kind = h('select', { class: 'cell', 'aria-label': 'Type' }, KINDS.map(([k, l]) => h('option', { value: k }, l)));
    kind.value = t.kind;
    kind.addEventListener('change', () => save(t, { kind: kind.value }, true));
    catRows.push(h('tr', { class: 'cat-top' }, h('td', {}, nameInput(t)), h('td', {}, kind), h('td', { class: 'num' }, budgetInput(t)),
      h('td', { style: 'text-align:center' }, savingsBox(t)),
      h('td', { class: 'num', style: 'white-space:nowrap' }, btn('+ Sub-category', () => subCategoryModal(t), 'link'), delBtn(t))));
    for (const k of t.kids) {
      const move = h('select', { class: 'cell', 'aria-label': `Move ${k.name} under` },
        h('option', { value: '' }, 'Make it top-level'), tree.map((p) => h('option', { value: String(p.id) }, `Under ${p.name}`)));
      move.value = String(k.parent_id);
      move.addEventListener('change', () => save(k, { parent_id: move.value ? Number(move.value) : null }, true));
      catRows.push(h('tr', { class: 'cat-sub' }, h('td', {}, nameInput(k)), h('td', {}, move), h('td', { class: 'num' }, budgetInput(k)),
        h('td', { style: 'text-align:center' }, savingsBox(k, t)),
        h('td', { class: 'num' }, delBtn(k))));
    }
  }
  const newName = h('input', { placeholder: 'New category name' });
  const newParent = h('select', { 'aria-label': 'Put it under' }, h('option', { value: '' }, 'Top-level'), tree.map((p) => h('option', { value: String(p.id) }, `Under ${p.name}`)));
  const newKind = h('select', { 'aria-label': 'Type' }, KINDS.map(([k, l]) => h('option', { value: k }, l)));
  newParent.addEventListener('change', () => { newKind.disabled = !!newParent.value; });

  const ruleRows = rules.map((r) => h('tr', {},
    h('td', {}, r.match_text.split(', ').map((m) => h('code', { style: 'margin-right:4px' }, m)), ruleAmountText(r) && h('span', { class: 'muted small' }, ruleAmountText(r))),
    h('td', {}, r.uncategorize ? h('i', {}, 'Leave uncategorized') : r.category_id ? catLabel(catById(r.category_id)) : h('span', { class: 'muted' }, '—')),
    h('td', { class: 'muted' }, r.account_name || 'any'),
    h('td', {}, [r.rename_to && `rename to “${r.rename_to}”`, r.hide && 'hide'].filter(Boolean).join(' · ') || h('span', { class: 'muted' }, '—')),
    h('td', { class: 'num', style: 'white-space:nowrap' }, btn('Edit', () => ruleModal(r, renderRules), 'link'),
      h('button', { class: 'icon', 'aria-label': 'Delete rule', onclick: async () => {
        try { await api('DELETE', `/api/rules/${r.id}`); renderRules(); } catch (e) { fail(e); }
      } }, '✕'))));

  setView(
    h('div', { class: 'head' }, h('h1', {}, 'Rules & categories')),
    h('h3', {}, 'Categories'),
    h('div', { class: 'toolbar' }, newName, newParent, newKind, btn('Add category', async () => {
      try {
        await api('POST', '/api/categories', { name: newName.value, parent_id: newParent.value ? Number(newParent.value) : null, kind: newKind.value });
        renderRules();
      } catch (e) { fail(e); }
    })),
    h('div', { class: 'table-wrap' }, h('table', {},
      h('thead', {}, h('tr', {}, h('th', {}, 'Name'), h('th', {}, 'Type / where'), h('th', { class: 'num' }, 'Monthly budget'),
        h('th', { style: 'text-align:center', title: 'Savings categories are their own line on Reports (Month by month), and Budget has a switch to leave them out' }, 'Savings'), h('th', {}))),
      h('tbody', {}, catRows))),
    h('p', { class: 'muted small' }, 'Sub-categories take their parent’s type. Transfer and Reimbursable categories never count as spending or income, so you can add your own (say, “Credit card payment” or “Savings transfer”) as type Transfer.'),
    h('details', { class: 'rules-box', open: state.rulesOpen || null, ontoggle: (e) => { state.rulesOpen = e.target.open; } },
      h('summary', {}, h('span', { class: 'chev', 'aria-hidden': 'true' }, '▸'), h('h3', {}, 'Rules', h('span', { class: 'muted' }, ` ${rules.length}`)),
        h('span', { class: 'muted small' }, 'what sorts imported transactions into categories'),
        h('span', { class: 'spacer' }), h('span', { class: 'rules-toggle' })),
    h('div', { class: 'toolbar' }, btn('+ Add rule', () => ruleModal({}, renderRules), 'primary'),
      btn('Run rules on uncategorized', async () => {
        try { const r = await api('POST', '/api/rules/apply'); toast(`Categorized ${r.applied} transaction${r.applied === 1 ? '' : 's'}.`); } catch (e) { fail(e); }
      }),
      h('span', { class: 'muted small' }, 'Rules run on every import. Quickest way to make one: categorize a transaction, then click “Always do this”.')),
    h('div', { class: 'table-wrap' }, h('table', {},
      h('thead', {}, h('tr', {}, h('th', {}, 'Description contains'), h('th', {}, 'Category'), h('th', {}, 'Account'), h('th', {}, 'Also'), h('th', {}))),
      h('tbody', {}, ruleRows.length ? ruleRows : h('tr', {}, h('td', { colspan: 5, class: 'muted' }, 'No rules yet.')))))),
    h('p', { class: 'muted small' }, 'The emailed report is on ', h('a', { href: '#/reports?tab=email' }, 'Reports → Emailed report'),
      '; backups, export, the theme and updates are on ', h('a', { href: '#/settings' }, 'Settings'), '.'));
}

/** Settings: where the data is, backups, export, the theme, the setup guide, and updates. */
async function renderSettings(params) {
  await refreshMeta();
  let theme = '';
  try { theme = localStorage.getItem('wealthwright-theme') || ''; } catch { /* ignore */ }
  const themeSel = h('select', {}, h('option', { value: '' }, 'Match system'), h('option', { value: 'light' }, 'Light'), h('option', { value: 'dark' }, 'Dark'));
  themeSel.value = theme;
  themeSel.addEventListener('change', () => {
    try { themeSel.value ? localStorage.setItem('wealthwright-theme', themeSel.value) : localStorage.removeItem('wealthwright-theme'); } catch { /* ignore */ }
    if (themeSel.value) document.documentElement.dataset.theme = themeSel.value; else delete document.documentElement.dataset.theme;
  });
  setView(
    h('div', { class: 'head' }, h('h1', {}, 'Settings')),
    h('h3', {}, 'Your data'),
    h('div', { class: 'card' },
      h('p', { style: 'margin-top:0' }, 'Database file: ', h('code', {}, state.dbPath)),
      backupsEl(params && params.get && params.get('show') === 'backups'),
      h('div', { class: 'toolbar' }, h('a', { class: 'btn', href: '/api/export/transactions.csv' }, 'Export all transactions (CSV)'),
        h('a', { class: 'btn', href: '#/setup' }, 'Open the setup guide'))),
    h('h3', {}, 'Looks'),
    h('div', { class: 'card' }, field('Theme', themeSel)),
    h('h3', {}, 'Updates'),
    updatesCard());
}

/** Settings → Updates: what's newest, and the two switches. */
function updatesCard() {
  const card = h('div', { class: 'card' });
  if (state.demo || state.practice) return h('div', { class: 'card muted' }, 'This copy doesn’t look for new versions.');
  const paint = (u) => {
    const look = h('input', { type: 'checkbox', checked: u.check });
    const auto = h('input', { type: 'checkbox', checked: u.auto, disabled: !u.check });
    const save = async () => {
      try { paint(await api('PUT', '/api/updates', { check: look.checked, auto: auto.checked })); } catch (e) { fail(e); }
    };
    look.onchange = save;
    auto.onchange = save;
    const when = u.checked ? `Last looked ${new Date(u.checked * 1000).toLocaleString()}.` : 'It hasn’t looked yet.';
    card.replaceChildren(
      h('p', { style: 'margin-top:0' }, u.version
        ? [`Version ${u.version} is out (you have ${u.current}). `, u.can_install ? btn('Update now', updateNow, 'link')
          : h('a', { href: u.page, target: '_blank', rel: 'noopener' }, 'Get it')]
        : `You have the newest version, ${u.current}. ${when}`),
      u.problem && h('p', { class: 'alert' }, u.problem),
      h('div', {}, h('label', { class: 'check' }, look, 'Look for new versions once a day')),
      u.can_install && h('div', { style: 'margin-top:6px' }, h('label', { class: 'check' }, auto, 'Install them by themselves when you quit or open Wealthwright')),
      h('p', { class: 'muted small' }, 'Looking asks GitHub, where Wealthwright is published, for the newest version number. GitHub sees your IP address, never anything about your money. Installers are checked against what GitHub lists for them before they run.',
        u.can_install ? '' : ' This copy runs from the source code, so get new versions yourself.'),
      h('div', { class: 'toolbar' }, btn('What’s new in this version', () => showWhatsNew(true)), btn('Look now', async (e) => {
        e.target.disabled = true;
        try { paint(await api('POST', '/api/updates/look', {})); await refreshMeta(); } catch (err) { fail(err); e.target.disabled = false; }
      })));
  };
  api('GET', '/api/updates').then(paint, fail);
  return card;
}

function subCategoryModal(parent) {
  const name = h('input', { placeholder: 'e.g. Costco' });
  const budget = h('input', { inputmode: 'decimal', placeholder: 'Optional' });
  const close = modal(`New sub-category under ${parent.name}`, h('div', { class: 'form' }, field('Name', name), field('Monthly budget', budget)), [
    btn('Cancel', () => close()),
    btn('Add', async () => {
      const c = toCents(budget.value);
      try {
        await api('POST', '/api/categories', { name: name.value, parent_id: parent.id, budget: c && c > 0 ? c : '' });
        close();
        renderRules();
      } catch (e) { fail(e); }
    }, 'primary')]);
  name.focus();
}

function deleteCategoryModal(c) {
  const kids = state.categories.filter((k) => k.parent_id === c.id);
  if (kids.length) return toast(`Move or delete ${c.name}’s sub-categories first (${kids.map((k) => k.name).join(', ')}).`, { error: true });
  const move = categorySelect('', null, { blank: 'Leave them uncategorized', exclude: c.id });
  const close = modal(`Delete “${c.name}”?`, h('div', {},
    h('p', { style: 'margin-top:0' }, 'Transactions, splits and rules in this category will move to:'), move,
    h('p', { class: 'muted small' }, 'Use this to merge two categories, too.')), [
    btn('Cancel', () => close()),
    h('button', { class: 'primary', onclick: async () => {
      try {
        await api('DELETE', `/api/categories/${c.id}` + (move.value ? `?move_to=${move.value}` : ''));
        close(); await refreshMeta(); renderRules();
      } catch (e) { fail(e); }
    } }, 'Delete category')]);
}
