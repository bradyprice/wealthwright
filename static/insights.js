'use strict';
/* Recurring (with the cash-flow forecast), Review, Reports, statement checks on Accounts, tags, and moving from
   another app on Import. Loaded after extras.js and before app.js, whose helpers (h, api, modal, money...) it uses
   when its functions run. The numbers come from insights.py. */

const SVG_NS = 'http://www.w3.org/2000/svg';
function svgEl(tag, attrs = {}, ...kids) {
  const el = document.createElementNS(SVG_NS, tag);
  for (const [k, v] of Object.entries(attrs)) if (v != null) el.setAttribute(k, v);
  for (const kid of kids.flat(Infinity)) if (kid != null && kid !== false) el.append(kid instanceof Node ? kid : document.createTextNode(String(kid)));
  return el;
}
const dayOf = (iso) => new Date(iso + 'T12:00:00');
const isoOf = (d) => `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`;
const addDays = (iso, n) => { const d = dayOf(iso); d.setDate(d.getDate() + n); return isoOf(d); };
const dayLabel = (iso) => { const d = dayOf(iso); return `${MONTHS[d.getMonth()]} ${d.getDate()}`; };
const fullDay = (iso) => { const d = dayOf(iso); return `${MONTHS[d.getMonth()]} ${d.getDate()}, ${d.getFullYear()}`; };
const daysBetween = (a, b) => Math.round((dayOf(b) - dayOf(a)) / 864e5);
const plural = (n, word, many = word + 's') => `${n} ${n === 1 ? word : many}`;

/** Put kids in el, lists and all (replaceChildren doesn't flatten). */
function fill(el, ...kids) {
  el.replaceChildren(...kids.flat(Infinity).filter((k) => k != null && k !== false));
}

/** Run fn now and whenever el changes size, until el leaves the page. */
function onResize(el, fn) {
  let w = 0;
  const ob = new ResizeObserver(() => {
    if (!el.isConnected) { ob.disconnect(); return; }
    if (el.clientWidth !== w) { w = el.clientWidth; fn(); }
  });
  ob.observe(el);
}

/** A row of figures: [[label, value, sub, cls]]. */
function tiles(list) {
  return h('div', { class: 'tiles' }, list.filter(Boolean).map(([k, v, s, cls]) =>
    h('div', { class: 'tile' + (cls ? ' ' + cls : '') }, h('div', { class: 'k' }, k), h('div', { class: 'v' }, v), s ? h('div', { class: 's' }, s) : null)));
}

/* ================================================================ tags */

async function loadTags(force = false) {
  if (!state.tagList || force) {
    try { state.tagList = (await api('GET', '/api/tags')).tags; } catch { state.tagList = []; }
  }
  return state.tagList;
}

function tagChip(name, onRemove, onClick) {
  return h('span', { class: 'tag' + (onClick ? ' click' : ''), onclick: onClick || null, title: onClick ? `Only ${name}` : null }, name,
    onRemove ? h('button', { type: 'button', 'aria-label': `Remove ${name}`, onclick: (e) => { e.stopPropagation(); onRemove(); } }, '×') : null);
}

/** Tags in a box: type one and press Enter, or pick a suggestion. get() returns the list. */
function tagEditor(initial = []) {
  const tags = [...initial];
  const input = h('input', { 'aria-label': 'Add a tag', autocomplete: 'off' });
  const box = h('div', { class: 'tagbox', onclick: () => input.focus() });
  const sugs = h('div', { class: 'sugs' });
  const has = (n) => tags.some((t) => t.toLowerCase() === n.toLowerCase());
  function add(name) {
    name = name.replace(/[\s,]+/g, ' ').trim().slice(0, 40);
    if (name && !has(name)) tags.push(name);
    input.value = '';
    paint();
    input.focus();
  }
  function paint() {
    const typing = document.activeElement === input;
    box.replaceChildren(...tags.map((t) => tagChip(t, () => { tags.splice(tags.indexOf(t), 1); paint(); })), input);
    if (typing) input.focus();  // redrawing takes it off the page for a moment
    input.placeholder = tags.length ? 'Add another' : 'Type a tag and press Enter';
    const q = input.value.trim().toLowerCase();
    sugs.replaceChildren(...(state.tagList || []).map((t) => t.name).filter((n) => !has(n) && (!q || n.toLowerCase().includes(q))).slice(0, 8)
      .map((n) => h('button', { type: 'button', onclick: () => add(n) }, '+ ' + n)));
  }
  input.addEventListener('keydown', (e) => {
    if ((e.key === 'Enter' || e.key === ',') && input.value.trim()) { e.preventDefault(); add(input.value); }
    else if (e.key === 'Backspace' && !input.value && tags.length) { tags.pop(); paint(); }
  });
  input.addEventListener('input', () => {
    const q = input.value.trim().toLowerCase();
    [...sugs.children].forEach((b) => { b.hidden = q && !b.textContent.toLowerCase().includes(q); });
  });
  loadTags().then(paint);
  paint();
  return { el: h('div', {}, box, sugs), get: () => { if (input.value.trim()) add(input.value); return [...tags]; } };
}

/** The tags on a split's lines, as [name, cents]: how much of the transaction each covers. A tag the whole transaction
 *  has too is left out, since that already covers it. */
function partTags(t) {
  const whole = new Set((t.tags || []).map((g) => g.toLowerCase())), by = new Map();
  for (const s of t.splits || []) for (const g of s.tags || []) if (!whole.has(g.toLowerCase())) by.set(g, (by.get(g) || 0) + s.amount);
  return [...by];
}

/** The tag filter on Transactions: every tag in use, one click to show only it. */
function tagFilterRow(current, onPick) {
  const row = h('div', { class: 'chips', role: 'group', 'aria-label': 'Filter by tag' });
  loadTags(true).then((list) => {
    if (!list.length) { row.remove(); return; }
    fill(row, h('span', { class: 'muted small' }, 'Tags'),
      h('button', { class: current ? '' : 'on', 'aria-pressed': String(!current), onclick: () => onPick('') }, 'All'),
      list.map((t) => h('button', { class: current.toLowerCase() === t.name.toLowerCase() ? 'on' : '', 'aria-pressed': String(current.toLowerCase() === t.name.toLowerCase()),
        onclick: () => onPick(current.toLowerCase() === t.name.toLowerCase() ? '' : t.name) }, t.name, h('span', { class: 'n' }, String(t.count)))));
  });
  return row;
}

/* ================================================================ recurring */

const CADENCE_CHOICES = [['week', 'Every week'], ['2weeks', 'Every 2 weeks'], ['semimonth', 'Twice a month'], ['month', 'Monthly'],
  ['quarter', 'Every 3 months'], ['half', 'Twice a year'], ['year', 'Yearly']];

/** The marker on a transaction that's already recurring: how often, and a click changes it. */
function recurringChip(t, onDone) {
  const r = t.recurring;
  return h('button', { class: 'rec', title: (r.expected ? 'You said charges from here are expected, so Review doesn’t flag them.'
    : `Already recurring${r.next ? `, next expected ${fullDay(r.next)}` : ''}.`) + ' Click to change it.',
  'aria-label': `Recurring: ${r.how}. Change it`, onclick: () => repeatsModal(t, onDone) }, `↻ ${r.how}`);
}

/** "Repeats…" on a transaction: say it's recurring and how often, when Wealthwright didn't spot it; or change or undo that. */
function repeatsModal(t, onDone) {
  const r = t.recurring;
  const sel = h('select', {}, r && r.expected ? h('option', { value: '' }, 'No set schedule') : null,
    CADENCE_CHOICES.map(([v, l]) => h('option', { value: v }, l)));
  sel.value = r ? r.cadence || '' : 'month';
  const act = async (fn, msg, opts) => {
    try {
      await fn();
      close();
      toast(msg, opts);
      await refreshReviewBadge();
      onDone && onDone();
    } catch (e) { fail(e); }
  };
  const close = modal(r ? 'Recurring' : 'Repeats', h('div', {},
    h('p', { style: 'margin-top:0' }, h('b', {}, t.payee), h('span', { class: 'muted' }, ` · ${shortDate(t.date)} · `), amountEl(t.amount)),
    r ? h('p', {}, r.expected ? 'Already marked as recurring with no set schedule, so Review doesn’t flag it.' : 'Already recurring, so there’s nothing to do unless this is wrong.') : null,
    field('How often it comes', sel),
    h('p', { class: 'muted small', style: 'margin-bottom:0' }, `Every ${t.payee} ${t.amount < 0 ? 'charge' : 'payment'} in ${t.account_name || 'this account'} counts as one recurring item, on the Recurring page and in the forecast.`)), [
    r ? h('button', { class: 'left', onclick: () => act(
      () => (r.expected ? api('PUT', '/api/review', { flag_again: r.key }) : api('PUT', '/api/recurring', { key: r.key, status: 'not' })),
      `${t.payee} isn’t marked as recurring any more.`) }, 'Not recurring') : null,
    btn('Cancel', () => close()),
    btn('Save', () => {
      if (!sel.value || (r && sel.value === r.cadence)) return close();
      return act(() => (r && !r.expected ? api('PUT', '/api/recurring', { key: r.key, status: 'yes', cadence: sel.value })
        : api('POST', `/api/transactions/${t.id}/recurring`, { cadence: sel.value })),
      `${t.payee} is on the Recurring page now.`, { action: { label: 'Open it', fn: () => { location.hash = '#/recurring'; } } });
    }, 'primary')]);
}

/** "It's recurring…" on a large charge on Review: on a schedule it goes on Recurring, otherwise its payee just isn't
 *  flagged any more. Either way Review stops bringing it up. */
function expectModal(i, times) {
  const sel = h('select', {}, CADENCE_CHOICES.map(([v, l]) => h('option', { value: v }, l)), h('option', { value: 'none' }, 'No set schedule, or the amount and timing vary'));
  sel.value = 'month';
  const what = h('p', { class: 'muted small', style: 'margin-bottom:0' });
  const say = () => {
    what.textContent = sel.value === 'none'
      ? `Large charges from ${i.payee} won’t come up here again, in any account, unless one is ${money(times * -i.amount, true)} or more (${times} times this one).`
      : `Every ${i.payee} charge in ${i.account} becomes one recurring item, on the Recurring page and in Cash flow. It won’t come up under Large charges again.`;
  };
  sel.addEventListener('change', say);
  say();
  const close = modal('It’s recurring', h('div', {},
    h('p', { style: 'margin-top:0' }, h('b', {}, i.payee), h('span', { class: 'muted' }, ` · ${shortDate(i.date)} · `), amountEl(i.amount)),
    field('How often it comes', sel), what), [
    btn('Cancel', () => close()),
    btn('Save', async () => {
      try {
        const loose = sel.value === 'none';
        const r = await api('POST', `/api/transactions/${i.transaction_id}/${loose ? 'expected' : 'recurring'}`, loose ? {} : { cadence: sel.value });
        close();
        toast(loose ? `${i.payee} won’t be flagged again.` : `${i.payee} is on the Recurring page now.`, { action: { label: 'Undo', fn: async () => {
          await api('PUT', loose ? '/api/review' : '/api/recurring', loose ? { flag_again: r.key } : { key: r.key, status: null }).catch(fail);
          render();
        } } });
        render();
      } catch (e) { fail(e); }
    }, 'primary')]);
}

async function setRecurring(key, status, name) {
  try {
    await api('PUT', '/api/recurring', { key, status });
    if (status === 'not') toast(`${name} won’t be treated as recurring.`, { action: { label: 'Undo', fn: () => setRecurring(key, null, name) } });
    await refreshReviewBadge();
    render();
  } catch (e) { fail(e); }
}

const REC_TABS = [['bills', 'Bills & subscriptions'], ['cash', 'Cash flow']];

async function renderRecurring(params) {
  const tab = params && params.get('tab') === 'cash' ? 'cash' : 'bills';
  const head = h('div', { class: 'head' }, h('h1', {}, 'Recurring'));
  const tabs = h('div', { class: 'seg', role: 'tablist', style: 'margin-bottom:14px' }, REC_TABS.map(([t, label]) =>
    h('button', { class: tab === t ? 'on' : '', role: 'tab', 'aria-selected': String(tab === t),
      onclick: () => { if (t !== tab) location.hash = t === 'cash' ? '#/recurring?tab=cash' : '#/recurring'; } }, label)));
  setView(head, tabs, h('p', { class: 'muted' }, 'Looking for things that repeat…'));
  const d = await api('GET', '/api/recurring');
  const ignored = d.ignored.length ? h('details', { class: 'card' }, h('summary', {}, h('b', {}, 'Not recurring'), h('span', { class: 'muted' }, ` ${d.ignored.length}`)),
    h('p', { class: 'muted small' }, 'You said these don’t repeat, so they’re left out of both tabs.'),
    h('table', { class: 'small' }, h('tbody', {}, d.ignored.map((r) => h('tr', {}, h('td', {}, r.name), h('td', { class: 'muted' }, r.account),
      h('td', { class: 'num' }, btn('Put back', () => setRecurring(r.key, null, r.name), 'link'))))))) : null;
  const missing = h('p', { class: 'muted small' }, 'Something missing? Open the transaction’s details (⋯ on Transactions) and choose ', h('b', {}, 'Repeats…'), '.');
  setView(head, tabs, tab === 'cash' ? cashFlowTab(d) : billsTab(d.items), missing, ignored);
}

/** Every bill and subscription, on any account, most expensive first: what you pay regularly, to decide what to keep. */
function billsTab(rec) {
  const yearly = (r) => -(r.mine ?? r.usual) * r.per_year;  // your share of it, when you split it with someone
  const bills = rec.filter((r) => r.group === 'bill' || r.group === 'yearly').sort((a, b) => yearly(b) - yearly(a));
  if (!bills.length) {
    return h('div', { class: 'card empty' }, h('h2', {}, 'No bills found yet'),
      h('p', {}, 'Once a few months of transactions are in, bills and subscriptions show up here by themselves, whichever account they’re paid from.'));
  }
  const perYear = bills.reduce((s, r) => s + yearly(r), 0);
  const often = bills.filter((r) => r.per_year >= 12), rare = bills.filter((r) => r.per_year < 12);
  const sum = (rs) => rs.reduce((s, r) => s + yearly(r), 0);
  const shared = bills.some((r) => r.share);
  const rows = bills.map((r) => {
    const detail = h('tr', { class: 'detail', hidden: true }, h('td', { colspan: 6 }, recurringHistory(r)));
    const row = h('tr', { class: 'click', tabindex: 0, 'aria-expanded': 'false',
      onclick: (e) => { if (e.target.closest('button,a')) return; detail.hidden = !detail.hidden; row.setAttribute('aria-expanded', String(!detail.hidden)); },
      onkeydown: (e) => { if (e.key === 'Enter' && e.target === row) row.click(); } },
    h('td', {}, h('b', {}, r.name), r.new ? h('span', { class: 'badge ok', style: 'margin-left:6px' }, 'New') : null,
      r.change ? h('span', { class: 'badge ' + (r.change.to < r.change.from ? 'bad' : 'ok'), style: 'margin-left:6px' },
        `${r.change.to < r.change.from ? 'Up' : 'Down'} ${money(Math.abs(r.change.to - r.change.from))}`) : null,
      h('div', { class: 'muted small' }, [r.account, r.category].filter(Boolean).join(' · '))),
    h('td', {}, r.how, r.days ? h('div', { class: 'muted small' }, `the ${r.days.map(ordinal).join(' and ')}`) : null),
    h('td', { class: 'num' }, r.varies ? h('span', { class: 'muted small' }, 'about ') : null, money(-r.usual),
      r.share ? h('div', { class: 'muted small' }, `your share ${money(-r.mine)}`) : null,
      h('div', { class: 'small' }, r.set ? h('span', { class: 'muted' }, 'set by you · ') : null, btn('Change…', () => amountModal(r), 'link'))),
    h('td', { class: 'nowrap' }, dayLabel(r.next)),
    h('td', { class: 'num' }, h('b', {}, money(yearly(r), true)),
      r.share ? h('div', { class: 'muted small' }, `of ${money(-r.usual * r.per_year, true)}`) : null,
      r.per_year !== 12 ? h('div', { class: 'muted small' }, `${money(yearly(r) / 12, true)} a month`) : null),
    h('td', { class: 'num nowrap' }, btn(r.share ? 'Shared' : 'Your share…', () => shareModal(r), 'link'),
      btn('Not recurring', () => setRecurring(r.key, 'not', r.name), 'link')));
    return [row, detail];
  });
  return [
    h('p', { class: 'muted', style: 'margin-top:0' }, 'Everything you pay for regularly, on any account or card, most expensive first. Click one to see its past charges.'),
    tiles([['A month', money(perYear / 12, true), shared ? 'yearly ones spread out, your share of shared ones' : 'with yearly ones spread out'],
      ['A year', money(perYear, true), plural(bills.length, 'bill and subscription', 'bills and subscriptions')],
      ['Monthly or more often', money(sum(often), true), `a year, from ${plural(often.length, 'bill')}`],
      ['Every few months or yearly', money(sum(rare), true), `a year, from ${plural(rare.length, 'bill')}`]]),
    h('div', { class: 'table-wrap', style: 'margin:14px 0' }, h('table', { class: 'rec' },
      h('thead', {}, h('tr', {}, h('th', {}, 'Name'), h('th', {}, 'How often'), h('th', { class: 'num' }, 'Each time'), h('th', {}, 'Next'),
        h('th', { class: 'num' }, 'A year'), h('th'))),
      h('tbody', {}, rows))),
  ];
}

/** What a bill (or a paycheck) is from now on, when its past charges don't say. */
function amountModal(r) {
  const last = Math.abs(r.history[r.history.length - 1].amount), past = Math.abs(r.past.usual);
  const amt = h('input', { type: 'text', inputmode: 'decimal', value: dollars(r.set ? r.set.cents : last) });
  const note = h('p', { class: 'muted small full', style: 'margin:0' });
  const paint = () => { const c = toCents(amt.value); note.textContent = c > 0 ? `${money(c * r.per_year, true)} a year.` : ''; };
  amt.addEventListener('input', paint);
  paint();
  const save = async (cents, msg) => {
    try { await api('PUT', '/api/recurring/amount', { key: r.key, cents }); close(); toast(msg); render(); } catch (e) { fail(e); }
  };
  const close = modal(`${r.name}: amount from now on`, h('div', { class: 'form' },
    h('p', { class: 'muted small full', style: 'margin-top:0' },
      `The last one was ${money(last)}. Going by the past ones, it’s ${r.past.varies ? 'about ' : ''}${money(past)}. What you type is used on both tabs instead, until its charges settle on a different amount. Past transactions don’t change.`),
    field('Each time', amt, 'full'), note), [
    r.set ? h('button', { class: 'left', onclick: () => save(null, 'Going by its past charges again.') }, 'Go by past charges') : null,
    btn('Cancel', () => close()),
    btn('Save', () => {
      const cents = toCents(amt.value);
      if (!(cents > 0)) return fail('Type what it is each time.');
      return save(cents, `${r.name} is ${money(cents)} from now on.`);
    }, 'primary')]);
  amt.select();
}

/** Your part of a bill you split with someone: a percentage or a fixed amount each time. */
function shareModal(r) {
  const each = -r.usual;
  const how = h('select', {}, h('option', { value: 'all' }, 'All of it'), h('option', { value: 'pct' }, 'A percentage'),
    h('option', { value: 'cents' }, 'A fixed amount each time'));
  how.value = r.share ? (r.share.pct ? 'pct' : 'cents') : 'pct';
  const pct = h('input', { type: 'number', min: '1', max: '99', step: '1', value: String(r.share && r.share.pct ? r.share.pct : 50) });
  const amt = h('input', { type: 'text', inputmode: 'decimal', value: dollars(r.share && r.share.cents ? r.share.cents : Math.round(each / 2)) });
  const pctF = field('Your share (%)', pct), amtF = field('Amount each time', amt);
  const note = h('p', { class: 'muted small full', style: 'margin:0' });
  const mine = () => (how.value === 'pct' ? Math.round(each * Number(pct.value) / 100)
    : how.value === 'cents' ? Math.min(toCents(amt.value) || 0, each) : each);
  const paint = () => {
    pctF.classList.toggle('hidden', how.value !== 'pct');
    amtF.classList.toggle('hidden', how.value !== 'cents');
    note.textContent = `You pay ${money(mine())} of ${money(each)} each time: ${money(mine() * r.per_year, true)} a year.`;
  };
  for (const el of [how, pct, amt]) el.addEventListener('input', paint);
  paint();
  const close = modal(`Your share of ${r.name}`, h('div', { class: 'form' },
    h('p', { class: 'muted small full', style: 'margin-top:0' },
      'For a bill you split with someone. Bills & subscriptions then counts only your part; Cash flow still shows the whole charge, since that’s what leaves the account.'),
    field('You pay', how, 'full'), pctF, amtF, note), [
    btn('Cancel', () => close()),
    btn('Save', async () => {
      const body = { key: r.key };
      if (how.value === 'pct') body.pct = Number(pct.value);
      if (how.value === 'cents') body.cents = toCents(amt.value);
      if (how.value === 'cents' && !(body.cents > 0)) return fail('Type how much you pay each time.');
      try { await api('PUT', '/api/recurring/share', body); close(); toast('Saved.'); render(); } catch (e) { fail(e); }
    }, 'primary')]);
}

/** One account (checking, usually): where its balance is heading, and each thing coming in or going out. */
function cashFlowTab(d) {
  const F = d.forecast;
  if (!F.accounts.length) {
    return h('div', { class: 'card empty' }, h('h2', {}, 'No checking account yet'), h('p', {}, 'Add a checking account on ', h('a', { href: '#/accounts' }, 'Accounts'), ' to see where its balance is heading.'));
  }
  const byKey = new Map(d.items.map((r) => [r.key, r]));
  const fc = forecastCard(F, byKey);
  return [
    h('p', { class: 'muted', style: 'margin-top:0' }, 'What comes in and goes out of one account, so it never runs low. Card charges come out of checking as the card payment, so each card’s bills are in its payment.'),
    Array.isArray(fc) ? [fc[0], cardsCard(F), fc[1]] : [fc, cardsCard(F)],
  ];
}

/** Each credit card's statement: the last one (paid or not) and the one still open, with what will be due. */
function cardsCard(F) {
  if (!F.cards || !F.cards.length) return null;
  const rows = F.cards.map((c) => {
    const dates = btn(c.close_day ? 'Dates…' : 'Set dates…', () => cardDatesModal(c.account_id), 'link');
    if (!c.close_day) {
      return h('div', { class: 'cardrow' }, h('div', {}, h('b', {}, c.name),
        h('div', { class: 'muted small' }, 'When its statement closes and its payment is due aren’t known yet. Set them to see its payments here.')),
      h('div'), h('div'), dates);
    }
    const where = c.pay_from === F.account_id ? null : c.pay_from_name ? `Paid from ${c.pay_from_name}, so it isn’t in this forecast.` : 'Choose the account that pays it to see it here.';
    const last = c.last, cur = c.current;
    return h('div', { class: 'cardrow' },
      h('div', {}, h('b', {}, c.name), c.saved ? null : h('span', { class: 'badge warn', style: 'margin-left:6px',
        title: c.source === 'statement' ? 'Guessed from its last statement' : 'Guessed from when you’ve paid it' }, 'Guessed'),
        h('div', { class: 'muted small' }, `Statement closes the ${ordinal(c.close_day)}, due the ${ordinal(c.due_day)}`),
        where ? h('div', { class: 'muted small' }, where) : null),
      last ? h('div', {}, h('div', { class: 'muted small' }, `Last statement, closed ${dayLabel(last.close)}`),
        h('div', { class: 'num-l' }, money(last.amount)),
        h('div', { class: 'small ' + (last.settled ? 'pos' : last.due < state.today ? 'neg' : '') }, last.assumed ? '✓ Counted as paid when it was due' : last.settled ? '✓ Paid' : `${last.exact ? '' : 'About '}${money(last.left)} still to pay, due ${dayLabel(last.due)}`),
        last.assumed ? null : h('div', { class: 'small muted' }, last.typed ? `You typed it ${dayLabel(last.typed)} · ` : null,
          btn(last.typed ? 'Change…' : 'Amount due…', () => cardDueModal(c.account_id, c.name, last), 'link'))) : h('div'),
      cur ? h('div', {}, h('div', { class: 'muted small' }, `Open now, ${dayLabel(cur.start)} to ${dayLabel(cur.close)}`),
        h('div', { class: 'num-l' }, money(cur.so_far), h('span', { class: 'muted small' }, ' so far')),
        h('div', { class: 'small' }, `${cur.exact ? '' : 'About '}${money(cur.amount)} due ${dayLabel(cur.due)}`,
          cur.expected ? h('span', { class: 'muted' }, `, with about ${money(cur.expected)} more to come`) : null)) : h('div'),
      dates);
  });
  return h('div', { class: 'card', style: 'margin-bottom:14px' }, h('h2', {}, 'Credit cards'),
    h('p', { class: 'muted small', style: 'margin-top:-4px' }, 'Paid in full each month: a payment is what was charged while its statement was open, due on its due date. A closed statement you haven’t imported is worked out from your transactions, so it can be a little off: Amount due… takes the exact figure from the card’s website. Until a statement closes, it’s an estimate from what’s been charged so far (less any extra payments), the card’s bills and its usual spending. Once a due date has passed, that statement counts as paid.'),
    rows);
}

/** What the card's bank says is left to pay on the last statement, instead of what Wealthwright works out. */
function cardDueModal(cardId, name, s) {
  const amount = h('input', { class: 'money', inputmode: 'decimal', value: dollars(s.left), 'aria-label': 'Left to pay' });
  const save = async (v, said) => {
    try { await api('PUT', `/api/cards/${cardId}/due`, { amount: v }); close(); toast(said); render(); } catch (e) { fail(e); }
  };
  const close = modal(`${name}: amount due ${dayLabel(s.due)}`, h('div', {},
    h('p', { style: 'margin-top:0' }, 'Type what the card’s website says is left to pay on this statement right now. It’s often called the remaining statement balance, not the total balance.'),
    field('Left to pay', amount),
    h('p', { class: 'muted small', style: 'margin-bottom:0' }, 'It’s used for this statement only. Payments dated after today come off it; anything you’ve already paid should be out of it.')), [
    s.typed ? h('button', { class: 'left', onclick: () => save(null, 'Back to what Wealthwright works out.') }, 'Work it out instead') : null,
    btn('Cancel', () => close()),
    btn('Save', () => {
      const v = toCents(amount.value);
      if (v == null || v < 0) { amount.focus(); return toast('Enter an amount of zero or more.'); }
      return save(v, 'Saved.');
    }, 'primary')]);
  amount.focus(); amount.select();
}

/** When a card's statement closes, when it's due, and which account pays it. */
async function cardDatesModal(cardId) {
  let info;
  try { info = await api('GET', `/api/cards/${cardId}/cycle`); } catch (e) { return fail(e); }
  const daySel = (v) => {
    const s = h('select', {}, Array.from({ length: 31 }, (_, i) => h('option', { value: String(i + 1) }, i === 30 ? '31st (or the month’s last day)' : ordinal(i + 1))));
    s.value = String(v || 1);
    return s;
  };
  const closeSel = daySel(info.close_day), dueSel = daySel(info.due_day);
  const from = h('select', {}, info.pay_accounts.map((a) => h('option', { value: String(a.id) }, a.name)), h('option', { value: '' }, 'None of these'));
  from.value = info.pay_from ? String(info.pay_from) : (info.pay_accounts[0] ? String(info.pay_accounts[0].id) : '');
  const how = info.saved ? 'You set these.'
    : info.source === 'statement' ? 'Wealthwright guessed these from the last statement you imported. Check them against a statement.'
      : info.source === 'payments' ? 'Wealthwright guessed these from when you’ve paid it. Check them against a statement: it prints both dates.'
        : 'Your statement prints both dates.';
  const close = modal(`${info.name}: statement dates`, h('div', { class: 'form' },
    h('p', { class: 'muted small full', style: 'margin-top:0' }, how),
    field('Statement closes on the', closeSel), field('Payment is due on the', dueSel),
    field('Paid from', from, 'full')), [
    info.saved && info.guess && info.guess.close_day ? h('button', { class: 'left', onclick: async () => {
      try { await api('DELETE', `/api/cards/${cardId}/cycle`); close(); toast('Back to Wealthwright’s guess.'); render(); } catch (e) { fail(e); }
    } }, 'Use the guess') : null,
    btn('Cancel', () => close()),
    btn('Save', async () => {
      try {
        await api('PUT', `/api/cards/${cardId}/cycle`, { close_day: Number(closeSel.value), due_day: Number(dueSel.value), pay_from: from.value ? Number(from.value) : null });
        close(); toast('Saved.'); render();
      } catch (e) { fail(e); }
    }, 'primary')]);
}

function recurringHistory(r) {
  const mx = Math.max(...r.history.map((x) => Math.abs(x.amount)), 1);
  return h('div', {},
    h('div', { class: 'small muted' }, `Last ${plural(r.history.length, 'time')}, since ${fullDay(r.history[0].date)}`
      + (r.count > r.history.length ? ` (${r.count} in all since ${fullDay(r.since)})` : '')),
    h('div', { class: 'hist', role: 'img', 'aria-label': r.history.map((x) => `${dayLabel(x.date)} ${money(x.amount)}`).join(', ') },
      r.history.map((x, i) => h('span', { class: i === r.history.length - 1 ? 'last' : '', title: `${dayLabel(x.date)}: ${money(x.amount)}`,
        style: `height:${(Math.abs(x.amount) / mx) * 100}%` }))),
    r.change ? h('div', { class: 'small' }, `Went from ${money(r.change.from)} to ${money(r.change.to)} on ${fullDay(r.change.since)}.`) : null,
    h('a', { class: 'small', href: '#/transactions?' + new URLSearchParams({ q: r.name, account_id: String(r.account_id), start: r.since, end: state.today }) }, 'See these transactions'));
}

/* ---------------------------------------------------------------- forecast */

function forecastCard(F, byKey = new Map()) {
  const card = h('div', { class: 'card', style: 'margin-bottom:14px' });
  if (!F.accounts.length) return null;
  state.forecastDays = state.forecastDays || 60;
  const acctSel = h('select', { 'aria-label': 'Account', onchange: async () => {
    try { await api('PUT', '/api/forecast', { account_id: Number(acctSel.value) }); render(); } catch (e) { fail(e); }
  } }, F.accounts.map((a) => h('option', { value: String(a.id) }, a.name)));
  acctSel.value = String(F.account_id);
  const name = (F.accounts.find((a) => a.id === F.account_id) || {}).name || 'Checking';
  if (F.start == null) {
    card.append(h('div', { class: 'toolbar' }, h('h2', { style: 'margin:0' }, 'Where your balance is heading'), h('span', { class: 'spacer' }), F.accounts.length > 1 ? acctSel : null),
      h('p', { class: 'muted', style: 'margin:0' }, `The forecast starts from ${name}’s balance. Import a file that has it (QFX does), or add it with Update balances on `, h('a', { href: '#/accounts' }, 'Accounts'), '.'));
    return card;
  }
  let floor = F.floor;
  const seg = h('div', { class: 'seg', role: 'group', 'aria-label': 'How far ahead' }, [30, 60, 90].map((n) =>
    h('button', { class: state.forecastDays === n ? 'on' : '', 'aria-pressed': String(state.forecastDays === n), onclick: () => { state.forecastDays = n; paintAll(); } }, `${n} days`)));
  const floorIn = h('input', { class: 'money', inputmode: 'decimal', value: dollars(floor).replace(/\.00$/, ''), 'aria-label': 'Warn me below',
    onchange: async () => {
      const v = toCents(floorIn.value);
      if (v == null || v < 0) { floorIn.value = dollars(floor).replace(/\.00$/, ''); return; }
      floor = v; paintAll();
      api('PUT', '/api/forecast', { floor: v }).catch(fail);
    } });
  const title = h('h2', { style: 'margin:0' });
  const tileBox = h('div');
  const svg = svgEl('svg', { width: '100%', role: 'img', 'aria-label': `Expected balance of ${name}` });
  const tip = h('div', { class: 'tip', role: 'status' });
  const wrap = h('div', { class: 'svgwrap' }, svg, tip);
  const byDay = new Map();
  for (const e of F.events) { if (!byDay.has(e.date)) byDay.set(e.date, []); byDay.get(e.date).push(e); }
  const listHead = h('h2', {});
  const listBox = h('div');
  const listCard = h('div', { class: 'card', style: 'margin-bottom:14px' }, listHead, listBox);

  function points() {
    const pts = [];
    let bal = F.start;
    for (let k = 0; k <= state.forecastDays; k++) {
      const day = addDays(F.today, k);
      const ev = k ? byDay.get(day) || [] : [];
      if (k) bal += ev.reduce((s, e) => s + e.amount, 0) + F.daily_other;
      pts.push({ date: day, bal, ev });
    }
    return pts;
  }
  function paintAll() {
    [...seg.children].forEach((b, i) => { const on = [30, 60, 90][i] === state.forecastDays; b.classList.toggle('on', on); b.setAttribute('aria-pressed', String(on)); });
    title.textContent = `${name}, next ${state.forecastDays} days`;
    const pts = points();
    const minI = pts.reduce((m, p, i) => (p.bal < pts[m].bal ? i : m), 0);
    const low = pts[minI].bal < floor;
    const last = pts[pts.length - 1];
    const out = pts.reduce((s, p) => s + p.ev.filter((e) => e.amount < 0).reduce((a, e) => a - e.amount, 0), 0);
    tileBox.replaceChildren(tiles([
      ['Today', money(pts[0].bal, true)],
      ['Lowest', money(pts[minI].bal, true), (low ? `Below your ${money(floor, true)} on ` : 'on ') + dayLabel(pts[minI].date), low ? 'bad' : ''],
      [`On ${dayLabel(last.date)}`, money(last.bal, true)],
      ['Going out by then', money(out, true), 'bills, transfers and card payments']]));
    drawForecast(svg, tip, pts, minI, floor);
    paintList(pts);
  }
  function paintList(pts) {
    const rows = [];
    for (const p of pts) {
      let bal = p.bal - p.ev.reduce((s, e) => s + e.amount, 0);  // before this day's items, after the day's other spending
      for (const e of p.ev) {
        bal += e.amount;
        const r = byKey.get(e.key);
        rows.push(h('div', { class: 'up-row flow' },
          h('div', { class: 'datechip' }, MONTHS[dayOf(p.date).getMonth()], h('b', {}, String(dayOf(p.date).getDate()))),
          h('div', {}, h('b', {}, e.name),
            r && r.group === 'yearly' ? h('span', { class: 'badge warn', style: 'margin-left:6px' }, 'Yearly') : null,
            h('div', { class: 'muted small' }, [r && r.how,
              e.card_id ? `statement ${dayLabel(e.period[0])} to ${dayLabel(e.period[1])}` : null,
              e.card_id && e.open ? (!e.so_far ? 'an estimate' : e.expected ? `${money(e.so_far)} so far, about ${money(e.expected)} more` : 'still open') : null,
              e.card_id && !e.open ? (e.typed ? `you typed it ${dayLabel(e.typed)}` : e.guess ? 'worked out from your transactions' : 'from its statement') : null,
              e.give ? `${e.give.pct}% of ${money(e.give.income)} ${e.give.since ? `income since ${dayLabel(e.give.since)}, until the payment comes in` : `from ${e.give.from.join(' and ')}`}` : null,
              e.late ? `was due ${dayLabel(e.late)}, not in yet` : null].filter(Boolean).join(' · '),
            r ? [' · ', btn('Change amount…', () => amountModal(r), 'link')] : null,
            e.card_id && !e.open ? [' · ', btn('Amount due…', () => cardDueModal(e.card_id, e.name.replace(/ payment$/, ''), { left: e.left, due: e.late || e.date, typed: e.typed }), 'link')] : null)),
          h('div', { class: 'num' }, e.guess ? h('span', { class: 'muted small' }, 'about ') : null,
            h('span', { class: e.amount > 0 ? 'pos' : '' }, (e.amount > 0 ? '+' : '') + money(e.amount))),
          h('div', { class: 'num small' + (bal < floor ? ' neg' : ' muted'), title: 'Balance after' }, money(bal, true)),
          h('div', { class: 'num' }, e.card_id ? btn('Dates…', () => cardDatesModal(e.card_id), 'link')
            : e.give ? h('a', { class: 'small', href: '#/checklist', title: 'The percent and category are set on the checklist, under Edit list' }, 'Checklist')
            : btn('Not recurring', () => setRecurring(e.key, 'not', e.name), 'link'))));
      }
    }
    listHead.textContent = `Coming in and going out, next ${state.forecastDays} days`;
    listBox.replaceChildren(rows.length
      ? h('div', {}, h('div', { class: 'up-row flow flowhead small muted' }, h('div'), h('div', {}, 'What'), h('div', { class: 'num' }, 'Amount'),
        h('div', { class: 'num' }, 'Balance after'), h('div')), rows)
      : h('p', { class: 'muted small' }, 'Nothing regular is due in these days.'));
  }
  card.append(
    h('div', { class: 'toolbar', style: 'margin-bottom:6px' }, title, h('span', { class: 'spacer' }), F.accounts.length > 1 ? acctSel : null, seg,
      h('label', { class: 'check small muted' }, 'Warn me below', floorIn)),
    tileBox, wrap,
    h('p', { class: 'small muted', style: 'margin:6px 0 0' }, `Starts from ${name}’s balance on ${dayLabel(F.as_of)} and adds what’s listed below. `
      + 'Bills that vary, like power and water, use the same month last year; a card payment is its statement (below). '
      + (F.giving || []).map((g) => `${g.category} is ${g.pct}% of income, taken out the day after it comes in. `).join('')
      + (F.daily_other ? `Everything else comes to about ${money(F.daily_other)} a day, also included.` : '')));
  onResize(wrap, paintAll);
  return [card, listCard];
}

function niceStep(range) {
  const raw = range / 4 || 1;
  const p = 10 ** Math.floor(Math.log10(raw));
  return [1, 2, 2.5, 5, 10].map((m) => m * p).find((s) => range / s <= 5) || p * 10;
}

function drawForecast(svg, tip, pts, minI, floor) {
  const W = svg.clientWidth || svg.parentNode.clientWidth || 600, H = 230, P = { l: 64, r: 14, t: 14, b: 26 };
  svg.setAttribute('viewBox', `0 0 ${W} ${H}`);
  svg.setAttribute('height', H);
  const vals = pts.map((p) => p.bal).concat([floor]);
  let lo = Math.min(...vals, 0), hi = Math.max(...vals);
  if (hi === lo) hi = lo + 100000;
  const step = niceStep(hi - lo);
  lo = Math.floor(lo / step) * step; hi = Math.ceil(hi / step) * step;
  const x = (i) => P.l + (i / Math.max(1, pts.length - 1)) * (W - P.l - P.r);
  const y = (v) => P.t + (1 - (v - lo) / (hi - lo)) * (H - P.t - P.b);
  const kids = [];
  for (let v = lo; v <= hi + 1; v += step) {
    kids.push(svgEl('line', { x1: P.l, x2: W - P.r, y1: y(v), y2: y(v), stroke: 'var(--line)' }),
      svgEl('text', { x: P.l - 8, y: y(v) + 4, 'text-anchor': 'end', 'font-size': 11, fill: 'var(--muted)' }, money(v, true)));
  }
  pts.forEach((p, i) => {
    const d = dayOf(p.date);
    if (i === 0 || d.getDate() === 1) {
      kids.push(svgEl('text', { x: x(i), y: H - 8, 'font-size': 11, fill: 'var(--muted)', 'text-anchor': i === 0 ? 'start' : 'middle' }, i === 0 ? 'Today' : `${MONTHS[d.getMonth()]} 1`));
    }
  });
  let path = '';
  pts.forEach((p, i) => { path += i ? `H${x(i)}V${y(p.bal)}` : `M${x(0)},${y(p.bal)}`; });
  const low = pts[minI].bal < floor;
  kids.push(svgEl('path', { d: path + `V${y(lo)}H${x(0)}Z`, fill: 'var(--chart-1)', opacity: '.08' }),
    svgEl('line', { x1: P.l, x2: W - P.r, y1: y(floor), y2: y(floor), stroke: 'var(--neg)', 'stroke-dasharray': '5 4', 'stroke-width': 1.5 }),
    svgEl('text', { x: W - P.r, y: y(floor) - 6, 'text-anchor': 'end', 'font-size': 11, fill: 'var(--neg)' }, `Warn below ${money(floor, true)}`),
    svgEl('path', { d: path, fill: 'none', stroke: 'var(--chart-1)', 'stroke-width': 2 }),
    svgEl('circle', { cx: x(minI), cy: y(pts[minI].bal), r: 5, fill: low ? 'var(--neg)' : 'var(--chart-1)', stroke: 'var(--panel)', 'stroke-width': 2 }));
  const lx = Math.min(Math.max(x(minI), P.l + 70), W - P.r - 70);
  const ly = y(pts[minI].bal) + 18 > H - P.b - 4 ? y(pts[minI].bal) - 10 : y(pts[minI].bal) + 18;
  kids.push(svgEl('text', { x: lx, y: ly, 'text-anchor': 'middle', 'font-size': 11, 'font-weight': 600, fill: low ? 'var(--neg)' : 'var(--text)' },
    `Lowest ${money(pts[minI].bal, true)}, ${dayLabel(pts[minI].date)}`));
  const xh = svgEl('line', { y1: P.t, y2: H - P.b, stroke: 'var(--muted)', visibility: 'hidden' });
  const hit = svgEl('rect', { x: P.l, y: 0, width: Math.max(0, W - P.l - P.r), height: H, fill: 'transparent' });
  kids.push(xh, hit);
  svg.replaceChildren(...kids);
  const show = (clientX) => {
    const r = svg.getBoundingClientRect();
    const i = Math.max(0, Math.min(pts.length - 1, Math.round(((clientX - r.left - P.l) / (W - P.l - P.r)) * (pts.length - 1))));
    const p = pts[i];
    xh.setAttribute('x1', x(i)); xh.setAttribute('x2', x(i)); xh.setAttribute('visibility', 'visible');
    fill(tip, h('b', {}, fullDay(p.date)), h('div', { class: 'num big' }, money(p.bal)),
      p.ev.length ? p.ev.map((e) => h('div', {}, e.name, ' ', h('span', { class: e.amount < 0 ? 'neg' : 'pos' }, (e.amount > 0 ? '+' : '') + money(e.amount)),
        e.guess ? h('span', { class: 'muted' }, ' (about)') : null, e.late ? h('span', { class: 'muted' }, ` (was due ${dayLabel(e.late)})`) : null))
        : h('div', { class: 'muted' }, i ? 'Nothing due' : 'Today'));
    tip.style.display = 'block';
    tip.style.left = Math.max(0, Math.min(x(i) + 12, W - 200)) + 'px';
  };
  hit.addEventListener('mousemove', (e) => show(e.clientX));
  hit.addEventListener('touchstart', (e) => show(e.touches[0].clientX), { passive: true });
  hit.addEventListener('mouseleave', () => { tip.style.display = 'none'; xh.setAttribute('visibility', 'hidden'); });
}

/* ================================================================ review */

async function refreshReviewBadge() {
  try { state.reviewPending = (await api('GET', '/api/review')).open; } catch { /* the badge can wait */ }
  paintReviewBadge();
}
function paintReviewBadge() {
  paintReturnsBadge();  // Review lives under Transactions: its count is in that badge
  const n = document.querySelector('.review-n');  // and on Transactions' own Review button
  if (n) { n.textContent = String(state.reviewPending || 0); n.classList.toggle('hidden', !state.reviewPending); }
}

async function renderReview() {
  const head = h('div', { class: 'head' }, h('h1', {}, 'Review'), h('span', { class: 'spacer' }), h('a', { href: '#/transactions' }, '← Transactions'));
  setView(head.cloneNode(true), h('p', { class: 'muted' }, 'Looking…'));
  const d = await api('GET', '/api/review');
  state.reviewPending = d.open;
  paintReviewBadge();
  const save = async (body, undo) => {
    try {
      await api('PUT', '/api/review', body);
      if (undo) toast(undo.text, { action: { label: 'Undo', fn: async () => { await api('PUT', '/api/review', undo.body).catch(fail); render(); } } });
      render();
    } catch (e) { fail(e); }
  };
  const seen = (i) => save({ item: i.id, seen: true }, { text: 'Moved to Reviewed.', body: { item: i.id, seen: false } });
  const large = h('input', { class: 'money', inputmode: 'decimal', value: String(Math.round(d.large / 100)), 'aria-label': 'Flag any charge over',
    onchange: () => { const v = toCents(large.value); if (v > 0) save({ review_large: v }); else large.value = String(Math.round(d.large / 100)); } });
  const times = h('select', { 'aria-label': 'Times what’s usual', onchange: () => save({ review_times: Number(times.value) }) },
    [2, 3, 4, 5, 10].map((n) => h('option', { value: String(n) }, String(n))));
  times.value = String(d.times);

  const itemEl = (i) => {
    const done = !!i.reviewed_at;
    const back = done ? btn('Move back', () => save({ item: i.id, seen: false })) : null;
    if (i.kind === 'large') {
      const parts = [i.over && `Over ${money(d.large, true)}`, i.expected && `far above the ${money(i.expected, true)} you said to expect`, i.unusual && `about ${Math.round(-i.amount / i.usual)}× the usual ${money(i.usual)} at ${i.payee}`]
        .filter(Boolean);
      const why = parts.length > 1 ? `${parts.slice(0, -1).join(', ')}, and ${parts[parts.length - 1]}` : parts[0];
      return h('div', { class: 'item' },
        h('div', {}, h('b', {}, i.payee), h('div', { class: 'why' }, `${dayLabel(i.date)} · ${i.account} · ${i.category || 'Uncategorized'}`),
          h('div', { class: 'why' }, why.charAt(0).toUpperCase() + why.slice(1))),
        h('div', { class: 'amt num neg' }, money(i.amount)),
        h('div', { class: 'act' }, back || [btn('Looks fine', () => seen(i), 'primary'), btn('It’s recurring…', () => expectModal(i, d.times)),
          h('a', { class: 'btn', href: '#/transactions?' + new URLSearchParams({ q: i.payee, start: i.date, end: i.date }) }, 'Open in Transactions')]));
    }
    const r = i.recurring;
    if (i.kind === 'new') {
      return h('div', { class: 'item' },
        h('div', {}, h('b', {}, r.name), h('span', { class: 'badge ok', style: 'margin-left:6px' }, 'New'),
          h('div', { class: 'why' }, `${r.how} since ${fullDay(r.since)} · ${plural(r.count, r.usual < 0 ? 'charge' : 'payment')} · ${r.account}`),
          r.usual < 0 ? h('div', { class: 'why' }, `About ${money(-r.usual * r.per_year, true)} a year if it keeps going.`) : null),
        h('div', { class: 'amt num' + (r.usual < 0 ? ' neg' : ' pos') }, money(r.usual)),
        h('div', { class: 'act' }, back || [btn('Yes, keep tracking it', () => seen(i), 'primary'),
          btn('Not recurring', () => setRecurring(r.key, 'not', r.name))]));
    }
    const diff = r.change.to - r.change.from;
    const up = r.usual < 0 ? diff < 0 : diff > 0;
    return h('div', { class: 'item' },
      h('div', {}, h('b', {}, r.name), h('span', { class: 'badge ' + (up === (r.usual < 0) ? 'bad' : 'ok'), style: 'margin-left:6px' }, `${up ? 'Up' : 'Down'} ${money(Math.abs(diff))}`),
        h('div', { class: 'why' }, `${money(r.change.from)} → ${money(r.change.to)} since ${fullDay(r.change.since)} · ${r.account}`),
        r.usual < 0 ? h('div', { class: 'why' }, `${up ? 'Costs' : 'Saves'} ${money(Math.abs(diff) * r.per_year, true)} ${up ? 'more' : ''} a year.`.replace('  ', ' ')) : null),
      h('div', { class: 'amt num' + (r.usual < 0 ? ' neg' : ' pos') }, money(r.change.to)),
      h('div', { class: 'act' }, back || [btn('Got it', () => seen(i), 'primary'), h('a', { class: 'btn', href: '#/recurring' }, 'See it in Recurring')]));
  };
  const open = d.items.filter((i) => !i.reviewed_at);
  const done = d.items.filter((i) => i.reviewed_at);
  const sect = (kind, title, empty) => {
    const xs = open.filter((i) => i.kind === kind);
    return h('div', { class: 'card', style: 'margin-bottom:14px' }, h('h2', {}, title, xs.length ? h('span', { class: 'muted' }, ` ${xs.length}`) : null),
      xs.length ? xs.map(itemEl) : h('p', { class: 'muted small', style: 'margin:0' }, empty));
  };
  setView(
    head,
    h('p', { class: 'muted', style: 'margin-top:-8px' }, 'Charges from the last 60 days worth a second look, kept here until you’ve seen them. Nothing is emailed.'),
    h('div', { class: 'card toolbar', style: 'padding:10px 14px' }, h('span', { class: 'small' }, 'Flag any charge over $'), large,
      h('span', { class: 'small' }, 'or at least'), times, h('span', { class: 'small' }, 'times what’s usual at that shop')),
    sect('large', 'Large charges', 'Nothing large in the last 60 days.'),
    d.expected.length ? h('details', { class: 'card', style: 'margin-bottom:14px' }, h('summary', {}, h('b', {}, 'Expected, so not flagged'), h('span', { class: 'muted' }, ` ${d.expected.length}`)),
      h('p', { class: 'muted small' }, `You said large charges from these are expected. One still comes up if it’s ${d.times} times the amount here or more.`),
      h('table', { class: 'small' }, h('tbody', {}, d.expected.map((x) => h('tr', {}, h('td', {}, x.name), h('td', { class: 'num' }, money(x.amount)),
        h('td', { class: 'num' }, btn('Flag it again', () => save({ flag_again: x.key }), 'link'))))))) : null,
    sect('new', 'New recurring charges', 'No new subscriptions or bills.'),
    sect('change', 'Recurring charges that changed', 'No price changes.'),
    done.length ? h('details', { class: 'card' }, h('summary', {}, h('b', {}, 'Reviewed'), h('span', { class: 'muted' }, ` ${done.length}`)), done.map(itemEl)) : null);
}

/* ================================================================ reports */

function reportRange() {
  const r = state.report;
  const y = Number(state.today.slice(0, 4));
  if (r.range === 'year') return [`${y}-01-01`, state.today, `This year (${y})`];
  if (r.range === 'last') return [`${y - 1}-01-01`, `${y - 1}-12-31`, String(y - 1)];
  if (r.range === '12') return [addDays(monthAdd(state.today.slice(0, 7), -12) + state.today.slice(7), 1), state.today, 'the last 12 months'];
  return [r.start || `${y}-01-01`, r.end || state.today, null];
}

const REPORT_TABS = [['summary', 'Summary'], ['networth', 'Net worth'], ['months', 'Month by month'], ['email', 'Emailed report']];
function reportTabs(tab) {
  return h('div', { class: 'seg noprint', role: 'tablist', style: 'margin-bottom:14px' }, REPORT_TABS.map(([t, label]) =>
    h('button', { class: tab === t ? 'on' : '', role: 'tab', 'aria-selected': String(tab === t),
      onclick: () => { if (t !== tab) location.hash = t === 'summary' ? '#/reports' : `#/reports?tab=${t}`; } }, label)));
}

/** Reports → Emailed report: who the monthly report goes to, how it's sent, and whether it sends itself. */
async function renderEmailTab(params) {
  const gmail = params.get('gmail');
  if (gmail) {  // back from Google sign-in
    history.replaceState(null, '', '#/reports?tab=email');
    gmail === 'connected' ? toast('Gmail connected. Reports will come from your address.') : toast(gmail, { error: true, timeout: 12000 });
  }
  const settings = await api('GET', '/api/settings').catch(() => ({}));
  setView(h('div', { class: 'head' }, h('h1', {}, 'Reports')), reportTabs('email'),
    h('p', { class: 'muted', style: 'margin-top:0' }, 'A month’s report by email: spending against the budget, what went over, income, savings and the biggest purchases.'),
    reportCard(settings));
}

async function renderReports(params) {
  if (params.get('tab') === 'months') return renderTrends([h('div', { class: 'head' }, h('h1', {}, 'Reports')), reportTabs('months')]);
  if (params.get('tab') === 'email') return renderEmailTab(params);
  if (params.get('tab') === 'networth') return renderNetWorth();
  state.report = state.report || { range: 'year' };
  if (params.get('start') || params.get('end')) {
    Object.assign(state.report, { range: 'custom', start: params.get('start') || '', end: params.get('end') || '' });
    history.replaceState(null, '', '#/reports');
  }
  const [start, end, label] = reportRange();
  const q = new URLSearchParams({ start, end });
  const d = await api('GET', '/api/reports?' + q);
  const months = d.months;
  const pct = (a, b) => (b ? `${a >= b ? '+' : '−'}${Math.abs(Math.round(((a - b) / Math.abs(b)) * 100))}%` : '—');
  const vs = (a, b) => (b ? `${pct(a, b)} vs. the ${d.days} days before` : '');
  const txLink = (extra) => '#/transactions?' + new URLSearchParams({ start: d.start, end: d.end, ...extra });
  const seg = h('div', { class: 'seg', role: 'group', 'aria-label': 'Period' }, [['year', 'This year'], ['last', 'Last year'], ['12', 'Last 12 months'], ['custom', 'Custom']].map(([k, t]) =>
    h('button', { class: state.report.range === k ? 'on' : '', 'aria-pressed': String(state.report.range === k), onclick: () => {
      if (k === 'custom') Object.assign(state.report, { start: d.start, end: d.end });
      state.report.range = k; render();
    } }, t)));
  const from = h('input', { type: 'date', value: d.start, 'aria-label': 'From', onchange: () => { if (from.value) { state.report.start = from.value; render(); } } });
  const to = h('input', { type: 'date', value: d.end, 'aria-label': 'To', onchange: () => { if (to.value) { state.report.end = to.value; render(); } } });
  const svg = svgEl('svg', { width: '100%', role: 'img', 'aria-label': 'Where the money came from and went' });
  const flowWrap = h('div', { class: 'svgwrap' }, svg);
  const spentRows = d.spending;

  setView(
    h('div', { class: 'head' }, h('h1', {}, 'Reports'), h('span', { class: 'spacer' }),
      h('a', { class: 'btn noprint', href: '/api/reports.csv?' + q, download: '' }, 'Save as CSV'),
      btn('Print or save as PDF', () => window.print(), 'noprint')),
    reportTabs('summary'),
    h('div', { class: 'toolbar noprint' }, seg, state.report.range === 'custom' ? [from, h('span', { class: 'muted' }, 'to'), to] : null),
    h('p', { class: 'printonly' }, `${fullDay(d.start)} to ${fullDay(d.end)}`),
    tiles([['Money in', money(d.money_in, true), vs(d.money_in, d.before.money_in)],
      ['Spent', money(d.spent, true), [d.from_buckets ? `${money(d.from_buckets, true)} from buckets` : '', vs(d.spent, d.before.spent)].filter(Boolean).join(' · ')],
      d.buckets.length ? ['Into buckets', money(d.into_buckets, true), 'set aside for later'] : null,
      ['Saved and invested', money(d.saved, true), d.money_in ? `${Math.round((d.saved / d.money_in) * 100)}% of money in` : ''],
      ['Left over', money(d.left, true), d.buckets.length ? 'money in − spending − set aside − saved' : 'money in − spent − saved', d.left < 0 ? 'bad' : '']]),
    d.uncategorized ? h('div', { class: 'alert' }, h('span', {}, `${plural(d.uncategorized, 'transaction')} in this period ${d.uncategorized === 1 ? 'has' : 'have'} no category, so ${d.uncategorized === 1 ? 'it isn’t' : 'they aren’t'} counted here.`),
      h('a', { href: txLink({ category_id: 'none' }) }, 'Categorize')) : null,
    h('div', { class: 'card', style: 'margin-bottom:14px' }, h('h2', {}, `Where the money went, ${label || `${fullDay(d.start)} to ${fullDay(d.end)}`}`),
      d.money_in || d.spent ? [flowWrap, h('p', { class: 'small muted noprint', style: 'margin:6px 0 0' }, 'Click a category to see its transactions.' +
        (d.buckets.length ? ' Savings buckets count like your budget: what you set aside goes out on the right; what you spent from them comes in on the left, since it was set aside before.' : ''))]
        : h('p', { class: 'muted' }, 'Nothing in this period.')),
    historyCard(d),
    h('div', { class: 'grid two' },
      h('div', { class: 'card' }, h('h2', {}, 'Spending by category'), h('div', { class: 'scroll' }, h('table', {},
        h('thead', {}, h('tr', {}, h('th', {}, 'Category'), h('th', { class: 'num' }, 'Total'), h('th', { class: 'num' }, 'A month'), h('th', { class: 'num' }, 'Share'), h('th', { class: 'num' }, 'Before'))),
        h('tbody', {}, spentRows.map((r) => h('tr', {},
          h('td', {}, h('a', { href: txLink({ category_id: String(r.category_id) }) }, r.name)),
          h('td', { class: 'num' }, money(r.amount, true)), h('td', { class: 'num' }, money(r.amount / months, true)),
          h('td', { class: 'num' }, d.spent ? `${Math.round((r.amount / d.spent) * 100)}%` : ''),
          h('td', { class: 'num muted' }, pct(r.amount, d.before.spending[r.category_id] || 0)))),
        h('tr', { class: 'total' }, h('td', {}, 'Total'), h('td', { class: 'num' }, money(d.spent, true)), h('td', { class: 'num' }, money(d.spent / months, true)), h('td'),
          h('td', { class: 'num muted' }, pct(d.spent, d.before.spent)))))),
      h('p', { class: 'small muted', style: 'margin:8px 0 0' }, `“Before” is the ${d.days} days just before. Spending is what was actually spent, including from savings buckets; savings categories are under Saved and invested.`)),
      h('div', {},
        h('div', { class: 'card', style: 'margin-bottom:14px' }, h('h2', {}, 'Income'), d.income.length ? h('div', { class: 'eq' },
          d.income.map((r) => [h('a', { href: txLink({ category_id: String(r.category_id) }) }, r.name), h('span', { class: 'num' }, money(r.amount, true))]),
          h('span', { class: 'total' }, 'Total'), h('span', { class: 'num total' }, money(d.money_in, true))) : h('p', { class: 'muted small' }, 'No income in this period.')),
        h('div', { class: 'card', style: 'margin-bottom:14px' }, h('h2', {}, 'For taxes'), d.tax.length ? [h('div', { class: 'eq' },
          d.tax.map((t) => [h('a', { href: txLink(t.tag ? { tag: t.tag } : { category_id: String(t.category_id) }) }, t.label),
            h('span', { class: 'num' }, money(t.amount, true), h('span', { class: 'muted small' }, ` · ${t.n}`))])),
          h('p', { class: 'small muted', style: 'margin:10px 0 0' }, 'Each line opens its transactions; Save as CSV there gives whoever does your taxes the list.')]
          : h('p', { class: 'muted small', style: 'margin:0' }, 'Tag transactions “Tax-deductible”, “HSA” or “Charity” (or use a Giving category) and they’re added up here.')),
        h('div', { class: 'card' }, h('h2', {}, 'By tag'), d.tags.length ? h('div', { class: 'eq' }, d.tags.map((g) => [
          h('span', {}, h('a', { class: 'tag click', href: txLink({ tag: g.name }) }, g.name), h('span', { class: 'small muted' }, ` ${g.n}`)),
          h('span', { class: 'num' }, money(g.amount))])) : h('p', { class: 'muted small', style: 'margin:0' }, 'No tagged transactions in this period. Add tags from a transaction’s details, or with a rule.')))));
  if (d.money_in || d.spent) onResize(flowWrap, () => drawFlow(svg, d));
}

/* ================================================================ net worth over time */

const NW_COLOR = { cash: '--chart-1', retire: '--chart-5', home: '--chart-2', invest: '--chart-4', edu: '--nw-edu', loans: '--nw-loans', cards: '--nw-cards' };
const NW_DEFAULT = { picks: [], out: false, show: 'net', split: 'total', by: 'month', from: '' };

/** Reports → Net worth: every balance on record, by update, week, month, quarter or year, for any mix of accounts. The filtering is
 * done here, so it's instant. A debt's values are below zero, so adding accounts up is always net worth. */
async function renderNetWorth() {
  const H = await api('GET', '/api/reports/networth');
  const v = state.nwView = state.nwView || { ...NW_DEFAULT };
  const csv = h('a', { class: 'btn noprint', href: '/api/reports/networth.csv', download: '', title: 'Every account’s balance at each update, week or month, whichever the chart shows' }, 'Save as CSV');
  const head = h('div', { class: 'head' }, h('h1', {}, 'Reports'), h('span', { class: 'spacer' }), csv,
    btn('Print or save as PDF', () => window.print(), 'noprint'));
  if (H.dates.length < 2 || !H.accounts.length) {
    return setView(head, reportTabs('networth'), h('div', { class: 'card empty' }, 'This chart needs balances from at least two months. It fills in as you import files and update balances, or you can ',
      btn('fill in past balances…', () => pastBalancesModal(H), 'link')));
  }
  const last = H.dates.length - 1, groupName = Object.fromEntries(H.groups.map((g) => [g.key, g.name]));
  const body = h('div');
  /** The last date on or before a day (-1: none), and the end of the month n months back. */
  const upTo = (day) => { let i = last; while (i >= 0 && H.dates[i] > day) i -= 1; return i; };
  const monthsBack = (n) => { const [y, m] = H.dates[last].split('-').map(Number); return upTo(new Date(Date.UTC(y, m - n, 0)).toISOString().slice(0, 10)); };
  const segs = (label, key, choices) => h('div', { class: 'seg', role: 'group', 'aria-label': label }, choices.map(([k, t]) => {
    const b = h('button', { class: v[key] === k ? 'on' : '', 'aria-pressed': String(v[key] === k), onclick: () => {
      v[key] = k;
      b.parentNode.querySelectorAll('button').forEach((x) => { x.classList.toggle('on', x === b); x.setAttribute('aria-pressed', String(x === b)); });
      paint();
    } }, t);
    return b;
  }));
  const items = [];
  for (const g of H.groups) {
    const kids = H.accounts.filter((a) => a.group === g.key);
    if (!kids.length) continue;
    items.push({ value: `g:${g.key}`, label: g.name, top: true });
    for (const a of kids) items.push({ value: a.id, label: a.name + (a.closed ? ' (closed)' : ''), parent: `g:${g.key}`, parentLabel: g.name });
  }
  const pickSlot = h('span');
  const paintPicker = () => pickSlot.replaceChildren(multiPicker({ noun: 'accounts', items, values: v.picks, exclude: v.out,
    onchange: (vals, ex) => { v.picks = vals; v.out = ex; paint(); } }));
  paintPicker();
  const years = [...new Set(H.dates.map((d) => d.slice(0, 4)))];
  const fromSel = h('select', { 'aria-label': 'Starting', onchange: () => { v.from = fromSel.value; paint(); } },
    h('option', { value: '' }, 'All time'), [3, 6, 12].filter((n) => monthsBack(n) > 0).map((n) => h('option', { value: String(n) }, `Last ${n} months`)),
    years.slice(1).map((y) => h('option', { value: y }, `Since ${y}`)), h('option', { value: 'full' }, 'Since every account has a balance'));
  fromSel.value = v.from;
  const reset = h('button', { class: 'link', onclick: () => { state.nwView = { ...NW_DEFAULT }; render(); } }, 'Reset');
  /** Show only one account or kind, from the table; clicking it again shows everything. */
  const only = (value) => { const on = !v.out && v.picks.length === 1 && v.picks[0] === String(value); v.picks = on ? [] : [String(value)]; v.out = false; paintPicker(); paint(); };

  function paint() {
    reset.style.display = Object.keys(NW_DEFAULT).every((k) => (k === 'picks' ? !v.picks.length : v[k] === NW_DEFAULT[k])) ? 'none' : '';
    const hit = (a) => v.picks.includes(String(a.id)) || v.picks.includes(`g:${a.group}`);
    const accts = H.accounts.filter((a) => (!v.picks.length || hit(a) !== v.out) && (v.show === 'net' || !!a.debt === (v.show === 'debts')));
    if (!accts.length) return fill(body, h('p', { class: 'muted' }, 'No accounts match these choices.'));
    // On its own a debt reads as what's owed: up is more.
    const flip = v.show === 'debts' ? -1 : 1;
    const word = { net: v.picks.length ? 'Total' : 'Net worth', assets: 'Assets', debts: 'Owed' }[v.show];
    const sum = (list, i) => flip * list.reduce((s, a) => s + (a.values[i] || 0), 0);
    // The points: each month's end, or the last one in each quarter or year, from the end of the month before the range.
    const month = (i) => H.dates[i].slice(0, 7);
    const fine = v.by === 'week' || v.by === 'update';
    const firstOf = (a) => a.values.findIndex((x) => x != null);
    // Points before every account that matters (5% or more of it all) has a balance aren't the whole picture.
    const size = accts.reduce((s, a) => s + Math.abs(a.values[last]), 0);
    const major = accts.filter((a) => !a.closed && Math.abs(a.values[last]) >= size * 0.05);
    const start = Math.max(0, !v.from ? 0 : v.from === 'full' ? Math.max(0, ...major.map(firstOf)) : v.from.length < 4 ? monthsBack(Number(v.from)) : upTo(`${Number(v.from) - 1}-12-31`));
    const groupOf = (i) => { const m = month(i); return v.by === 'month' ? m : v.by === 'year' ? m.slice(0, 4) : `${m.slice(0, 4)} Q${Math.ceil(Number(m.slice(5)) / 3)}`; };
    let begin = Math.max(start, Math.min(...accts.map(firstOf)));
    while (!fine && begin < last && month(begin + 1) === month(begin)) begin += 1;
    const mine = new Set(accts.map((a) => a.id));
    const at = [];
    for (let i = begin; i <= last; i++) {
      if (fine) {
        if (i === begin || i === last || (v.by === 'week' ? new Date(H.dates[i]).getUTCDay() === 0 : (H.updates[H.dates[i]] || []).some((id) => mine.has(id)))) at.push(i);
      } else if (at.length && groupOf(at[at.length - 1]) === groupOf(i)) at[at.length - 1] = i; else at.push(i);
    }
    const late = major.filter((a) => firstOf(a) > begin);
    const full = Math.max(begin, ...late.map(firstOf));
    const pts = at.map((i) => ({ i, date: H.dates[i], name: i === last ? `Today, ${shortDate(H.dates[i])}` : fine ? dayName(H.dates[i]) : v.by === 'month' ? monthName(month(i)) : `End of ${groupOf(i)}`,
      v: sum(accts, i), short: i < full,
      parts: H.groups.map((g) => ({ key: g.key, name: g.name, v: sum(accts.filter((a) => a.group === g.key), i) })).filter((p) => p.v) }));
    // What moved since the point before. An account with no balance yet back then starts here; that isn't a gain.
    pts.forEach((p, k) => {
      const q = pts[k - 1];
      p.moved = q ? accts.filter((a) => a.values[q.i] != null && a.values[p.i] !== a.values[q.i]).map((a) => ({ name: a.name, c: flip * (a.values[p.i] - a.values[q.i]) })).sort((a, b) => Math.abs(b.c) - Math.abs(a.c)) : [];
      p.started = q ? accts.filter((a) => a.values[q.i] == null && a.values[p.i] != null).map((a) => a.name) : [];
      p.change = q ? p.moved.reduce((s, m) => s + m.c, 0) : null;
    });
    const beginName = fine ? dayName(H.dates[begin]) : monthName(month(begin));
    csv.href = `/api/reports/networth.csv${fine ? `?by=${v.by}` : ''}`;

    // Change since a point: an account that starts later counts from its first balance, so a new one isn't a gain.
    const base = (a, i) => a.values[Math.max(i, firstOf(a))];
    const change = (list, i) => flip * list.reduce((s, a) => s + a.values[last] - base(a, i), 0);
    const good = (c) => (c === 0 ? '' : c * flip > 0 ? 'pos' : 'neg');
    const signed = (c) => `${c > 0 ? '+' : c < 0 ? '−' : ''}${money(Math.abs(c), true)}`;
    const pctOf = (c, list, i) => { const b = Math.abs(list.reduce((s, a) => s + base(a, i), 0)); return b && Math.abs(c / b) < 10 ? `${c >= 0 ? '+' : '−'}${Math.abs((c / b) * 100).toFixed(1)}%` : ''; };
    const tile = (label, i) => {
      if (i < begin) return null;
      const c = change(accts, i), n = accts.filter((a) => firstOf(a) > i).length;
      return [label, h('span', { class: good(c) }, signed(c)), [pctOf(c, accts, i), n ? `${plural(n, 'account')} counted from ${n === 1 ? 'its' : 'their'} first balance` : ''].filter(Boolean).join(' · ')];
    };
    const now = [word + ' today', money(sum(accts, last), true), v.picks.length ? plural(accts.length, 'account') : v.show === 'net'
      ? `${money(sum(accts.filter((a) => !a.debt), last), true)} − ${money(-sum(accts.filter((a) => a.debt), last), true)} owed` : ''];

    const svg = svgEl('svg', { width: '100%', role: 'img', 'aria-label': `${word} over time` });
    const tip = h('div', { class: 'tip', role: 'status' });
    const wrap = h('div', { class: 'svgwrap' }, svg, tip);
    const swatch = (style) => h('span', { style: `display:inline-block;width:14px;height:10px;margin-right:6px;vertical-align:middle;${style}` });
    const shown = H.groups.filter((g) => pts.some((p) => p.parts.some((x) => x.key === g.key)));
    const legend = v.split !== 'type' && !pts[0].short ? null : h('div', { class: 'small muted', style: 'margin:8px 0 0;display:flex;gap:16px;flex-wrap:wrap' },
      v.split === 'type' ? [shown.map((g) => h('span', {}, swatch(`background:var(${NW_COLOR[g.key]});border-radius:2px`), g.name)),
        shown.length > 1 ? h('span', {}, swatch('border-top:2px solid var(--text);height:0'), word) : null] : null,
      pts.some((p) => p.short) ? h('span', {}, v.split === 'type' ? 'Paler: ' : 'Dashed: ', 'some balances missing') : null);
    const names = late.map((a) => a.name);
    const missing = pts[0].short ? h('p', { class: 'small muted', style: 'margin:0 0 12px' },
      `${names.slice(0, 3).join(', ')}${names.length > 3 ? ` and ${names.length - 3} more` : ''} ${names.length === 1 ? 'has' : 'have'} no balance before ${monthName(month(full))}, so the chart only has part of the picture until then. Old statements have them, and even one a year helps. `,
      btn('Fill in past balances…', () => pastBalancesModal(H), 'link noprint'), full < last ? [' or ', btn('show only the full part', () => { v.from = fromSel.value = 'full'; paint(); }, 'link noprint')] : null) : null;

    const spark = (list) => {
      const s = pts.map((p) => (list.some((a) => a.values[p.i] != null) ? sum(list, p.i) : null));
      const have = s.filter((x) => x != null), lo = Math.min(...have), hi = Math.max(...have);
      if (have.length < 2) return null;
      const pt = s.map((x, k) => (x == null ? null : `${((k / (s.length - 1)) * 88 + 1).toFixed(1)},${(hi === lo ? 11 : 20 - ((x - lo) / (hi - lo)) * 18).toFixed(1)}`)).filter(Boolean);
      return svgEl('svg', { width: 90, height: 22, viewBox: '0 0 90 22', 'aria-hidden': 'true', style: 'min-width:90px;display:block' }, svgEl('path', { d: 'M' + pt.join('L'), fill: 'none', stroke: `var(${NW_COLOR[list[0].group]})`, 'stroke-width': 1.5, 'stroke-linejoin': 'round' }));
    };
    const line = (label, list, cls, value) => {
      const c = change(list, begin), f = Math.min(...list.map(firstOf));
      return h('tr', { class: cls }, h('td', { style: cls === '' ? 'padding-left:26px' : null }, value == null ? label : h('button', { class: 'link', title: 'Show only this in the chart', onclick: () => only(value) }, label)),
        h('td', { class: 'num' }, money(flip * list.reduce((s, a) => s + base(a, begin), 0), true), f > begin ? h('div', { class: 'muted small' }, `from ${monthName(month(f))}`) : null),
        h('td', { class: 'num' }, money(sum(list, last), true)),
        h('td', { class: 'num' }, h('span', { class: good(c) }, signed(c))), h('td', { class: 'num muted' }, pctOf(c, list, begin)),
        h('td', { class: 'noprint' }, spark(list)));
    };
    const rows = [];
    for (const g of H.groups) {
      const list = accts.filter((a) => a.group === g.key && a.values.slice(begin).some((x) => x));
      if (!list.length) continue;
      rows.push(line(groupName[g.key], list, 'nw-group', `g:${g.key}`));
      if (list.length > 1 || list[0].name !== g.name) for (const a of list) rows.push(line(a.name + (a.closed ? ' (closed)' : ''), [a], '', a.id));
    }
    fill(body, tiles([now, fine ? tile('Last 7 days', upTo(new Date(Date.parse(H.dates[last]) - 7 * 864e5).toISOString().slice(0, 10))) : null,
      tile('This month', monthsBack(1)), monthsBack(12) > begin ? tile('Last 12 months', monthsBack(12)) : null, begin < monthsBack(1) ? tile(`Since ${beginName}`, begin) : null].filter(Boolean)),
      missing,
      h('div', { class: 'card', style: 'margin-bottom:14px' }, wrap, legend),
      h('div', { class: 'card' }, h('h2', {}, 'What changed'), h('div', { style: 'overflow-x:auto' }, h('table', { class: 'nw-table' },
        h('thead', {}, h('tr', {}, h('th', {}, 'Account'), h('th', { class: 'num' }, fine ? beginName : `End of ${beginName}`), h('th', { class: 'num' }, 'Today'), h('th', { class: 'num' }, 'Change'), h('th', { class: 'num' }), h('th', { class: 'noprint' }))),
        h('tbody', {}, rows, rows.length > 1 ? line(word, accts, 'total') : null))),
      h('p', { class: 'small muted', style: 'margin:8px 0 0' }, 'Click an account or a kind to see only that; click it again for everything. ' + (flip < 0 ? '' : 'Debts are below zero, so paying one down is a plus. ')
        + 'An account that starts later is counted from its first balance. Homes, investments and loans are drawn as a straight line between balances more than six weeks apart.', ' ', missing ? null : btn('Fill in past balances…', () => pastBalancesModal(H), 'link noprint'))),
      pointsCard(pts, { by: v.by, word, good, signed }));
    onResize(wrap, () => drawNetWorth(svg, tip, pts, { split: v.split === 'type', by: v.by, word, good, signed }));
  }
  paint();
  setView(head, reportTabs('networth'), h('div', { class: 'toolbar noprint', style: 'margin:0 0 12px;gap:8px;flex-wrap:wrap' }, pickSlot,
    segs('Show', 'show', [['net', 'Net worth'], ['assets', 'Assets'], ['debts', 'Debts']]),
    segs('Split', 'split', [['total', 'One line'], ['type', 'By type']]),
    segs('Each point', 'by', [['update', 'Every update'], ['week', 'Weeks'], ['month', 'Months'], ['quarter', 'Quarters'], ['year', 'Years']]), fromSel, reset), body);
}

const dayName = (d) => `${MONTHS[Number(d.slice(5, 7)) - 1]} ${Number(d.slice(8))}, ${d.slice(0, 4)}`;

/** Under the chart: its points as a list, newest first, with what moved each time. */
function pointsCard(pts, { by, word, good, signed }) {
  const [title, col] = { update: ['Every update', 'Day'], week: ['Week by week', 'Week to'], month: ['Month by month', 'Month'], quarter: ['Quarter by quarter', 'Quarter'], year: ['Year by year', 'Year'] }[by];
  const rows = pts.filter((p, k) => by !== 'update' || k < pts.length - 1 || !k || p.moved.length || p.started.length).reverse(), box = h('tbody'), more = h('p', { class: 'noprint', style: 'margin:8px 0 0' });
  const row = (p) => {
    const bits = p.moved.slice(0, 3).map((m) => h('span', { style: 'white-space:nowrap' }, m.name, ' ', h('span', { class: good(m.c) }, signed(m.c))));
    if (p.moved.length > 3) bits.push(h('span', { class: 'muted' }, `${p.moved.length - 3} more`));
    if (p.started.length) bits.push(h('span', { class: 'muted' }, `${p.started.length > 2 ? plural(p.started.length, 'account') : p.started.join(' and ')} first counted here`));
    return h('tr', {}, h('td', { style: 'white-space:nowrap' }, p.name), h('td', { class: 'num' }, money(p.v, true)),
      h('td', { class: 'num' }, p.change == null ? null : h('span', { class: good(p.change) }, p.change ? signed(p.change) : '–')),
      h('td', { class: 'small' }, h('div', { style: 'display:flex;flex-wrap:wrap;gap:2px 14px' }, bits.length ? bits : h('span', { class: 'muted' }, p.change == null ? 'Starts here' : 'No change'))));
  };
  const show = (n) => {
    fill(box, rows.slice(0, n).map(row));
    fill(more, rows.length > n ? h('button', { class: 'link', onclick: () => show(rows.length) }, `Show all ${rows.length}`) : null);
  };
  show(12);
  return h('div', { class: 'card', style: 'margin-top:14px' }, h('h2', {}, title), h('div', { style: 'overflow-x:auto' }, h('table', {},
    h('thead', {}, h('tr', {}, h('th', {}, col), h('th', { class: 'num' }, word), h('th', { class: 'num' }, 'Change'), h('th', {}, 'What moved'))), box)), more,
  by === 'week' ? h('p', { class: 'small muted', style: 'margin:8px 0 0' }, 'A week only moves if an account got a new balance in it. Update balances weekly to see each one.') : null);
}

function drawNetWorth(svg, tip, pts, { split, by, word, good, signed }) {
  const W = svg.clientWidth || svg.parentNode.clientWidth || 700, Ht = 320, P = { l: 78, r: 16, t: 14, b: 26 };
  svg.setAttribute('viewBox', `0 0 ${W} ${Ht}`);
  svg.setAttribute('height', Ht);
  const up = (p) => p.parts.reduce((s, x) => s + Math.max(0, x.v), 0), down = (p) => p.parts.reduce((s, x) => s + Math.min(0, x.v), 0);
  let lo = Math.min(...pts.map(split ? down : (p) => p.v)), hi = Math.max(...pts.map(split ? up : (p) => p.v));
  // Stacks start at zero. A line can zoom in on where it moves; the axis says so.
  if (split || lo < (hi - lo) || hi <= 0) { lo = Math.min(0, lo); hi = Math.max(0, hi); }
  const step = niceStep(hi - lo || Math.abs(hi) || 100);
  lo = Math.floor(lo / step) * step; hi = Math.ceil(hi / step) * step;
  if (hi === lo) hi += step;
  // Months and longer get a slot each. Weeks and updates sit where their day falls, since updates come unevenly.
  const fine = by === 'week' || by === 'update', slot = (W - P.l - P.r) / pts.length;
  const time = pts.map((p) => Date.parse(p.date)), t0 = time[0], span = time[pts.length - 1] - t0 || 1, days = span / 864e5;
  const xOf = (t) => P.l + 14 + ((t - t0) / span) * (W - P.l - P.r - 28);
  const cx = fine ? (k) => xOf(time[k]) : (k) => P.l + k * slot + slot / 2;
  const y = (val) => P.t + ((hi - val) / (hi - lo)) * (Ht - P.t - P.b);
  const kids = [];
  for (let g = lo; g <= hi + step / 2; g += step) {
    kids.push(svgEl('line', { x1: P.l, x2: W - P.r, y1: y(g), y2: y(g), stroke: g === 0 ? 'var(--muted)' : 'var(--line)' }),
      svgEl('text', { x: P.l - 8, y: y(g) + 4, 'text-anchor': 'end', 'font-size': 11, fill: 'var(--muted)' }, money(g, true)));
  }
  let lastX = -99;
  const tick = (x, label) => {
    if (x - lastX < 52) return;
    lastX = x;
    kids.push(svgEl('text', { x, y: Ht - 8, 'font-size': 11, 'text-anchor': 'middle', fill: 'var(--muted)' }, label));
  };
  if (fine && days <= 100) pts.forEach((p, k) => tick(cx(k), dayName(p.date).split(',')[0]));
  else if (fine) {
    for (let y = Number(pts[0].date.slice(0, 4)), m = Number(pts[0].date.slice(5, 7)) + 1; ; m++) {
      if (m > 12) { m = 1; y += 1; }
      const t = Date.UTC(y, m - 1, 1);
      if (t > time[pts.length - 1]) break;
      if (m === 1 || days <= 430 || (days <= 920 && m % 3 === 1)) tick(xOf(t), m === 1 ? String(y) : MONTHS[m - 1]);
    }
  } else pts.forEach((p, k) => {
    const m = p.date.slice(5, 7), yr = p.date.slice(0, 4), few = pts.length <= 14;
    const label = by === 'year' ? yr : by === 'quarter' ? (few ? `Q${Math.ceil(Number(m) / 3)} ${yr}` : m <= '03' || k === 0 ? yr : null)
      : few ? `${MONTHS[Number(m) - 1]}${m === '01' || k === 0 ? ` ${yr}` : ''}` : m === '01' ? yr : pts.length <= 30 && Number(m) % 3 === 1 ? MONTHS[Number(m) - 1] : null;
    if (label && cx(k) - lastX >= 48) {
      lastX = cx(k);
      kids.push(svgEl('text', { x: cx(k), y: Ht - 8, 'font-size': 11, 'text-anchor': 'middle', fill: 'var(--muted)' }, label));
    }
  });
  if (split) {
    const bw = slot > 12 ? Math.min(slot * 0.7, 56) : slot > 6 ? slot - 2 : slot * 0.85;
    pts.forEach((p, k) => {
      let top = 0, bottom = 0;
      // A balance stands until the next one, so a week's or an update's block reaches to the next point.
      const x0 = fine ? cx(k) : cx(k) - bw / 2, full = fine ? (k + 1 < pts.length ? cx(k + 1) : W - P.r) - x0 : bw, wide = fine && full > 6 ? full - 1.5 : full;
      for (const x of p.parts) {
        const from = x.v > 0 ? top : bottom, to = from + x.v;
        if (x.v > 0) top = to; else bottom = to;
        const tall = Math.abs(y(from) - y(to)), gap = tall > 4 ? 1.5 : 0;
        kids.push(svgEl('rect', { x: x0, y: Math.min(y(from), y(to)), width: Math.max(fine ? 0.5 : 1, wide), height: Math.max(0.5, tall - gap), rx: bw >= 8 ? 1.5 : 0,
          fill: `var(${NW_COLOR[x.key]})`, opacity: p.short ? '.35' : '.9' }));
      }
    });
  }
  // The line, dashed while balances are missing, and broken where they all arrive: that jump isn't a gain.
  if (!split || pts.some((p) => p.parts.length > 1)) {
    for (const part of [pts.map((p, k) => [p, k]).filter(([p]) => p.short), pts.map((p, k) => [p, k]).filter(([p]) => !p.short)]) {
      if (!part.length) continue;
      const stroke = split ? 'var(--text)' : 'var(--chart-1)', short = part[0][0].short;
      kids.push(svgEl('path', { d: part.map(([p, k], n) => `${n ? 'L' : 'M'}${cx(k)},${y(p.v)}`).join(''), fill: 'none', stroke, 'stroke-width': 2.25, 'stroke-linejoin': 'round',
        'stroke-dasharray': short ? '5 4' : null, opacity: short ? '.6' : null }));
      const r = part.length <= 14 ? 4 : by === 'update' && (W - P.l - P.r) / pts.length >= 9 ? 2.5 : 0;
      if (r) for (const [p, k] of part) kids.push(svgEl('circle', { cx: cx(k), cy: y(p.v), r, fill: stroke, stroke: 'var(--panel)', 'stroke-width': r > 3 ? 2 : 1, opacity: short ? '.7' : null }));
    }
  }
  const cut = pts.findIndex((p) => !p.short);
  if (cut > 0) {
    const x = fine ? cx(cut) : P.l + cut * slot, right = x > W - 190;
    kids.push(svgEl('line', { x1: x, x2: x, y1: P.t, y2: Ht - P.b, stroke: 'var(--muted)', 'stroke-dasharray': '2 3' }),
      svgEl('text', { x: x + (right ? -8 : 8), y: P.t + 10, 'font-size': 11, 'text-anchor': right ? 'end' : 'start', fill: 'var(--muted)' }, 'every account from here'));
  }
  const rule = svgEl('line', { y1: P.t, y2: Ht - P.b, stroke: 'var(--text)', opacity: '.35', visibility: 'hidden' });
  const dot = svgEl('circle', { r: 5, fill: 'var(--text)', stroke: 'var(--panel)', 'stroke-width': 2, visibility: 'hidden' });
  kids.push(rule, dot);
  const show = (k) => {
    const p = pts[k], q = pts[k - 1];
    rule.setAttribute('x1', cx(k)); rule.setAttribute('x2', cx(k)); dot.setAttribute('cx', cx(k)); dot.setAttribute('cy', y(p.v));
    rule.setAttribute('visibility', 'visible'); dot.setAttribute('visibility', 'visible');
    const c = p.change;
    fill(tip, h('b', {}, p.name), h('div', { class: 'num big' }, money(p.v, true)),
      c == null ? null : h('div', {}, h('span', { class: good(c) }, signed(c)), h('span', { class: 'muted' }, ` since ${q.name.replace(/^End/, 'the end')}`)),
      p.parts.length > 1 ? h('div', { style: 'display:grid;grid-template-columns:auto 1fr auto;gap:2px 7px;align-items:center;margin-top:5px' }, p.parts.map((x) => [
        h('span', { style: `width:9px;height:9px;border-radius:2px;background:var(${NW_COLOR[x.key]})` }), h('span', { class: 'muted' }, x.name), h('span', { class: 'num' }, money(x.v, true))])) : null,
      p.started.length ? h('div', { class: 'muted' }, `${plural(p.started.length, 'account')} first counted here`) : null,
      p.short ? h('div', { class: 'muted' }, 'Some balances missing') : null);
    tip.style.display = 'block';
    tip.style.left = (cx(k) + 14 + 230 > W ? Math.max(0, cx(k) - 14 - tip.offsetWidth) : cx(k) + 14) + 'px';
  };
  const hide = () => { tip.style.display = 'none'; rule.setAttribute('visibility', 'hidden'); dot.setAttribute('visibility', 'hidden'); };
  const area = svgEl('rect', { x: P.l, y: 0, width: W - P.l - P.r, height: Ht, fill: 'transparent' });
  const near = (e) => { const r = svg.getBoundingClientRect(); const x = e.clientX - r.left;
    if (!fine) return show(Math.max(0, Math.min(pts.length - 1, Math.floor((x - P.l) / slot))));
    let k = 0;
    for (let n = 1; n < pts.length; n++) if (Math.abs(cx(n) - x) < Math.abs(cx(k) - x)) k = n;
    show(k);
  };
  area.addEventListener('mousemove', near);
  area.addEventListener('touchstart', (e) => near(e.touches[0]), { passive: true });
  area.addEventListener('mouseleave', hide);
  kids.push(area);
  hide();
  svg.replaceChildren(...kids);
}

/** Balances from old statements: pick a day, type what each account had. Stays open for the next day. */
function pastBalancesModal(H) {
  const known = Object.fromEntries(H.accounts.map((a) => [a.id, a.first]));
  const date = h('input', { type: 'date', value: `${Number(state.today.slice(0, 4)) - 1}-12-31`, max: state.today, onchange: () => paint() });
  const box = h('div');
  let inputs = [], saved = 0;
  const row = (a) => {
    const input = h('input', { class: 'money', inputmode: 'decimal', placeholder: '0.00', 'aria-label': `Balance for ${a.name}` });
    inputs.push([a, input]);
    return h('tr', {}, h('td', {}, a.name, h('div', { class: 'muted small' }, isLiability(a.type) ? 'amount owed' : typeLabel(a.type))),
      h('td', { class: 'small muted' }, known[a.id] ? `starts ${shortDate(known[a.id])}` : 'none yet'), h('td', { class: 'num' }, input));
  };
  function paint() {
    inputs = [];
    const day = date.value || state.today, open = state.accounts.filter((a) => !a.closed);
    const need = open.filter((a) => !known[a.id] || known[a.id] > day), have = open.filter((a) => !need.includes(a));
    const table = (list) => h('table', { style: 'margin-top:8px' }, h('thead', {}, h('tr', {}, h('th', {}, 'Account'), h('th', {}, 'Balances on record'), h('th', { class: 'num' }, 'Balance that day'))), h('tbody', {}, list.map(row)));
    fill(box, need.length ? table(need) : h('p', { class: 'muted' }, `✓ Every account already has a balance by ${shortDate(day)}.`),
      have.length ? h('details', { style: 'margin-top:10px' }, h('summary', {}, `Already have one by then (${have.length})`), table(have)) : null);
  }
  paint();
  const close = modal('Fill in past balances', h('div', {},
    h('p', { style: 'margin-top:0' }, 'Pick a day and type what each account had. Year-end statements are the quickest, and the chart draws a line between them; for a home or a car, a good guess is fine. Leave a box empty to skip it.'),
    field('Balances on', date), box), [
    btn('Done', () => { close(); if (saved) render(); }),
    btn('Save these', async () => {
      if (!date.value || date.value > state.today) return toast('Pick a day that’s already been.');
      const list = [];
      for (const [a, input] of inputs) {
        if (!input.value.trim()) continue;
        const c = toCents(input.value);
        if (c == null) { input.focus(); return toast(`${a.name}: not a number.`); }
        list.push([a, c]);
      }
      if (!list.length) return toast('Type at least one balance.');
      try {
        for (const [a, c] of list) {
          await api('POST', `/api/accounts/${a.id}/balances`, { date: date.value, balance: c });
          if (!known[a.id] || date.value < known[a.id]) known[a.id] = date.value;
          saved += 1;
        }
        await refreshMeta();
        toast(`Saved ${plural(list.length, 'balance')} for ${shortDate(date.value)}. Pick another day, or click Done.`);
        paint();
      } catch (e) { fail(e); }
    }, 'primary')]);
}

const monthName = (m) => `${MONTHS[Number(m.slice(5, 7)) - 1]} ${m.slice(0, 4)}`;

/** Spending over time, all the time there is: sliced by category, account and tag, by month, quarter or year,
 * spent or money in, with a running average and a line per year. Is it creeping up? */
const HIST_DEFAULT = { cats: [], cats_out: false, accts: [], accts_out: false, tags: [], tags_out: false, show: 'spent', by: 'month', from: '' };
const histFiltered = (v) => v.cats.length || v.accts.length || v.tags.length;

function historyCard(d) {
  if (!d.history || d.history.months.length < 2) return null;
  const v = state.histView = state.histView || { ...HIST_DEFAULT };
  const body = h('div');
  let H = d.history, seq = 0;
  const load = async () => {
    const mine = ++seq;
    if (!histFiltered(v)) { H = d.history; return paint(); }
    body.style.opacity = '.5';
    try {
      const q = new URLSearchParams({ cats: v.cats.join(','), cats_out: v.cats_out ? 1 : 0, accts: v.accts.join(','), accts_out: v.accts_out ? 1 : 0,
        tags: v.tags.join(','), tags_out: v.tags_out ? 1 : 0 });
      const r = await api('GET', '/api/reports/history?' + q);
      if (mine !== seq) return;
      H = r;
      paint();
    } catch (e) { fail(e); } finally { if (mine === seq) body.style.opacity = ''; }
  };
  const segs = (label, key, choices) => h('div', { class: 'seg', role: 'group', 'aria-label': label }, choices.map(([k, t]) => {
    const b = h('button', { class: v[key] === k ? 'on' : '', 'aria-pressed': String(v[key] === k), onclick: () => {
      v[key] = k;
      b.parentNode.querySelectorAll('button').forEach((x) => { x.classList.toggle('on', x === b); x.setAttribute('aria-pressed', String(x === b)); });
      paint();
    } }, t);
    return b;
  }));
  const catItems = [];
  for (const t of catTree().filter((c) => c.kind === 'expense' || c.kind === 'income')) {
    catItems.push({ value: t.id, label: t.name + (t.kind === 'income' ? ' (money in)' : ''), top: t.kids.length > 0 });
    for (const k of t.kids) catItems.push({ value: k.id, label: k.name, parent: t.id, parentLabel: t.name });
  }
  const picker = (noun, items, key) => multiPicker({ noun, items, values: v[key], exclude: v[key + '_out'],
    onchange: (vals, ex) => { v[key] = vals.map(Number); v[key + '_out'] = ex; load(); } });
  const tagSlot = h('span');
  loadTags(true).then((list) => {
    if (list.length && list[0].id != null) tagSlot.replaceChildren(picker('tags', list.map((t) => ({ value: t.id, label: t.name })), 'tags'));
  });
  const fromSel = h('select', { 'aria-label': 'Starting', onchange: () => { v.from = fromSel.value; paint(); } });
  const reset = h('button', { class: 'link', onclick: () => { state.histView = { ...HIST_DEFAULT }; render(); } }, 'Reset');
  const controls = h('div', { class: 'toolbar', style: 'margin:0 0 12px;gap:8px;flex-wrap:wrap' },
    picker('categories', catItems, 'cats'),
    picker('accounts', state.accounts.filter((a) => a.track_spending !== 0).map((a) => ({ value: a.id, label: a.name + (a.closed ? ' (closed)' : '') })), 'accts'),
    tagSlot,
    segs('Show', 'show', [['spent', 'Spent'], ['income', 'Money in']]),
    segs('Each bar', 'by', [['month', 'Months'], ['quarter', 'Quarters'], ['year', 'Years']]),
    fromSel, reset);

  function paint() {
    const years = [...new Set(H.months.map((m) => m.month.slice(0, 4)))];
    if (v.from && !years.includes(v.from)) v.from = '';
    fromSel.replaceChildren(h('option', { value: '' }, 'All time'), years.slice(0, -1).map((y) => h('option', { value: y }, `Since ${y}`)));
    fromSel.value = v.from;
    reset.style.display = !histFiltered(v) && v.show === 'spent' && v.by === 'month' && !v.from ? 'none' : '';
    const cur = H.today.slice(0, 7), key = v.show, word = key === 'spent' ? 'Spent' : 'Money in';
    const ms = H.months.filter((m) => !v.from || m.month >= `${v.from}-01`);
    if (!ms.length || !ms.some((m) => m[key])) {
      return fill(body, h('p', { class: 'muted' }, histFiltered(v) ? 'Nothing matches these choices.' : 'Nothing yet.'));
    }
    // Bars: months, or quarters and years added up from them. A part one (this one so far, or the first) is pale.
    const size = { month: 1, quarter: 3, year: 12 }[v.by];
    const groupOf = (m) => (v.by === 'month' ? m : v.by === 'year' ? m.slice(0, 4) : `${m.slice(0, 4)} Q${Math.ceil(Number(m.slice(5)) / 3)}`);
    const bars = [];
    for (const m of ms) {
      const g = groupOf(m.month);
      let b = bars[bars.length - 1];
      if (!b || b.key !== g) bars.push(b = { key: g, first: m.month, last: m.month, n: 0, spent: 0, income: 0 });
      b.last = m.month; b.n += 1; b.spent += m.spent; b.income += m.income;
    }
    for (const b of bars) {
      b.v = b[key];
      b.now = b.last === cur;
      b.part = b.n < size || b.now;
      b.short = !!(H.complete_from && b.first < H.complete_from);
      b.name = v.by === 'month' ? monthName(b.key) : b.key;
    }
    // A running average over whole bars: 12 months (3 while there's little), or 4 quarters.
    const done = bars.filter((b) => !b.part);
    const span = v.by === 'month' ? (done.length >= 15 ? 12 : 3) : v.by === 'quarter' ? 4 : 0;
    const avg = new Map();
    if (span) done.forEach((b, i) => { if (i >= span - 1) avg.set(b.key, done.slice(i - span + 1, i + 1).reduce((a, x) => a + x.v, 0) / span); });
    // The last 12 whole months beside the 12 before them.
    const whole = ms.filter((m) => m.month < cur);
    let headline = null;
    if (whole.length >= 24) {
      const per = (a) => a.reduce((s, x) => s + x[key], 0) / a.length;
      const last = per(whole.slice(-12)), before = per(whole.slice(-24, -12));
      const p = before ? Math.round(((last - before) / before) * 100) : 0;
      const bad = key === 'spent' ? p > 0 : p < 0;
      const shaky = H.complete_from && whole[whole.length - 24].month < H.complete_from;
      headline = h('p', { style: 'margin:0 0 10px' }, `${word}, the last 12 months: `, h('b', {}, `${money(last, true)} a month`), ', ',
        h('b', { class: p === 0 ? '' : bad ? 'neg' : 'pos' }, p === 0 ? 'the same as' : `${Math.abs(p)}% ${p > 0 ? 'more' : 'less'} than`),
        ` the 12 months before (${money(before, true)} a month)${shaky ? ', though some of those months are missing an account' : ''}.`);
    }
    const svg = svgEl('svg', { width: '100%', role: 'img', 'aria-label': `${word} each ${v.by}` });
    const tip = h('div', { class: 'tip', role: 'status' });
    const wrap = h('div', { class: 'svgwrap' }, svg, tip);
    const pick = (b) => {
      const [y, mo] = b.last.split('-').map(Number);
      Object.assign(state.report, { range: 'custom', start: `${b.first}-01`, end: `${b.last}-${String(new Date(y, mo, 0).getDate()).padStart(2, '0')}` });
      render();
    };
    const swatch = (style) => h('span', { style: `display:inline-block;width:14px;height:10px;margin-right:6px;vertical-align:middle;${style}` });
    const yrs = H.years.filter((y) => y.months >= 0.5 && (!v.from || String(y.year) >= v.from));
    const yearRows = yrs.map((y, i) => {
      const prev = yrs[i - 1], a = y.spent / y.months;
      const short = H.complete_from && y.from < H.complete_from;
      // Only beside a year with a few months in it and every account (a month or two says little).
      const fair = prev && prev.months >= 3 && prev.spent && !(H.complete_from && prev.from < H.complete_from);
      const ch = fair ? Math.round(((a - prev.spent / prev.months) / (prev.spent / prev.months)) * 100) : null;
      const partial = y.from !== `${y.year}-01` ? `from ${MONTHS[Number(y.from.slice(5)) - 1]}` : y.so_far ? 'so far' : '';
      return h('tr', {},
        h('td', {}, String(y.year), partial ? h('span', { class: 'muted small' }, ` (${partial})`) : null, short ? h('div', { class: 'muted small' }, `missing some of ${H.late_account}`) : null),
        h('td', { class: 'num' }, money(y.spent, true)), h('td', { class: 'num' }, h('b', {}, money(a, true))),
        h('td', { class: 'num' }, ch == null ? '' : h('span', { class: ch > 0 ? 'neg' : 'pos' }, `${ch > 0 ? '+' : ch < 0 ? '−' : ''}${Math.abs(ch)}%`)),
        h('td', { class: 'num' }, money(y.income / y.months, true)),
        h('td', { class: 'num' }, y.income ? `${Math.round((y.spent / y.income) * 100)}%` : ''));
    });
    fill(body, headline, wrap,
      h('div', { class: 'small muted', style: 'margin:8px 0 12px;display:flex;gap:16px;flex-wrap:wrap' },
        h('span', {}, swatch(`background:var(--chart-${key === 'spent' ? 2 : 1});opacity:.55;border-radius:2px`), `${word} each ${v.by}`),
        avg.size ? h('span', {}, swatch('border-top:2px solid var(--text);height:0'), v.by === 'month' ? `${span}-month average` : '4-quarter average') : null,
        bars.some((b) => b.part) ? h('span', {}, swatch(`background:var(--chart-${key === 'spent' ? 2 : 1});opacity:.22;border-radius:2px`), `part of a ${v.by}`) : null,
        h('span', { class: 'noprint' }, `Click a ${v.by} to see its report.`)),
      H.complete_from && ms[0].month < H.complete_from ? h('p', { class: 'small muted', style: 'margin:0 0 12px' },
        `${H.late_account}’s transactions start in ${monthName(H.complete_from)}, so the paler bars before that are missing its spending (unless it’s new). Import its older history to fill them in.`) : null,
      h('div', { class: 'scroll' }, h('table', {},
        h('thead', {}, h('tr', {}, h('th', {}, 'Year'), h('th', { class: 'num' }, 'Spent'), h('th', { class: 'num' }, 'A month'),
          h('th', { class: 'num' }, 'vs. year before'), h('th', { class: 'num' }, 'Money in a month'), h('th', { class: 'num' }, 'Spent of money in'))),
        h('tbody', {}, yearRows))),
      h('p', { class: 'small muted', style: 'margin:8px 0 0' }, 'Counted as on the rest of this page: what was actually spent, without savings categories (unless you pick one), transfers or hidden transactions. Picking only spending categories leaves money in whole. A part year is compared a month at a time.'));
    onResize(wrap, () => drawHistory(svg, tip, bars, avg, { key, by: v.by, late: H.late_account, sel: [d.start.slice(0, 7), d.end.slice(0, 7)], pick }));
  }
  if (histFiltered(v)) load(); else paint();
  return h('div', { class: 'card', style: 'margin-bottom:14px' }, h('h2', {}, 'Spending over time'), controls, body);
}

function drawHistory(svg, tip, bars, avg, { key, by, late, sel: [selA, selB], pick }) {
  const W = svg.clientWidth || svg.parentNode.clientWidth || 700, Ht = 240, P = { l: 64, r: 14, t: 14, b: 26 };
  svg.setAttribute('viewBox', `0 0 ${W} ${Ht}`);
  svg.setAttribute('height', Ht);
  let hi = Math.max(...bars.map((b) => b.v), 1);
  const step = niceStep(hi);
  hi = Math.ceil(hi / step) * step;
  const slot = (W - P.l - P.r) / bars.length, bw = slot > 6 ? Math.min(slot - 2, 80) : slot * 0.8;
  const x = (i) => P.l + i * slot + (slot - bw) / 2;
  const y = (v) => P.t + (1 - Math.max(0, v) / hi) * (Ht - P.t - P.b);
  const color = `var(--chart-${key === 'spent' ? 2 : 1})`;
  const kids = [];
  const a = bars.findIndex((b) => b.last >= selA), z = bars.map((b) => b.first <= selB).lastIndexOf(true);
  if (a >= 0 && z >= a && !(a === 0 && z === bars.length - 1)) {
    kids.push(svgEl('rect', { x: P.l + a * slot, y: P.t, width: (z - a + 1) * slot, height: Ht - P.t - P.b, fill: 'var(--text)', opacity: '.06' }));
  }
  for (let v = 0; v <= hi + 1; v += step) {
    kids.push(svgEl('line', { x1: P.l, x2: W - P.r, y1: y(v), y2: y(v), stroke: 'var(--line)' }),
      svgEl('text', { x: P.l - 8, y: y(v) + 4, 'text-anchor': 'end', 'font-size': 11, fill: 'var(--muted)' }, money(v, true)));
  }
  const years = bars.filter((b) => b.first.endsWith('-01')).length;
  const every = Math.max(1, Math.ceil(44 / slot));  // year labels that don't run into each other
  bars.forEach((b, i) => {
    kids.push(svgEl('rect', { x: x(i), y: y(b.v), width: Math.max(1, bw), height: Math.max(0, y(0) - y(b.v)), rx: bw >= 6 ? 2 : 0,
      fill: color, opacity: b.part || b.short ? '.22' : '.55' }));
    let label = null;
    if (by === 'year') label = i % every === 0 ? b.key : null;
    else if (by === 'quarter') label = b.key.endsWith('Q1') || i === 0 ? b.key.slice(0, 4) : bars.length <= 12 ? b.key.slice(5) : null;
    else label = b.key.endsWith('-01') ? b.key.slice(0, 4)
      : (i === 0 && years < 2) || (bars.length <= 24 && Number(b.key.slice(5)) % 3 === 1) ? MONTHS[Number(b.key.slice(5)) - 1] : null;
    if (label) kids.push(svgEl('text', { x: P.l + i * slot + slot / 2, y: Ht - 8, 'font-size': 11, 'text-anchor': 'middle',
      fill: /^\d{4}$/.test(label) ? 'var(--text)' : 'var(--muted)' }, label));
  });
  let path = '';
  bars.forEach((b, i) => { if (avg.has(b.key)) path += `${path ? 'L' : 'M'}${P.l + i * slot + slot / 2},${y(avg.get(b.key))}`; });
  if (path) kids.push(svgEl('path', { d: path, fill: 'none', stroke: 'var(--text)', 'stroke-width': 2, 'stroke-linejoin': 'round' }));
  const mark = svgEl('rect', { y: P.t, height: Ht - P.t - P.b, width: slot, fill: 'var(--text)', opacity: '.08', visibility: 'hidden' });
  kids.push(mark);
  const other = key === 'spent' ? ['income', 'Money in'] : ['spent', 'Spent'];
  bars.forEach((b, i) => {
    const hit = svgEl('rect', { x: P.l + i * slot, y: 0, width: slot, height: Ht, fill: 'transparent', style: 'cursor:pointer' });
    const show = () => {
      mark.setAttribute('x', P.l + i * slot); mark.setAttribute('visibility', 'visible');
      const part = b.now ? ' (so far)' : b.part ? ` (from ${monthName(b.first)})` : '';
      fill(tip, h('b', {}, b.name, part), h('div', { class: 'num big' }, money(b.v, true)),
        by !== 'month' ? h('div', { class: 'muted' }, `${money(b.v / b.n, true)} a month`) : null,
        avg.has(b.key) ? h('div', { class: 'muted' }, `Average then ${money(avg.get(b.key), true)}`) : null,
        h('div', { class: 'muted' }, `${other[1]} ${money(b[other[0]], true)}`),
        b.short ? h('div', { class: 'muted' }, `Missing some of ${late}`) : null);
      tip.style.display = 'block';
      tip.style.left = Math.max(0, Math.min(P.l + i * slot + slot + 8, W - 190)) + 'px';
    };
    hit.addEventListener('mouseenter', show);
    hit.addEventListener('touchstart', show, { passive: true });
    hit.addEventListener('mouseleave', () => { tip.style.display = 'none'; mark.setAttribute('visibility', 'hidden'); });
    hit.addEventListener('click', () => pick(b));
    kids.push(hit);
  });
  svg.replaceChildren(...kids);
}

function drawFlow(svg, d) {
  const W = svg.clientWidth || svg.parentNode.clientWidth || 700, narrow = W < 560;
  // Each one opens its transactions for these dates (ids: the categories it stands for).
  const src = d.income.filter((r) => r.amount > 0).map((r) => ({ name: r.name, v: r.amount, color: 'var(--chart-1)', ids: [r.category_id] }));
  // Savings buckets: spent from them comes in beside income (it was set aside before); what's set aside goes out.
  const bList = (k) => d.buckets.filter((b) => b[k] > 0).map((b) => `${b.name} ${money(b[k], true)}`).join(', ');
  if (d.from_buckets > 0) src.push({ name: 'From buckets', v: d.from_buckets, color: 'var(--chart-5)', more: bList('out'), ids: d.buckets.flatMap((b) => b.ids) });
  let dst = d.spending.filter((r) => r.amount > 0).map((r) => ({ name: r.name, v: r.amount, color: 'var(--chart-2)', ids: [r.category_id],
    sub: r.from_bucket > 0 ? (r.from_bucket >= r.amount ? 'from a bucket' : `${money(r.from_bucket, true)} from a bucket`) : '' }));
  if (dst.length > 7) {
    const rest = dst.slice(6).reduce((a, x) => a + x.v, 0);
    dst = dst.slice(0, 6).concat([{ name: `${dst.length - 6} more`, v: rest, color: 'var(--chart-2)', ids: dst.slice(6).flatMap((x) => x.ids) }]);
  }
  if (d.into_buckets > 0) dst.push({ name: 'Into buckets', v: d.into_buckets, color: 'var(--chart-5)', more: bList('into'), href: '#/budget' });
  const savingIds = state.categories.filter((c) => c.savings).map((c) => c.id);
  if (d.saved > 0) dst.push({ name: 'Saved and invested', v: d.saved, color: 'var(--chart-4)', ids: savingIds });
  if (d.left > 0) dst.push({ name: 'Left over', v: d.left, color: 'var(--chart-3)' });
  const inTotal = src.reduce((a, x) => a + x.v, 0), outTotal = dst.reduce((a, x) => a + x.v, 0);
  if (outTotal > inTotal) src.push({ name: 'From savings', v: outTotal - inTotal, color: 'var(--chart-3)' });
  const total = Math.max(inTotal, outTotal);
  if (!total) { svg.replaceChildren(); return; }
  const gap = 6, bw = 12, H = Math.max(260, Math.max(src.length, dst.length) * 40);
  const lw = narrow ? 96 : 150, rw = narrow ? 124 : 210, cx = W / 2 - bw / 2, x0 = lw, x2 = W - rw - bw;
  const k = (H - 20 - gap * (Math.max(src.length, dst.length) - 1)) / total;
  // Small flows still get room for their label, which can make the chart a little taller.
  let bottom = 0;
  const place = (arr) => { let y = 10; return arr.map((x) => { const o = { ...x, y, h: Math.max(2, x.v * k) }; y += Math.max(o.h, 16) + gap; bottom = Math.max(bottom, y); return o; }); };
  const L = place(src), R = place(dst), HH = Math.max(H, bottom + 4), midH = total * k, midY = (HH - midH) / 2;
  const band = (x1, y1, h1, xb, y2, h2, color) => {
    const m = (x1 + xb) / 2;
    return svgEl('path', { d: `M${x1},${y1} C${m},${y1} ${m},${y2} ${xb},${y2} V${y2 + h2} C${m},${y2 + h2} ${m},${y1 + h1} ${x1},${y1 + h1} Z`, fill: color, opacity: '.28' });
  };
  /** A flow, its bar and its labels: a link to its transactions when it has categories behind it. */
  const node = (x, parts) => {
    const go = x.href ? ' · click to see your buckets' : x.ids && x.ids.length ? ' · click to see the transactions' : '';
    const tip = svgEl('title', {}, `${x.name}: ${money(x.v, true)}${x.more ? ` (${x.more})` : ''}${go}`);
    if (!x.href && (!x.ids || !x.ids.length)) return svgEl('g', {}, tip, parts);
    const href = x.href || '#/transactions?' + new URLSearchParams({ start: d.start, end: d.end, category_id: x.ids.join(',') });
    return svgEl('a', { href, class: 'flowlink', 'aria-label': `${x.name}, ${money(x.v, true)}${go ? ': ' + go.slice(3) : ''}` }, tip, parts);
  };
  const kids = [];
  let my = midY;
  for (const x of L) {
    const hh = x.v * k, small = x.h < 22;
    kids.push(node(x, [band(x0 + bw, x.y, x.h, cx, my, hh, x.color),
      svgEl('rect', { x: x0, y: x.y, width: bw, height: x.h, rx: 3, fill: x.color }),
      svgEl('text', { x: x0 - 8, y: x.y + x.h / 2 + (small ? 4 : -2), 'text-anchor': 'end', 'font-size': 12, fill: 'var(--text)' }, x.name,
        small ? svgEl('tspan', { fill: 'var(--muted)', 'font-size': 11 }, ` ${money(x.v, true)}`) : null),
      small ? null : svgEl('text', { x: x0 - 8, y: x.y + x.h / 2 + 12, 'text-anchor': 'end', 'font-size': 11, fill: 'var(--muted)' }, money(x.v, true))]));
    my += hh;
  }
  kids.push(svgEl('rect', { x: cx, y: midY, width: bw, height: midH, rx: 3, fill: 'var(--text)', opacity: '.7' }));
  my = midY;
  for (const x of R) {
    const hh = x.v * k, small = x.h < 22;
    kids.push(node(x, [band(cx + bw, my, hh, x2, x.y, x.h, x.color),
      svgEl('rect', { x: x2, y: x.y, width: bw, height: x.h, rx: 3, fill: x.color }),
      svgEl('text', { x: x2 + bw + 8, y: x.y + x.h / 2 + (small ? 4 : -2), 'font-size': 12, fill: 'var(--text)' }, x.name,
        small ? svgEl('tspan', { fill: 'var(--muted)', 'font-size': 11 }, ` ${money(x.v, true)}`) : null),
      small ? null : svgEl('text', { x: x2 + bw + 8, y: x.y + x.h / 2 + 12, 'font-size': 11, fill: 'var(--muted)' }, `${money(x.v, true)} · ${x.sub || Math.round((x.v / total) * 100) + '%'}`)]));
    my += hh;
  }
  svg.setAttribute('viewBox', `0 0 ${W} ${HH}`);
  svg.setAttribute('height', HH);
  svg.replaceChildren(...kids);
}

/* ================================================================ statement checks (on Accounts) */

/** "$12.34 is missing" or "agrees", for a check from insights.check(). */
function verdictEl(c) {
  if (c.agrees) return h('div', { class: 'verdict good' }, h('b', {}, '✓ It adds up'), h('div', {}, `All ${plural(c.count, 'transaction')} on this statement are in Wealthwright.`));
  // Missing transactions are mostly money out: a card's statement then owes more, a bank's holds less.
  const missing = c.difference > 0 === !!c.is_liability;
  const kids = [h('b', {}, `${money(Math.abs(c.difference))} ${missing ? 'is missing from Wealthwright' : 'doesn’t add up'}`)];
  if (c.gap) {
    kids.push(h('div', {}, `Nothing came in from ${fullDay(c.gap.from)} to ${fullDay(c.gap.to)} (${c.gap.days} days), but this account usually has something every `
      + (c.gap.usual <= 1 ? 'day or two' : `${Math.round(c.gap.usual)} days`) + '. A download probably missed those days.'));
  } else if (c.history_starts) {
    kids.push(h('div', {}, `Wealthwright’s transactions for this account start on ${fullDay(c.history_starts)}, after the statement does, so the earlier ones are missing.`));
  } else {
    kids.push(h('div', {}, missing ? 'Look for a day whose transactions didn’t come in, or one that went into another account.'
      : 'Look for a transaction that came in twice, or one that belongs to another account.'));
  }
  const act = [];
  if (c.gap) {
    act.push(h('a', { class: 'btn primary', href: '#/import?' + new URLSearchParams({ account_id: String(c.account_id), from: c.gap.from, to: c.gap.to }) }, 'Import the missing days'));
  }
  act.push(h('a', { class: 'btn', href: '#/transactions?' + new URLSearchParams({ account_id: String(c.account_id), start: c.start_date, end: c.end_date }) }, 'See the statement’s transactions'));
  kids.push(h('div', { class: 'act' }, act));
  return h('div', { class: 'verdict bad' }, kids);
}

function statementEquation(c) {
  const owed = c.is_liability;
  return h('div', { class: 'eq' },
    h('span', {}, owed ? 'Owed at the start' : 'Balance at the start'), h('span', { class: 'num' }, money(c.opening)),
    h('span', {}, `Change from the ${plural(c.count, 'transaction')} in Wealthwright`), h('span', { class: 'num' }, (c.change > 0 ? '+' : '') + money(c.change)),
    h('span', { class: 'total' }, `Wealthwright says ${owed ? 'owed' : 'held'} on ${dayLabel(c.end_date)}`), h('span', { class: 'num total' }, money(c.wealthwright)),
    h('span', {}, 'The statement says'), h('span', { class: 'num' }, money(c.closing)));
}

/** The Statement checks card on Accounts. Fills itself in. */
function statementsCard() {
  const card = h('div', { class: 'card', style: 'margin-top:14px' }, h('h2', {}, 'Statement checks'), h('p', { class: 'muted small' }, 'Loading…'));
  api('GET', '/api/statements').then((d) => {
    const bad = d.accounts.filter((a) => a.latest && !a.latest.agrees);
    fill(card,
      h('div', { class: 'toolbar', style: 'margin-bottom:4px' }, h('h2', { style: 'margin:0' }, 'Statement checks'), h('span', { class: 'spacer' }),
        btn('Check a statement…', () => statementModal(null), 'primary')),
      h('p', { class: 'muted small', style: 'margin-top:0' }, 'Each statement says what was held or owed when it closed. Wealthwright adds up its own transactions for the same days and checks they agree, so a missed download shows up. Statement PDFs fill this in when you import them.'),
      h('div', { class: 'scroll' }, h('table', {},
        h('thead', {}, h('tr', {}, h('th', {}, 'Account'), h('th', {}, 'Last statement'), h('th', {}, 'Result'), h('th'))),
        h('tbody', {}, d.accounts.map((a) => h('tr', {},
          h('td', {}, h('b', {}, a.account)),
          h('td', {}, a.latest ? `${dayLabel(a.latest.start_date)} to ${fullDay(a.latest.end_date)}` : h('span', { class: 'muted' }, '—')),
          h('td', {}, !a.latest ? h('span', { class: 'muted' }, 'Not checked yet')
            : a.latest.agrees ? h('span', { class: 'pos' }, '✓ Agrees') : h('span', { class: 'neg' }, `${money(Math.abs(a.latest.difference))} doesn’t add up`),
          a.latest ? h('span', { class: 'muted small' }, a.latest.source === 'typed' ? ' · typed in' : ' · from the statement') : null),
          h('td', { class: 'num' }, btn(a.statements ? 'Statements…' : 'Check one…', () => statementModal(a), 'link'))))))),
      bad.map((a) => h('div', { class: 'stmt-detail' }, h('h3', {}, `${a.account}: ${fullDay(a.latest.start_date)} to ${fullDay(a.latest.end_date)}`),
        h('div', { class: 'grid two', style: 'margin:0' }, statementEquation(a.latest), verdictEl(a.latest)))));
  }).catch((e) => card.replaceChildren(h('h2', {}, 'Statement checks'), h('p', { class: 'muted small' }, e.message)));
  return card;
}

/** Type in a statement's dates and balances, and see the past ones for the account. */
async function statementModal(a) {
  const accts = state.accounts.filter((x) => !x.closed && x.track_spending);
  const acct = h('select', { 'aria-label': 'Account' }, h('option', { value: '' }, 'Choose account…'), accts.map((x) => h('option', { value: String(x.id) }, x.name)));
  acct.value = a ? String(a.account_id) : '';
  const start = h('input', { type: 'date' });
  const end = h('input', { type: 'date' });
  const opening = h('input', { class: 'money', inputmode: 'decimal', placeholder: '0.00' });
  const closing = h('input', { class: 'money', inputmode: 'decimal', placeholder: '0.00' });
  const openLbl = h('span'), closeLbl = h('span');
  const result = h('div');
  const past = h('div');
  async function fillFor() {
    const x = acctById(acct.value);
    const owed = x && isLiability(x.type);
    openLbl.textContent = owed ? 'Owed at the start (the previous balance)' : 'Balance at the start';
    closeLbl.textContent = owed ? 'Owed at the end (the new balance)' : 'Balance at the end';
    past.replaceChildren();
    if (!x) return;
    let list = [];
    try { list = (await api('GET', `/api/statements?account_id=${x.id}`)).statements; } catch (e) { return fail(e); }
    if (list.length && !start.value) {  // the next statement starts the day after the last one ended, from its closing balance
      start.value = addDays(list[0].end_date, 1);
      opening.value = dollars(list[0].closing);
    }
    fill(past, list.length ? [h('h3', {}, 'Earlier statements'), h('table', { class: 'small' }, h('tbody', {}, list.map((c) => h('tr', {},
      h('td', {}, `${shortDate(c.start_date)} to ${shortDate(c.end_date)}`), h('td', { class: 'num' }, money(c.closing)),
      h('td', {}, c.agrees ? h('span', { class: 'pos' }, '✓ Agrees') : h('span', { class: 'neg' }, `${money(Math.abs(c.difference))} off`)),
      h('td', { class: 'num' }, btn('Remove', async () => {
        try { await api('DELETE', `/api/statements/${c.id}`); fillFor(); } catch (e) { fail(e); }
      }, 'link'))))))] : []);
  }
  acct.addEventListener('change', () => { start.value = ''; opening.value = ''; fillFor(); });
  fillFor();
  const close = modal('Check a statement', h('div', {},
    h('div', { class: 'form' }, field('Account', acct, 'full'), field('Statement starts', start), field('Statement ends', end),
      field(openLbl, opening), field(closeLbl, closing)),
    h('p', { class: 'muted small' }, 'From the statement’s first page. For a card, use what was owed: the previous balance and the new balance.'),
    result, past), [
    btn('Close', () => close()),
    btn('Check it', async () => {
      try {
        const c = await api('POST', '/api/statements', { account_id: Number(acct.value) || null, start_date: start.value, end_date: end.value,
          opening: toCents(opening.value), closing: toCents(closing.value) });
        result.replaceChildren(statementEquation(c), verdictEl(c));
        fillFor();
      } catch (e) { fail(e); }
    }, 'primary')]);
  $('#modal').addEventListener('close', () => { if (location.hash.startsWith('#/accounts')) render(); }, { once: true });
}

/* ================================================================ moving from another app (on Import) */

const OTHER_APPS = [
  ['monarch', 'Monarch', 'CSV of transactions', ['In Monarch, open Settings, then Data, and choose to download your transactions.', 'It saves a CSV with every account, its categories, tags and notes.', 'Drop it below.']],
  ['ynab', 'YNAB', 'Plan export (zip)', ['In YNAB on the web, open the menu under your plan’s name and choose Export Plan.', 'It saves a zip with the register (your transactions) and the plan.', 'Drop the zip below; Wealthwright reads the register inside.']],
  ['quicken', 'Quicken or Simplifi', 'QIF or CSV', ['Quicken: File, then Export, then QIF file, with all accounts.', 'Simplifi: export your transactions as CSV, then pick its columns once.', 'Drop the file below.']],
  ['mint', 'Mint', 'Your saved CSV', ['Mint closed in 2024. If you saved its transactions.csv before then, use that.', 'Drop it below.']],
  ['copilot', 'Copilot', 'CSV of transactions', ['In Copilot, export your transactions from its settings.', 'Drop the CSV below. If purchases show as money in, tick Flip signs.']],
  ['empower', 'Empower', 'CSV of transactions', ['On Empower’s website, open Transactions and download them as CSV.', 'Drop it below.']],
  ['other', 'Something else', 'Any CSV', ['Any CSV with dates, descriptions and amounts works.', 'You pick which column is which, once; account and category columns are welcome.']],
];

function otherAppsCard() {
  const steps = h('div');
  const tilesEl = h('div', { class: 'apps' });
  const pick = (k) => {
    state.importApp = state.importApp === k ? null : k;
    paint();
  };
  function paint() {
    tilesEl.replaceChildren(...OTHER_APPS.map(([k, n, f]) => h('button', { class: state.importApp === k ? 'on' : '', 'aria-pressed': String(state.importApp === k), onclick: () => pick(k) },
      h('b', {}, n), h('span', {}, f))));
    const app = OTHER_APPS.find((x) => x[0] === state.importApp);
    fill(steps, app ? [h('h3', {}, `Getting the file from ${app[1]}`), h('ol', { class: 'steps' }, app[3].map((s) => h('li', {}, s))),
      h('p', { class: 'muted small', style: 'margin:0' }, 'Accounts are matched by name or their last 4 digits, and categories by name or a best guess you can change before anything is saved. Your rules run first. Charges you already have from your own bank files are skipped, so the overlap is fine.')] : []);
  }
  paint();
  return h('details', { class: 'card', style: 'margin-bottom:14px', open: !!state.importApp || !state.accounts.length },
    h('summary', { style: 'cursor:pointer; font-weight:600' }, 'Moving from another app? Bring your history'),
    h('p', { class: 'muted small' }, 'Accounts, categories, tags and notes come along. Pick where it is now:'),
    tilesEl, steps);
}

/** On Import, from "Import the missing days": which account and dates to download. */
function missingDaysNote(params) {
  const a = acctById(params.get('account_id'));
  if (!a || !params.get('from')) return null;
  const url = typeof siteFor === 'function' ? siteFor(a) : null;
  return h('div', { class: 'alert ok' }, h('b', {}, 'To fill the gap:'),
    h('span', {}, `download ${a.name}’s transactions from ${fullDay(params.get('from'))} to ${fullDay(params.get('to'))} (a few days either side is fine) and drop the file below. Anything already here is skipped.`),
    url ? h('a', { href: url, target: '_blank', rel: 'noopener noreferrer' }, 'Open site ↗') : null);
}

/** The category table for another app's file: each of its categories, and the one here it becomes. */
function categoryMapEl(card, s) {
  const names = Object.entries(s.category_names || {});
  if (!names.length) return null;
  const how = { same: ['pos', '✓ Same name'], guess: ['', 'Best guess: check it'], chosen: ['', 'Your choice'], new: ['muted', 'Nothing like it here: added as new'] };
  return h('details', { class: 'catmap', open: names.some(([, v]) => v.how === 'guess' || v.how === 'new') },
    h('summary', { class: 'small' }, h('b', {}, `Categories in the file (${names.length})`),
      h('span', { class: 'muted' }, ` · ${names.filter(([, v]) => v.how === 'guess').length} guessed, ${names.filter(([, v]) => v.how === 'new').length} new`)),
    h('div', { class: 'scroll' }, h('table', { class: 'small' },
      h('thead', {}, h('tr', {}, h('th', {}, 'In the file'), h('th', {}, 'Becomes'), h('th', {}, 'How it matched'))),
      h('tbody', {}, names.map(([name, v]) => {
        const sel = categorySelect(v.id || '', null, { blank: `New category “${name}”` });
        sel.addEventListener('change', () => { card.category_map = card.category_map || {}; card.category_map[name] = sel.value || 'new'; previewCard(card); });
        return h('tr', {}, h('td', {}, name, h('span', { class: 'muted' }, ` · ${v.count}`)), h('td', {}, sel), h('td', { class: how[v.how][0] }, how[v.how][1]));
      })))));
}
