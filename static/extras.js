'use strict';

/* Add-on cards, the Customize page, teaching the app a bank's files, SimpleFIN sync and the first-time setup.
   Loaded before app.js; the helpers it uses (h, api, modal, ...) are in app.js. */

/* ================================================================ add-on cards */

function cardValue(v, format) {
  if (v == null) return '—';
  if (typeof v === 'number') {
    if (format === 'money' || format === 'cents') return money(Math.round(v), format === 'money');
    if (format === 'percent') return `${Math.round(v)}%`;
    return v.toLocaleString('en-US', { maximumFractionDigits: 2 });
  }
  if (format === 'month' && /^\d{4}-\d{2}$/.test(v)) return monthLabel(v);
  if (format === 'date' && /^\d{4}-\d{2}-\d{2}$/.test(v)) return shortDate(v);
  return String(v);
}

/** A card's result as a node. A chart is added to `charts` as a function to run once the node is on the page. */
function addonCard(c, charts) {
  const box = h('div', { class: 'card' }, h('h2', {}, c.title));
  if (c.error) {
    box.append(h('p', { class: 'muted', style: 'margin:0' }, c.error, ' ', h('a', { href: '#/customize' }, 'Customize')));
    return box;
  }
  const { columns: cols, rows } = c;
  const cell = (r, i) => cardValue(r[i], cols[i].format);
  if (!rows.length || (['number', 'progress'].includes(c.show) && rows[0][0] == null)) {
    box.append(h('p', { class: 'muted', style: 'margin:0' }, c.empty));
  } else if (c.show === 'number') {
    box.append(h('div', { class: 'kpi big' }, h('div', { class: 'value' }, cell(rows[0], 0))));
  } else if (c.show === 'progress') {
    const [v, goal] = rows[0];
    box.append(h('div', { class: 'kpi' }, h('div', { class: 'value' }, cell(rows[0], 0), goal ? h('span', { class: 'muted small', style: 'font-weight:400' }, ` of ${cell(rows[0], 1)}`) : null)),
      goal ? h('div', { class: 'bar' + (v > goal ? ' over' : ''), style: 'margin-top:8px' }, h('i', { style: `width:${Math.max(0, Math.min(100, (v / goal) * 100))}%` })) : '');
  } else if (c.show === 'bars') {
    const max = Math.max(1, ...rows.map((r) => Math.abs(r[1] || 0)));
    box.append(...rows.map((r) => h('div', { class: 'catline' }, h('span', { class: 'ellipsis', title: cell(r, 0) }, cell(r, 0)),
      h('div', { class: 'bar' }, h('i', { style: `width:${(Math.abs(r[1] || 0) / max) * 100}%` })), h('span', { class: 'num' }, cell(r, 1)))));
  } else if ((c.show === 'line' || c.show === 'columns') && window.Chart) {
    const canvas = h('canvas', { role: 'img', 'aria-label': `${c.title}: ${rows.map((r) => cols.map((_, i) => cell(r, i)).join(' ')).join('; ')}` });
    box.append(h('div', { class: 'chart-box' }, canvas));
    charts.push(() => drawCardChart(c, canvas));
  } else {
    const num = cols.map((_, i) => i > 0 && rows.some((r) => typeof r[i] === 'number'));
    box.append(h('div', { class: 'scroll' }, h('table', { class: 'small' },
      h('thead', {}, h('tr', {}, cols.map((k, i) => h('th', { class: num[i] ? 'num' : '' }, k.label)))),
      h('tbody', {}, rows.map((r) => h('tr', {}, cols.map((_, i) => h('td', { class: num[i] ? 'num' : '' }, cell(r, i)))))))));
  }
  if (c.note) box.append(h('p', { class: 'muted small', style: 'margin:8px 0 0' }, c.note));
  return box;
}

function drawCardChart(c, canvas) {
  const colors = ['--chart-1', '--chart-2', '--chart-4'].map(cssVar);
  const line = c.show === 'line';
  const isMoney = ['money', 'cents'].includes(c.columns[1].format);
  const scale = (v, i) => (v == null ? null : ['money', 'cents'].includes(c.columns[i].format) ? v / 100 : v);
  Chart.defaults.color = cssVar('--muted');
  Chart.defaults.font.family = getComputedStyle(document.body).fontFamily;
  const series = c.columns.slice(1).map((k, n) => ({
    label: k.label, data: c.rows.map((r) => scale(r[n + 1], n + 1)), borderColor: colors[n], backgroundColor: colors[n],
    ...(line ? { tension: 0.25, pointRadius: 2, pointHitRadius: 12, borderWidth: 2 } : { borderRadius: 3, maxBarThickness: 34 }) }));
  state.charts.push(new Chart(canvas, {
    type: line ? 'line' : 'bar',
    data: { labels: c.rows.map((r) => cardValue(r[0], c.columns[0].format)), datasets: series },
    options: { maintainAspectRatio: false, interaction: { mode: 'index', intersect: false },
      plugins: { legend: { display: series.length > 1, position: 'bottom', labels: { boxWidth: 10 } },
        tooltip: { callbacks: { label: (t) => `${t.dataset.label}: ${cardValue(c.rows[t.dataIndex][t.datasetIndex + 1], c.columns[t.datasetIndex + 1].format)}` } } },
      scales: { y: { beginAtZero: !line, ticks: { callback: (v) => (isMoney ? COMPACT.format(v) : v) }, grid: { color: cssVar('--line') }, border: { display: false } },
        x: { grid: { display: false }, ticks: { maxRotation: 0, autoSkip: true } } } },
  }));
}

/* ================================================================ customize */

async function copyText(text, said = 'Copied.') {
  try {
    await navigator.clipboard.writeText(text);
    toast(said);
  } catch {  // the browser said no: show it to copy by hand
    const box = h('textarea', { rows: 16, style: 'width:100%' }, text);
    const close = modal('Copy this', box, [btn('Done', () => close(), 'primary')]);
    box.select();
  }
}

function paintSuggestionsBadge() {
  navBadge('customize', state.suggestions, `${state.suggestions} suggestion${state.suggestions === 1 ? '' : 's'} from your AI to review`);
}

/** Show, hide and reorder the parts of the dashboard or the report. */
function partsList(where, parts) {
  const list = h('div', {});
  const save = async () => {
    try { parts = (await api('PUT', `/api/layout/${where}`, { parts })).parts; } catch (e) { fail(e); }
  };
  const move = (i, n) => {
    const [p] = parts.splice(i, 1);
    parts.splice(i + n, 0, p);
    paint();
    const again = list.children[i + n].querySelector(`[data-move="${n}"]`);
    (again.disabled ? list.children[i + n].querySelector('button:not(:disabled)') : again).focus();
    save();
  };
  function paint() {
    list.replaceChildren(...parts.map((p, i) => {
      const cb = h('input', { type: 'checkbox', checked: p.on, onchange: () => { p.on = cb.checked; row.classList.toggle('off', !p.on); save(); } });
      const arrow = (n, sign, words) => h('button', { class: 'icon', 'data-move': String(n), 'aria-label': `Move ${p.title} ${words}`, title: `Move ${words}`,
        disabled: i + n < 0 || i + n >= parts.length, onclick: () => move(i, n) }, sign);
      const row = h('div', { class: 'part' + (p.on ? '' : ' off') },
        h('label', {}, cb, h('span', {}, p.title, p.mine ? h('span', { class: 'badge', style: 'margin-left:6px' }, 'yours') : null,
          p.description ? h('div', { class: 'muted small' }, p.description) : null)),
        arrow(-1, '↑', 'up'), arrow(1, '↓', 'down'));
      return row;
    }));
  }
  paint();
  return list;
}

async function renderCustomize(params) {
  const tab = params.get('show') === 'report' ? 'report' : 'dashboard';
  await refreshMeta();
  const [lay, ai, own] = await Promise.all([api('GET', `/api/layout/${tab}`), api('GET', '/api/assistant'), api('GET', '/api/addons')]);
  const charts = [];
  const tabs = h('div', { class: 'seg' }, [['dashboard', 'Dashboard'], ['report', 'Emailed report']].map(([k, l]) =>
    h('button', { class: tab === k ? 'on' : '', onclick: () => { location.hash = `#/customize?show=${k}`; } }, l)));
  setView(
    h('div', { class: 'head' }, h('h1', {}, 'Customize'), h('span', { class: 'spacer' }),
      tab === 'report' ? btn('Preview the report', () => reportModal()) : h('a', { class: 'btn', href: '#/dashboard' }, 'See the dashboard')),
    ai.waiting.length ? [h('h3', {}, 'Suggested by your AI'), ai.waiting.map((s) => suggestionEl(s, charts))] : null,
    h('div', { class: 'card', style: 'margin-bottom:14px' }, h('div', { class: 'toolbar' }, tabs,
      h('span', { class: 'muted small' }, 'Tick what you want to see and put it in the order you like. Changes save as you go.')), partsList(tab, lay.parts)),
    h('h3', {}, 'Make your own with AI'), makeCardEl(),
    own.addons.length ? [h('h3', {}, 'Your add-ons'), ownAddonsEl(own)] : null,
    h('h3', {}, 'Connect your AI app'), connectorEl(ai));
  charts.forEach((draw) => draw());
}

function suggestionEl(s, charts) {
  const decide = (approve) => async (ev) => {
    ev.target.disabled = true;
    try {
      await api('POST', `/api/assistant/${s.id}`, { approve });
      toast(approve ? 'Done.' : 'Declined. Nothing changed.');
    } catch (e) { fail(e); }
    render();
  };
  return h('div', { class: 'card', style: 'margin-bottom:10px' },
    h('div', { class: 'toolbar', style: 'margin:0' }, h('div', { style: 'flex:1; min-width:220px' },
      s.problem ? h('span', { class: 'neg' }, `This can’t be done any more: ${s.problem}`) : h('b', {}, s.words + '.'),
      h('div', { class: 'muted small' }, `From ${s.source}, ${shortDate(s.at.slice(0, 10))}`)),
      btn('Decline', decide(false)), s.problem ? null : btn('Approve', decide(true), 'primary')),
    s.result ? h('div', { style: 'max-width:560px; margin-top:10px' }, addonCard(s.result, charts)) : null);
}

/** Copy instructions for any AI, paste its answer back, see it, add it. */
function makeCardEl(replace = null) {
  const want = h('textarea', { rows: 2, placeholder: 'What do you want to see? For example: “How much we spend on groceries each week, with a line for the average.”' });
  const paste = h('textarea', { rows: 5, placeholder: 'Paste the AI’s answer here' });
  const preview = h('div', {});
  const tryIt = async () => {
    preview.replaceChildren();
    try {
      const r = await api('POST', '/api/addons/check', { text: paste.value });
      if (r.kind !== 'card') throw new Error('That’s a bank layout. Add it from the Import page, with one of the bank’s files.');
      const charts = [];
      preview.append(h('p', { class: 'muted small' }, 'This is how it looks with your real numbers:'), h('div', { style: 'max-width:560px' }, addonCard(r.result, charts)),
        h('div', { class: 'toolbar', style: 'margin:10px 0 0' }, btn('Add it', async () => {
          try {
            await api('POST', '/api/addons', { text: paste.value, replace });
            toast(`Added “${r.name}” to your ${r.addon.where.join(' and ')}.`);
            render();
          } catch (e) { fail(e); }
        }, 'primary')));
      charts.forEach((draw) => draw());
    } catch (e) {
      preview.append(h('div', { class: 'alert', style: 'margin-top:10px' }, h('b', {}, 'Not yet.'), h('span', {}, e.message),
        h('span', { style: 'margin-left:auto' }, btn('Copy this for your AI', () => copyText(`The app said: ${e.message}\n\nPlease fix it and send the whole JSON again.`)))));
    }
  };
  return h('div', { class: 'card', style: 'margin-bottom:14px' },
    h('p', { style: 'margin-top:0' }, 'Ask Claude, ChatGPT or any other AI for a new card. It gets instructions and your category names, never your transactions, amounts or accounts.'),
    h('div', { class: 'form steps' },
      h('div', { class: 'full' }, h('b', {}, '1. Say what you want'), want),
      h('div', { class: 'full' }, h('b', {}, '2. Give your AI the instructions'), h('div', {}, btn('Copy the instructions', async () => {
        try {
          const g = await api('GET', '/api/guide/cards');
          copyText(`${g.text}\n\n## What I want\n\n${want.value.trim() || 'Ask me what I’d like to see.'}\n`, 'Copied. Paste it into a chat with your AI.');
        } catch (e) { fail(e); }
      }))),
      h('div', { class: 'full' }, h('b', {}, '3. Paste what it gives you'), paste, h('div', { style: 'margin-top:6px' }, btn('Try it', tryIt)))),
    preview);
}

function ownAddonsEl(own) {
  return h('div', { class: 'card', style: 'margin-bottom:14px' },
    h('table', {}, h('tbody', {}, own.addons.map((a) => h('tr', {},
      h('td', {}, a.title || (a.addon && (a.addon.title || a.addon.name)) || a.id, a.error ? h('div', { class: 'neg small' }, a.error) : null),
      h('td', { class: 'muted small' }, a.addon ? (a.addon.type === 'bank' ? 'Bank file layout' : 'Card') : ''),
      h('td', { class: 'num' }, a.addon ? btn('Copy to share', () => copyText(JSON.stringify(a.addon, null, 2), 'Copied. It holds no numbers, only how to draw or read them.'), 'link') : null,
        btn('Delete', async () => {
          if (!confirm(`Delete ${a.addon ? a.addon.title || a.addon.name : a.id}?`)) return;
          try { await api('DELETE', `/api/addons/${encodeURIComponent(a.id)}`); render(); } catch (e) { fail(e); }
        }, 'link')))))),
    h('p', { class: 'muted small', style: 'margin:8px 0 0' }, 'Someone gave you one? Paste it into step 3 above. Add-ons can only read numbers to show them; they can’t run programs or change anything. Kept in ', h('code', {}, own.folder), '.'));
}

const ACCESS_NAMES = { off: 'Off', setup: 'Setup only', totals: 'Totals', full: 'Everything' };

function connectorEl(ai) {
  const details = h('div', {});
  const paint = () => {
    if (ai.access === 'off') return details.replaceChildren();
    const cfg = JSON.stringify({ mcpServers: { wealthwright: { command: ai.python, args: [ai.server, '--db', ai.db] } } }, null, 2);
    const cmd = `claude mcp add wealthwright -- "${ai.python}" "${ai.server}" --db "${ai.db}"`;
    details.replaceChildren(h('div', { style: 'margin-top:12px' },
      h('p', { style: 'margin:0 0 6px' }, h('b', {}, 'Claude Desktop: '), 'Settings → Developer → Edit Config. Put this in the file (next to anything already under “mcpServers”), save, then quit and reopen Claude.'),
      h('pre', { class: 'code' }, cfg), btn('Copy', () => copyText(cfg)),
      h('p', { style: 'margin:14px 0 6px' }, h('b', {}, 'Claude Code: '), 'run this once in a terminal.'),
      h('pre', { class: 'code' }, cmd), btn('Copy', () => copyText(cmd)),
      h('p', { class: 'muted small', style: 'margin:10px 0 0' }, 'Other AI apps that support MCP servers take the same command. Then just ask, for example: “Look at my budget app and suggest a savings bucket for holidays.”')));
  };
  const radios = Object.entries(ai.levels).map(([k, words]) => {
    const r = h('input', { type: 'radio', name: 'ai-access', checked: ai.access === k, onchange: async () => {
      try { ai.access = (await api('PUT', '/api/assistant', { access: k })).access; toast(k === 'off' ? 'Turned off.' : 'Saved.'); paint(); } catch (e) { fail(e); }
    } });
    return h('label', { class: 'check', style: 'align-items:flex-start' }, r, h('span', {}, h('b', {}, ACCESS_NAMES[k]), h('div', { class: 'muted small' }, words)));
  });
  paint();
  return h('div', { class: 'card' },
    h('p', { style: 'margin-top:0' }, 'Optional. Let an AI app on this computer, such as Claude, make suggestions here directly instead of by copy and paste. It can only suggest: you approve each change at the top of this page before anything happens.'),
    h('div', { style: 'display:grid; gap:8px' }, h('b', {}, 'What your AI can see'), radios),
    h('p', { class: 'muted small', style: 'margin:8px 0 0' }, 'Whatever it sees goes to the company that runs your AI, under your own account with them.'), details);
}

/* ================================================================ teaching it a bank */

/** How to teach it a bank, with a button that starts. Open on the setup guide, folded on Import. */
function teachHelp(open) {
  const input = h('input', { type: 'file', accept: '.csv,.txt,.pdf', class: 'hidden', onchange: () => { if (input.files[0]) teachFile(input.files[0]); input.value = ''; } });
  const line = (label, text) => h('div', {}, h('div', { class: 'muted small' }, label), h('pre', { class: 'code', style: 'margin:2px 0 0' }, text));
  return h('details', { class: 'card', style: 'margin:14px 0', open },
    h('summary', { style: 'cursor:pointer; font-weight:600' }, 'Teach it another bank’s files'),
    h('p', {}, 'Most banks work without this: QFX and OFX files always do, and for a CSV you just say which column is which. Do this when your bank ', h('b', {}, 'only gives you PDF statements'), ', or a file comes out wrong.'),
    h('p', {}, 'You teach it once per bank, with help from any AI chat, such as Claude or ChatGPT. It takes about 5 minutes.'),
    h('ol', { style: 'padding-left:20px; display:grid; gap:8px' },
      h('li', {}, h('b', {}, 'Choose one of that bank’s files'), ' with the button below. If Wealthwright can already read it, it says so and you’re done.'),
      h('li', {}, h('b', {}, 'Check the private copy.'), ' Wealthwright makes a copy on this computer that hides your numbers, names and shops. Your AI only sees that:',
        h('div', { class: 'grid two', style: 'margin:6px 0 0; grid-template-columns:repeat(auto-fit, minmax(200px, 1fr))' }, line('In your file', '03/14  MAPLE ST BAKERY 552   45.10'), line('What your AI sees', '99/99  XXXXX XX XXXXXX 999   99.99'))),
      h('li', {}, h('b', {}, 'Copy it into a chat with your AI'), ', then paste its answer back here. The question is written for you.'),
      h('li', {}, h('b', {}, 'Check what it found.'), ' Wealthwright tries the answer on your real file and lists the transactions. If something’s off, one button copies what to tell your AI.')),
    h('p', { class: 'muted small' }, 'From then on, that bank’s files read by themselves.'),
    btn('Choose a file to teach it', () => input.click()), input);
}

async function teachFile(file) {
  const card = await addFile(file);
  const p = card.preview;
  const show = () => { const box = $('#cards'); if (box) box.scrollIntoView({ behavior: 'smooth', block: 'start' }); };
  if (!card.error && (p.unknown || p.unsure)) return teachModal(card);
  show();
  if (card.error) return;  // the card says what's wrong
  if (p.needs_mapping) return toast('This one doesn’t need teaching: say which column is which. If that doesn’t work, click “Teach it this bank” on it.', { timeout: 9000 });
  toast('Wealthwright can already read this one. Check it and click its Import button.', { timeout: 9000 });
}

/** Mask a file, give it to an AI, paste the layout back, and check it on the real file here. */
async function teachModal(card) {
  let masked;
  const file = { filename: card.name, content: card.content };
  try { masked = await api('POST', '/api/bank-layouts/mask', file); } catch (e) { return fail(e); }
  if (!masked.text.trim()) return toast('This PDF is a picture, so there’s no text to read. Ask the bank’s site for a CSV or QFX file instead.', { error: true, timeout: 9000 });
  const text = h('textarea', { rows: 10, class: 'mono', spellcheck: 'false', 'aria-label': 'The file with everything personal hidden' }, masked.text);
  const paste = h('textarea', { rows: 5, placeholder: 'Paste the AI’s answer here' });
  const result = h('div', {});
  const ok = h('input', { type: 'checkbox', onchange: () => { copy.disabled = !ok.checked; } });
  const copy = btn('Copy for your AI', async () => {
    try {
      const g = await api('GET', '/api/guide/banks');
      copyText(`${g.text}\n\n## The masked file\n\nFile name: ${masked.name}\nKind: ${masked.kind}\n\n\`\`\`\n${text.value}\n\`\`\`\n`, 'Copied. Paste it into a chat with your AI.');
    } catch (e) { fail(e); }
  }, 'primary');
  copy.disabled = true;
  const tryIt = async () => {
    result.replaceChildren(h('p', { class: 'muted small' }, 'Trying it on the real file…'));
    try {
      const r = await api('POST', '/api/bank-layouts/test', { ...file, text: paste.value });
      const back = `I tried your layout on the real file. ${r.feedback}\n\nPlease fix it and send the whole JSON again.`;
      const keep = btn(r.ok ? 'Looks right, use it' : 'Use it anyway', async () => {
        try {
          await api('POST', '/api/addons', { text: paste.value });
          close();
          toast(`Saved. Files like this one now read by themselves.`);
          previewCard(card);
        } catch (e) { fail(e); }
      }, r.ok ? 'primary' : '');
      result.replaceChildren(
        h('div', { class: 'alert' + (r.ok ? ' ok' : '') }, h('b', {}, r.found ? `Found ${r.found} transaction${r.found === 1 ? '' : 's'}` : 'Nothing found'),
          h('span', {}, r.checked ? 'They add up to the statement’s own balances.' : r.warnings.join(' ') || 'Compare a few with the file before using it.')),
        r.rows.length ? h('div', { class: 'table-wrap scroll', style: 'max-height:220px' }, h('table', { class: 'small' }, h('tbody', {}, r.rows.map((x) => h('tr', {},
          h('td', {}, shortDate(x.date)), h('td', {}, x.description), h('td', { class: 'num' }, amountEl(x.amount))))))) : '',
        r.balance ? h('p', { class: 'small' }, `Balance ${money(r.balance.amount)} on ${shortDate(r.balance.date)}`) : '',
        h('div', { class: 'toolbar', style: 'margin:10px 0 0' }, r.found ? keep : null,
          btn('Something’s wrong: copy what to tell your AI', () => copyText(back, 'Copied. It has no real numbers or names in it.'))));
    } catch (e) {
      result.replaceChildren(h('div', { class: 'alert' }, h('b', {}, 'Not yet.'), h('span', {}, e.message),
        h('span', { style: 'margin-left:auto' }, btn('Copy this for your AI', () => copyText(`The app said: ${e.message}\n\nPlease fix it and send the whole JSON again.`)))));
    }
  };
  const close = modal('Teach it this bank’s files', h('div', { class: 'steps' },
    h('p', { style: 'margin-top:0' }, 'An AI can work out how this bank lays out its files. The file itself stays here: your AI only gets the version below, where every digit is a 9 and names, shops and other words are X’s.'),
    h('div', {}, h('b', {}, '1. Check what your AI will see'), text,
      h('label', { class: 'check', style: 'margin:6px 0' }, ok, 'I’ve looked through it and there’s nothing private left (you can edit it)'), h('div', {}, copy)),
    h('div', {}, h('b', {}, '2. Ask your AI'), h('p', { style: 'margin:0' }, 'Open a new chat in ', ['Claude', 'https://claude.ai/new', 'ChatGPT', 'https://chatgpt.com'].reduce((out, x, i, all) => (i % 2 ? out : [...out, i ? ' or ' : '', h('a', { href: all[i + 1], target: '_blank', rel: 'noopener noreferrer' }, `${x} ↗`)]), []), ', or any AI you use. Paste, send, and wait for a block of code that starts with {.')),
    h('div', {}, h('b', {}, '3. Paste its answer'), paste, h('div', { style: 'margin-top:6px' }, btn('Try it on the real file', tryIt)), result)),
  [btn('Close', () => close())]);
}

/* ================================================================ SimpleFIN */

async function paintSimplefin(box, opts = {}) {
  let d;
  try { d = await api('GET', '/api/simplefin'); } catch { return box.replaceChildren(); }
  const again = () => paintSimplefin(box, opts);
  if (!d.connected) {
    const token = h('input', { placeholder: 'Setup token', autocomplete: 'off', style: 'flex:1; min-width:220px' });
    return box.replaceChildren(h('details', { class: 'card', style: 'margin-bottom:14px', open: !!opts.open },
      h('summary', { style: 'cursor:pointer; font-weight:600' }, 'Automatic bank sync (optional, paid)'),
      h('p', { class: 'small' }, 'SimpleFIN Bridge is a separate service, about $15 a year paid to them, that fetches balances and transactions from most US banks. It can read them but can’t move money, and your bank passwords never come here. Downloading files stays free and works just as well.'),
      h('ol', { class: 'small' },
        h('li', {}, 'Sign up at ', h('a', { href: 'https://beta-bridge.simplefin.org', target: '_blank', rel: 'noopener noreferrer' }, 'SimpleFIN Bridge ↗'), ' and connect your banks there.'),
        h('li', {}, 'On their site, add an app connection and copy the setup token it shows.'),
        h('li', {}, 'Paste it here. It works once.')),
      h('div', { class: 'toolbar', style: 'margin:0' }, token, btn('Connect', async (ev) => {
        ev.target.disabled = true;
        try { await api('POST', '/api/simplefin/connect', { token: token.value }); opts.open = true; toast('Connected. Now match the accounts.'); again(); } catch (e) { fail(e); ev.target.disabled = false; }
      }, 'primary'))));
  }
  const unmatched = d.accounts.filter((a) => !a.account_id && !a.skip).length;
  const picks = d.accounts.map((a) => {
    const sel = h('select', { 'aria-label': `Where ${a.name} goes` }, h('option', { value: '' }, 'Choose…'), h('option', { value: 'new' }, 'Add as a new account'),
      h('option', { value: 'skip' }, 'Don’t sync'), state.accounts.filter((x) => !x.closed).map((x) => h('option', { value: String(x.id) }, x.name)));
    sel.value = a.account_id ? String(a.account_id) : a.skip ? 'skip' : a.guess_id ? String(a.guess_id) : state.accounts.length ? '' : 'new';
    return { a, sel };
  });
  const sync = async () => {
    const r = await api('POST', '/api/simplefin/sync', { force: true });
    await refreshMeta();
    toast(r.parts.length ? `Synced. ${r.parts.join('. ')}.` : r.ran ? 'Synced. Nothing new.' : 'Match an account first.');
  };
  box.replaceChildren(h('details', { class: 'card', style: 'margin-bottom:14px', open: unmatched > 0 || !!opts.open || !!d.note },
    h('summary', { style: 'cursor:pointer; font-weight:600' }, 'Automatic bank sync · ',
      h('span', { style: 'font-weight:400' }, d.last ? `last synced ${shortDate(d.last.slice(0, 10))} ${d.last.slice(11, 16)}` : 'connected')),
    d.note ? h('div', { class: 'alert', style: 'margin-top:10px' }, h('b', {}, 'SimpleFIN says:'), h('span', {}, d.note)) : null,
    h('p', { class: 'small' }, 'It syncs when you open the app, a few times a day at most. Anything that might be a duplicate waits for your look on this page.'),
    h('table', { class: 'small' }, h('tbody', {}, picks.map(({ a, sel }) => h('tr', {}, h('td', {}, h('b', {}, a.name), h('div', { class: 'muted' }, a.bank)), h('td', {}, '→'), h('td', {}, sel))))),
    h('div', { class: 'toolbar', style: 'margin:10px 0 0' }, btn(unmatched ? 'Save and sync' : 'Sync now', async (ev) => {
      ev.target.disabled = true;
      try {
        await api('PUT', '/api/simplefin/accounts', { accounts: picks.filter((p) => p.sel.value).map((p) => ({ id: p.a.id, to: p.sel.value })) });
        await sync();
        render();
      } catch (e) { fail(e); again(); }
    }, 'primary'),
    btn('Disconnect', async () => {
      if (!confirm('Disconnect SimpleFIN? What it already brought in stays. To stop paying, cancel on their site too.')) return;
      try { await api('DELETE', '/api/simplefin'); again(); } catch (e) { fail(e); }
    }, 'link'))));
}

let lastSyncTry = 0;
/** Ask the server to sync if it's due (it decides). Called when the app opens or comes back into view. */
async function autoSync() {
  if (state.demo || Date.now() - lastSyncTry < 30 * 60000) return;
  lastSyncTry = Date.now();
  let r;
  try { r = await api('POST', '/api/simplefin/sync', {}); } catch (e) { return fail(e); }
  if (!r.added && !r.held) return;
  toast(`Bank sync: ${r.parts.join('. ')}.`, r.held ? { action: { label: 'Review', fn: () => { location.hash = '#/import'; } } } : {});
  await refreshMeta();
  if (!$('#modal').open) render();
}

/* ================================================================ first-time setup */

const SETUP_STEPS = [['you', 'Welcome'], ['accounts', 'Accounts'], ['transactions', 'Transactions'], ['sort', 'Sort spending'],
  ['rules', 'Rules'], ['budgets', 'Budgets'], ['report', 'Report'], ['look', 'Finish']];

const setupDone = (s) => ({ you: !!s.voice, accounts: s.accounts > 0, transactions: s.transactions > 0,
  sort: s.transactions > 0 && !s.uncategorized, rules: s.rules > 0, budgets: s.budgets > 0,
  report: s.report_choice === 'auto' ? s.auto_send : !!s.report_choice, look: s.done });

/** On the dashboard until setup is finished: how far along you are. */
function gettingStartedEl(s) {
  const done = setupDone(s);
  const left = SETUP_STEPS.filter(([k]) => !done[k]);
  const next = (left.find(([k]) => k !== 'you') || ['look'])[0];
  return h('div', { class: 'card', style: 'margin-bottom:14px' },
    h('div', { class: 'toolbar', style: 'margin:0' }, h('h2', { style: 'margin:0' }, 'Getting started'),
      h('span', { class: 'muted small' }, `${SETUP_STEPS.length - left.length} of ${SETUP_STEPS.length} done`), h('span', { class: 'spacer' }),
      btn('Hide', async () => { try { await api('PUT', '/api/settings', { setup_done: '1' }); await refreshMeta(); render(); } catch (e) { fail(e); } }, 'link'),
      btn('Continue', () => { location.hash = `#/setup?step=${next}`; }, 'primary')),
    h('div', { class: 'setup-steps', style: 'margin:10px 0 0' }, SETUP_STEPS.map(([k, label]) =>
      h('a', { href: `#/setup?step=${k}`, class: done[k] ? 'done' : '' }, done[k] ? '✓ ' : '', label))));
}

async function renderSetup(params) {
  const gmail = params.get('gmail');
  if (gmail) {  // back from Google sign-in
    history.replaceState(null, '', '#/setup?step=report');
    gmail === 'connected' ? toast('Gmail connected.') : toast(gmail, { error: true, timeout: 12000 });
  }
  await refreshMeta();
  const s = await api('GET', '/api/setup');
  const done = setupDone(s);
  const step = SETUP_STEPS.some(([k]) => k === params.get('step')) ? params.get('step') : 'you';
  const at = SETUP_STEPS.findIndex(([k]) => k === step);
  const go = (n) => { location.hash = `#/setup?step=${SETUP_STEPS[at + n][0]}`; window.scrollTo(0, 0); };
  const { title, intro, body, next, skip } = await SETUP[step](s);
  const nextBtn = btn(next && next.label || 'Next', async (ev) => {
    ev.target.disabled = true;
    try {
      if (next && next.run && (await next.run()) === false) { ev.target.disabled = false; return; }
      if (at < SETUP_STEPS.length - 1) go(1);
    } catch (e) { fail(e); ev.target.disabled = false; }
  }, 'primary');
  setView(h('div', { class: 'setup' },
    h('nav', { class: 'setup-steps', 'aria-label': 'Setup steps' }, SETUP_STEPS.map(([k, label], i) =>
      h('a', { href: `#/setup?step=${k}`, class: (k === step ? 'on ' : '') + (done[k] ? 'done' : ''), 'aria-current': k === step ? 'step' : null },
        done[k] && k !== step ? '✓ ' : `${i + 1}. `, label))),
    h('h1', {}, title), h('p', { class: 'intro' }, intro), body,
    h('div', { class: 'setup-foot' }, at ? btn('Back', () => go(-1)) : null, h('span', { class: 'spacer' }),
      skip ? btn(skip, () => go(1), 'link') : null, nextBtn)));
  if (step === 'transactions') { paintCards(); paintSimplefin($('#sf-box')); }
}

const SETUP = {
  async you(s) {
    const name = h('input', { value: s.household, placeholder: 'For example: The Garcia Family', maxlength: 60 });
    const voice = h('div', { style: 'display:flex; gap:18px' }, [['i', 'Just me'], ['we', 'More than one of us']].map(([v, l]) =>
      h('label', { class: 'check' }, h('input', { type: 'radio', name: 'voice', value: v, checked: (s.voice || 'i') === v }), l)));
    return {
      title: 'Welcome', intro: 'A few short steps and you’ll see where your money goes. It takes about 20 minutes, you can stop any time, and it picks up where you left off.',
      body: h('div', {},
        h('div', { class: 'card', style: 'margin-bottom:14px' }, h('b', {}, 'Your money stays with you'),
          h('p', { style: 'margin:6px 0 0' }, 'Everything is kept in one file on this computer. There’s no account to make, nothing is sent to us, and it never asks for a bank password.')),
        h('div', { class: 'card form' }, field('A name for your budget (optional; it heads your reports)', name, 'full'),
          h('div', { class: 'full' }, h('div', { class: 'muted small', style: 'margin-bottom:6px' }, 'Who is it for?'), voice))),
      next: { label: 'Get started', run: () => api('PUT', '/api/settings', { household: name.value.trim(), report_voice: voice.querySelector('input:checked').value }) },
    };
  },

  async accounts() {
    const rows = [];
    const list = h('div', {});
    const add = (type, place) => {
      const r = { type: h('select', { 'aria-label': 'Type' }, state.accountTypes.map(([k, l]) => h('option', { value: k }, l))),
        name: h('input', { placeholder: place || 'Name', 'aria-label': 'Name' }), last4: h('input', { placeholder: 'Last 4 digits', 'aria-label': 'Last 4 digits', inputmode: 'numeric', maxlength: 20 }),
        bal: h('input', { placeholder: 'Balance today', 'aria-label': 'Balance today', inputmode: 'decimal' }) };
      r.type.value = type;
      r.el = h('div', { class: 'acct-row' }, r.type, r.name, r.last4, r.bal);
      const words = () => { r.bal.placeholder = isLiability(r.type.value) ? 'Owed today' : 'Balance today'; };
      r.type.addEventListener('change', words);
      words();
      rows.push(r);
      list.append(r.el);
      return r;
    };
    const have = state.accounts.filter((a) => !a.closed);
    if (!have.length) { add('checking', 'Like “Chase Checking”'); add('savings', 'Like “Ally Savings”'); add('credit_card', 'Like “Amex Gold”'); } else add('checking');
    return {
      title: 'Add your accounts', intro: 'Start with the ones you spend from: checking and credit cards. Savings, investments and loans give you your net worth. Leave a row empty to skip it.',
      body: h('div', {},
        have.length ? h('div', { class: 'card', style: 'margin-bottom:14px' }, h('b', {}, `${have.length} added`), have.map((a) => h('div', { class: 'catline recent', style: 'grid-template-columns:1fr auto auto' },
          h('span', {}, a.name, h('span', { class: 'muted small' }, ` · ${typeLabel(a.type)}`)), h('span', { class: 'num' }, money(a.balance)), btn('Edit', () => accountModal(a), 'link')))) : null,
        h('div', { class: 'card' }, list, btn('+ Another', () => add('credit_card').name.focus(), 'link'),
          h('p', { class: 'muted small', style: 'margin:8px 0 0' }, 'The last 4 digits let downloaded files find the right account by themselves. For Venmo, put your @username there. Enter what you owe on cards and loans as a plain number.'))),
      next: { run: async () => {
        for (const r of rows) {
          if (!r.name.value.trim()) {
            if (r.bal.value.trim() || r.last4.value.trim()) { toast('One account has no name yet.', { error: true }); r.name.focus(); return false; }
            continue;
          }
          const c = r.bal.value.trim() ? toCents(r.bal.value) : null;
          if (r.bal.value.trim() && c == null) { toast(`The balance for ${r.name.value} isn’t a number.`, { error: true }); r.bal.focus(); return false; }
          await api('POST', '/api/accounts', { name: r.name.value.trim(), type: r.type.value, external_id: r.last4.value.trim(), institution: '',
            track_spending: SPENDING_TYPES.includes(r.type.value), ...(c == null ? {} : { balance: isLiability(r.type.value) ? Math.abs(c) : c, balance_date: state.today }) });
          r.name.value = r.bal.value = r.last4.value = '';  // saved: going on after a problem further down won't add it twice
        }
        await refreshMeta();
        if (!state.accounts.length) { toast('Add at least one account, or choose Skip for now.'); return false; }
      } }, skip: 'Skip for now',
    };
  },

  async transactions(s) {
    let warned = false;
    const input = h('input', { type: 'file', multiple: true, accept: '.csv,.ofx,.qfx,.qbo,.txt,.pdf', class: 'hidden', onchange: () => { addFiles(input.files); input.value = ''; } });
    const drop = dropZone(input);
    const inbox = await api('GET', '/api/inbox').catch(() => null);
    const watch = inbox && h('input', { type: 'checkbox', checked: inbox.enabled, disabled: !!state.demo, onchange: async () => {
      try { await api('PUT', '/api/inbox/settings', { enabled: watch.checked }); toast(watch.checked ? 'On. Files you download from a bank import by themselves.' : 'Off.'); } catch (e) { fail(e); watch.checked = !watch.checked; }
    } });
    return {
      title: 'Bring in your transactions', intro: 'Download the last 3 to 12 months from each bank’s website and drop the files here. More history means better budgets.',
      body: h('div', {}, s.transactions ? h('div', { class: 'alert ok' }, h('b', {}, `${s.transactions.toLocaleString()} transactions in`), h('span', {}, 'Add files for your other accounts, or go on.')) : null,
        h('div', { class: 'card', style: 'margin-bottom:14px' }, h('b', {}, 'Where to find the files'),
          h('ul', { style: 'margin:6px 0 0; padding-left:20px' }, h('li', {}, 'Sign in to the bank and open the account. Look for ', h('b', {}, 'Download'), ' or ', h('b', {}, 'Export'), ' near the list of transactions.'),
            h('li', {}, 'Choose ', h('b', {}, 'QFX, OFX or Quicken'), ' if it’s offered, otherwise ', h('b', {}, 'CSV'), '.'),
            h('li', {}, 'Getting the same days twice is fine: duplicates are skipped.'))),
        drop, input, h('div', { id: 'cards', style: 'margin-top:14px' }), importHelp(), teachHelp(true),
        inbox ? h('div', { class: 'card', style: 'margin:14px 0' }, h('label', { class: 'check' }, watch, 'From now on, pick up bank files from my Downloads folder by itself'),
          h('p', { class: 'muted small', style: 'margin:6px 0 0' }, 'It only opens files that look like bank downloads, and never changes or moves them.')) : null,
        h('div', { id: 'sf-box' })),
      next: { run: async () => {
        const open = state.cards.filter((c) => c.preview && c.preview.sections.some((x) => !c.done[x.index]));
        if (!open.length || warned) return true;
        warned = true;
        $('#cards').scrollIntoView({ behavior: 'smooth' });
        toast(`${open[0].name} isn’t in yet: click its Import button. To go on without it, click Next again.`, { timeout: 9000 });
        return false;
      } }, skip: null,
    };
  },

  async sort(s) {
    const rows = s.shops.map((p) => {
      const key = ruleKey(p.description || p.payee);
      const sel = categorySelect('', null, { blank: 'Choose…' });
      return { p, key, sel, el: h('div', { class: 'catline', style: 'grid-template-columns:minmax(120px,1fr) auto minmax(150px,220px)' },
        h('span', { class: 'ellipsis', title: p.description || p.payee }, p.payee, h('div', { class: 'muted small' }, `${p.count} time${p.count === 1 ? '' : 's'}`)), amountEl(p.total), sel) };
    });
    return {
      title: 'Sort your spending', intro: s.uncategorized ? `${s.uncategorized.toLocaleString()} transactions don’t have a category yet. Pick one for the shops you use most. Each pick becomes a rule, so new ones sort themselves.`
        : s.transactions ? 'Everything has a category. Nothing to do here.' : 'Once you’ve brought in transactions, this is where you tell it which shop is groceries and which is gas.',
      body: rows.length ? h('div', { class: 'card' }, rows.map((r) => r.el), h('p', { class: 'muted small', style: 'margin:10px 0 0' }, 'Leave the ones that could be anything (like Amazon or Venmo). You can sort those one at a time on the Transactions page, and change categories on Rules & categories.')) : null,
      next: rows.length ? { label: 'Save', run: async () => {
        const picked = rows.filter((r) => r.sel.value);
        if (!picked.length) return true;
        let n = 0;
        for (const r of picked) n += (await api('POST', '/api/rules', { match_text: r.key, category_id: Number(r.sel.value), apply: 'uncategorized' })).applied;
        toast(`Sorted ${n} transaction${n === 1 ? '' : 's'}.`);
        const now = await api('GET', '/api/setup');
        if (now.uncategorized && now.uncategorized < s.uncategorized) { render(); return false; }  // the next busiest shops
        return true;
      } } : {}, skip: rows.length ? 'Go on' : null,
    };
  },

  async budgets(s) {
    const open = async () => { try { budgetsFromAverages((await api('GET', `/api/budget?month=${thisMonth()}`)).rows, thisMonth()); } catch (e) { fail(e); } };
    const card = (title, text) => h('div', { class: 'card' }, h('b', {}, title), h('p', { class: 'muted small', style: 'margin:4px 0 0' }, text));
    return {
      title: 'Set your budgets', intro: 'Start from what you really spend. It fills in your average of the last 3 months, and you change what you like.',
      body: h('div', {}, s.budgets ? h('div', { class: 'alert ok' }, h('b', {}, `${s.budgets} budget${s.budgets === 1 ? '' : 's'} set`), h('span', {}, 'You can change them any time on the Budget page.')) : null,
        h('div', { class: 'card', style: 'margin-bottom:14px' }, btn('Suggest budgets from my spending', open, s.budgets ? '' : 'primary')),
        h('h3', {}, 'Good to know for later'), h('div', { class: 'grid two' },
          card('Savings buckets', 'For costs that come now and then, like travel or car repairs: set aside a little every month, and spend from the bucket when it comes.'),
          card('Seasonal budgets', 'For bills that change through the year, like heating: a different amount for each month.')),
        h('p', { class: 'muted small' }, 'Both are on the Budget page, with the small button next to each category.')),
      next: {}, skip: null,
    };
  },

  async rules(s) {
    const rules = await api('GET', '/api/rules');
    const cat = (name) => (state.categories.find((c) => c.name === name) || {}).id;
    const add = (r) => ruleModal(r, () => render());
    const idea = (title, text, r) => h('div', { class: 'card' }, h('b', {}, title),
      h('p', { class: 'muted small', style: 'margin:4px 0 8px' }, text), btn('Start from this one', () => add(r), 'link'));
    const does = (r) => [r.uncategorize ? 'leave for you to sort' : r.category_id ? catLabel(catById(r.category_id)) : null,
      r.rename_to && `rename to “${r.rename_to}”`, r.hide && 'hide'].filter(Boolean).join(' · ');
    return {
      title: 'Let rules do the sorting', intro: 'A rule says: when the bank’s description contains this, do that. Rules run on every file you bring in, so most new transactions are sorted before you see them.',
      body: h('div', {},
        h('div', { class: s.rules ? 'alert ok' : 'alert' }, h('b', {}, s.rules ? `${s.rules} rule${s.rules === 1 ? '' : 's'} of your own` : 'None of your own yet'),
          h('span', {}, s.rules ? 'Every shop you sorted in the last step is one.' : 'Each shop you sort becomes one. You can also write them here.')),
        h('div', { class: 'card', style: 'margin-bottom:14px' }, h('div', { class: 'toolbar', style: 'margin:0' }, btn('+ Add a rule', () => add({}), 'primary'),
          h('span', { class: 'muted small' }, 'It shows what it would match before you save.')),
          h('details', { style: 'margin-top:10px' }, h('summary', { class: 'small', style: 'cursor:pointer' }, `See all ${rules.length}, with the ones it came with for card payments, transfers and paychecks`),
            h('div', { style: 'max-height:260px; overflow:auto; margin-top:6px' }, rules.map((r) => h('div', { class: 'catline', style: 'grid-template-columns:minmax(120px,1fr) minmax(120px,1fr) auto' },
              h('span', { class: 'ellipsis', title: r.match_text }, r.match_text, ruleAmountText(r) ? h('span', { class: 'muted small' }, ` · ${ruleAmountText(r)}`) : null),
              h('span', { class: 'muted small' }, does(r) || '—'), btn('Edit', () => add(r), 'link')))))),
        h('h3', {}, 'What a rule can do'),
        h('div', { class: 'grid two' },
          idea('Catch every spelling', 'One rule can hold several names for the same thing, with commas: “starbucks, dunkin” goes to Dining Out.', { match_text: 'starbucks, dunkin', category_id: cat('Dining Out') }),
          idea('Look at the amount', 'A Zelle payment of exactly $1,500 is the rent. Any other Zelle payment isn’t touched.', { match_text: 'zelle', category_id: cat('Rent / Mortgage'), amount_min: 150000, amount_max: 150000 }),
          idea('Leave it for you', 'Amazon could be anything, so don’t guess: leave it uncategorized and you sort each one.', { match_text: 'amazon, amzn', uncategorize: 1 }),
          idea('Clean up the name', 'Turn “SQ *MAPLE ST BAKERY 552” into “Maple Street Bakery”.', { match_text: 'maple st bakery', rename_to: 'Maple Street Bakery', category_id: cat('Dining Out') })),
        h('p', { class: 'muted small' }, 'Later, the quickest way is on the Transactions page: pick a category, then click “Always do this”. All your rules are on Rules & categories.')),
      next: {}, skip: null,
    };
  },

  async report(s) {
    let st = await api('GET', '/api/report/auto');
    const to = h('input', { type: 'email', multiple: true, value: s.report_to, placeholder: 'name@example.com' });
    const day = h('select', { 'aria-label': 'Day of the month' }, Array.from({ length: 28 }, (_, i) => h('option', { value: String(i + 1) }, ordinal(i + 1))));
    day.value = String(st.day);
    const had = st.progress.days || [];  // someone coming back may already have several days
    const mid = h('select', { 'aria-label': 'Mid-month update' }, h('option', { value: '' }, 'No'), h('option', { value: '15' }, 'On the 15th'), h('option', { value: '15,25' }, 'On the 15th and 25th'));
    if (had.length && ![...mid.options].some((o) => o.value === had.join(','))) mid.append(h('option', { value: had.join(',') }, `On the ${had.map(ordinal).join(' and ')}`));
    mid.value = had.join(',');
    const start = h('select', { 'aria-label': 'First report' }, h('option', { value: 'next' }, monthLabel(monthAdd(st.month, 1))), h('option', { value: 'now' }, st.label));
    start.value = st.state === 'scheduled' ? 'now' : 'next';
    const fresh = !st.enabled && st.state !== 'sent';  // asks which month to begin with, so nothing goes out by surprise tonight
    const first = h('span', { class: 'muted small' });
    const firstNote = () => { first.textContent = start.value === 'next' ? `Goes out on or after the ${ordinal(Number(day.value))} of the month after.` : `Goes out at 6pm on or after the ${ordinal(Number(day.value))}, which could be today.`; };
    start.addEventListener('change', firstNote);
    day.addEventListener('change', firstNote);
    firstNote();

    const saveTo = (choice) => api('PUT', '/api/settings', { report_to: to.value.trim(), report_choice: choice });
    const panel = h('div', {});
    let choice = s.report_choice || (st.enabled || st.connected ? 'auto' : s.report_to ? 'self' : '');
    const toCard = (n) => h('div', { class: 'card form', style: 'margin-bottom:14px' }, h('b', { class: 'full' }, `${n}Who gets it?`),
      field('One or more email addresses, separated by commas. Add your own to get a copy.', to, 'full'));
    const look = () => (s.transactions ? h('p', {}, btn('See what it looks like', async () => { try { await saveTo(choice); reportModal(); } catch (e) { fail(e); } })) : null);
    const repaint = async () => { st = await api('GET', '/api/report/auto'); paint(); };
    const gmailCard = () => h('div', { class: 'card', style: 'margin-bottom:14px' }, h('b', {}, '2. Connect the Gmail it comes from'),
      st.connected
        ? h('div', {}, h('p', { style: 'margin:6px 0 10px' }, h('span', { class: 'pos' }, '✓ '), 'Connected: ', h('b', {}, st.from)),
          h('div', { class: 'toolbar', style: 'margin:0' }, btn('Send a test to myself', async (ev) => {
            ev.target.disabled = true;
            try { const r = await api('POST', '/api/report/send', { month: st.month, test: true }); toast(`Test sent to ${r.sent_to}. Check your inbox.`); } catch (e) { fail(e); }
            ev.target.disabled = false;
          }), h('span', { class: 'muted small' }, `Last month’s report, only to ${st.from}.`)))
        : h('div', {}, h('p', { class: 'muted small', style: 'margin:4px 0 10px' }, 'It’s sent from your own Gmail, so nobody else handles it. It can go to any email address.'),
          gmailForm(() => repaint().catch(fail)),
          h('details', { style: 'margin-top:12px' }, h('summary', { class: 'small', style: 'cursor:pointer' }, 'Google won’t give you an app password? Sign in with Google instead (about 15 minutes)'),
            h('div', { style: 'margin-top:8px' }, googleForm({ back: 'setup', before: () => saveTo('auto') })))));
    const paint = () => {
      if (choice === 'auto') {
        panel.replaceChildren(toCard('1. '), gmailCard(),
          h('div', { class: 'card form', style: 'margin-bottom:14px' }, h('b', { class: 'full' }, '3. When should it go out?'),
            field('Each month, on or after the', day), field('Also send how the month is going so far', mid),
            fresh ? field('First report', start) : null, fresh ? h('div', { style: 'align-self:end; padding-bottom:8px' }, first) : null,
            h('p', { class: 'muted small full', style: 'margin:0' }, 'It waits until you’ve brought in every account’s files for the month, so nobody gets half a month. Windows checks at 6pm each day, or when this PC is next on; Wealthwright doesn’t need to be open.')),
          ...[look(), h('p', {}, st.enabled ? h('b', {}, 'Automatic reports are on. Next saves your changes.') : ['Click ', h('b', {}, 'Next'), ' to turn it on.'])].filter(Boolean));
      } else if (choice === 'self') {
        panel.replaceChildren(...[toCard(''), h('p', {}, 'Once a month, click ', h('b', {}, 'Email report…'), ' on the Budget page. It makes an email draft with the report inside: open it, check it, and send it from your own mail app.'), look()].filter(Boolean));
      } else panel.replaceChildren();
    };
    const pick = h('div', { class: 'card', style: 'display:grid; gap:10px; margin-bottom:14px' }, [
      ['auto', 'Yes, send it by itself', 'Takes a few minutes to set up here, once. Needs a Gmail account.'],
      ['self', 'Yes, but I’ll send it myself', 'Wealthwright writes the email and you press send. Works with any email.'],
      ['no', 'No, thanks', 'You can turn it on later on Reports → Emailed report.'],
    ].map(([v, label, text]) => h('label', { class: 'check', style: 'align-items:flex-start' }, h('input', { type: 'radio', name: 'report-choice', value: v, checked: choice === v, onchange: () => { choice = v; paint(); } }),
      h('span', {}, h('b', {}, label), h('div', { class: 'muted small' }, text)))));
    paint();
    const off = async () => { if (st.enabled) await api('PUT', '/api/report/auto', { enabled: false }); };
    return {
      title: 'Want a monthly report by email?', intro: 'A short email with what was spent against the budget, and what went over. Good for a partner who won’t open the app, or as a reminder to yourself.',
      body: h('div', {}, pick, panel),
      next: { run: async () => {
        if (!choice) { toast('Pick one of the three first, or click Skip.'); return false; }
        if (choice === 'no') { await off(); await api('PUT', '/api/settings', { report_choice: 'no' }); return true; }
        if (!to.value.trim() || !to.checkValidity()) { toast(to.value.trim() ? 'That email address doesn’t look right.' : 'Add who gets the report.', { error: true }); to.focus(); return false; }
        await saveTo(choice);
        if (choice === 'self') { await off(); return true; }
        if (!st.connected) { toast('Connect Gmail first (number 2), or choose “I’ll send it myself”. To finish this later, click Skip.', { error: true, timeout: 9000 }); return false; }
        if (state.demo || state.practice) { toast(`This is a ${state.demo ? 'demo' : 'practice copy'}, so automatic sending wasn’t really turned on. Everything else works the same.`, { timeout: 9000 }); return true; }
        await api('PUT', '/api/report/auto', { enabled: true, day: day.value, progress_days: mid.value, ...(fresh ? { start: start.value } : {}) });
        toast(`Automatic reports are on.${fresh ? ` The first one is for ${start.selectedOptions[0].textContent}.` : ''}`, { timeout: 7000 });
        return true;
      } }, skip: 'Skip',
    };
  },

  async look() {
    const lay = await api('GET', '/api/layout/dashboard');
    return {
      title: 'Choose what you see', intro: 'This is what your dashboard shows, from top to bottom. Add what you care about and hide the rest. You can change it any time on the Customize page.',
      body: h('div', { class: 'card' }, partsList('dashboard', lay.parts)),
      next: { label: 'Finish', run: async () => { await api('PUT', '/api/settings', { setup_done: '1' }); await refreshMeta(); location.hash = '#/dashboard'; return false; } },
    };
  },
};
