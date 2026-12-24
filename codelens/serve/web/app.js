/* codelens serve: the page. Pages are sections chosen by the address's #hash. */
'use strict';

const $ = (id) => document.getElementById(id);
const PAGES = ['run', 'runs', 'compare', 'history', 'config', 'help'];
const STATE_TEXT = { running: 'Running', passed: 'Finished', failed: 'Failed', stopped: 'Stopped', lost: 'Interrupted' };
const STATE_PILL = { running: 'nt-pill-accent', passed: 'nt-pill-ok', failed: 'nt-pill-bad', stopped: 'nt-pill-warn', lost: 'nt-pill-warn' };
const FILE_TEXT = {
  'report.html': 'Report', 'log.txt': 'Log', 'summary.md': 'Summary', 'findings.json': 'Findings',
  'standards.md': 'Standards', 'sbom.cdx.json': 'SBOM', 'cbom.cdx.json': 'CBOM', 'compare.md': 'Comparison',
};
let state = null;
let runs = [];
let live = null;        // { id, next, timer }
let configHash = null;
let configDirty = false;

async function api(path, body) {
  const opts = body === undefined ? {} : {
    method: 'POST', headers: { 'Content-Type': 'application/json', 'X-CodeLens': '1' }, body: JSON.stringify(body),
  };
  const res = await fetch(path, opts);
  const data = await res.json().catch(() => ({}));
  if (!res.ok && !('ok' in data)) throw new Error(data.error || `The server answered ${res.status}.`);
  return data;
}

function el(tag, attrs = {}, ...children) {
  const node = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) {
    if (v === null || v === undefined || v === false) continue;
    if (k === 'text') node.textContent = v;
    else if (k === 'class') node.className = v;
    else node.setAttribute(k, v === true ? '' : v);
  }
  for (const c of children) if (c !== null && c !== undefined) node.append(c);
  return node;
}

function when(iso) {
  if (!iso) return '';
  const d = new Date(iso);
  return d.toLocaleString('en-GB', { day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit' });
}
function took(seconds) {
  if (seconds === undefined || seconds === null) return '';
  return seconds < 60 ? `${Math.round(seconds)} s` : `${Math.floor(seconds / 60)} min ${Math.round(seconds % 60)} s`;
}
function bytes(n) {
  if (n === null || n === undefined) return '';
  return n >= 1024 ? `${(n / 1024).toFixed(1)} KB` : `${n} B`;
}
function configName(path) {
  const c = state && state.configs.find((x) => x.path === path);
  return c ? c.name : path.split(/[\\/]/).pop();
}
function pill(stateName) {
  return el('span', { class: `nt-pill ${STATE_PILL[stateName] || ''}`, text: STATE_TEXT[stateName] || stateName });
}
function fileLinks(run) {
  const span = el('span', { class: 'file-links' });
  for (const name of run.files || []) {
    if (!FILE_TEXT[name]) continue;
    span.append(el('a', { href: `/runs/${run.id}/${name}`, target: '_blank', rel: 'noopener', text: FILE_TEXT[name] }));
  }
  return span;
}

/* ── Pages ── */
function showPage() {
  const page = PAGES.includes(location.hash.slice(1)) ? location.hash.slice(1) : 'run';
  for (const p of PAGES) $(`page-${p}`).hidden = p !== page;
  document.querySelectorAll('.nt-nav a').forEach((a) => {
    if (a.getAttribute('href') === `#${page}`) a.setAttribute('aria-current', 'page');
    else a.removeAttribute('aria-current');
  });
  document.title = page === 'run' ? 'codelens' : `${page[0].toUpperCase()}${page.slice(1)} - codelens`;
  if (page === 'runs' || page === 'compare') loadRuns();
  if (page === 'history') loadHistory();
  if (page === 'config' && configHash === null) loadConfig();
}

function fillConfigSelects() {
  for (const id of ['run-config', 'history-config', 'config-path']) {
    const select = $(id);
    select.replaceChildren(...state.configs.map((c) => el('option', { value: c.path, text: c.name })));
  }
  $('no-configs').hidden = state.configs.length > 0;
  $('run-form').hidden = state.configs.length === 0;
}

/* ── Run ── */
function fillCommands() {
  const list = $('command-list');
  list.replaceChildren(...state.commands.map((c, i) => el('label', { class: 'command' },
    el('input', { type: 'radio', name: 'command', value: c.id, checked: i === 0 }),
    el('span', { class: 'command-text' }, el('b', { text: c.label }), el('span', { class: 'nt-muted', text: c.about })))));
  list.addEventListener('change', syncRecord);
  syncRecord();
}
function chosenCommand() {
  const c = document.querySelector('input[name=command]:checked');
  return c ? c.value : 'report';
}
function syncRecord() {
  const can = ['report', 'analyze'].includes(chosenCommand());
  $('record-row').hidden = !can;
  $('run-label').disabled = !$('run-record').checked;
}

async function startRun(body) {
  try {
    const run = await api('/api/runs', body);
    watch(run);
    return run;
  } catch (e) {
    NT.toast(e.message, { kind: 'bad' });
    return null;
  }
}

function watch(run) {
  if (live && live.timer) clearTimeout(live.timer);
  live = { id: run.id, next: 0, timer: null, command: run.command };
  $('live').hidden = false;
  $('live-title').textContent = `${run.label}: ${configName(run.config)}`;
  $('live-log').textContent = '';
  $('live-links').replaceChildren();
  setBusy(true);
  poll();
}

async function poll() {
  if (!live) return;
  const id = live.id;
  let data;
  try {
    data = await api(`/api/runs/${id}/log?from=${live.next}`);
  } catch (e) {
    live.timer = setTimeout(poll, 2000);
    return;
  }
  if (!live || live.id !== id) return;
  const log = $('live-log');
  const atEnd = log.scrollTop + log.clientHeight >= log.scrollHeight - 8;
  if (data.text) log.append(data.text);
  if (atEnd) log.scrollTop = log.scrollHeight;
  live.next = data.next;
  const s = $('live-state');
  s.className = `nt-pill ${STATE_PILL[data.state] || ''}`;
  s.textContent = STATE_TEXT[data.state] || data.state;
  if (data.state === 'running') {
    live.timer = setTimeout(poll, 700);
    return;
  }
  setBusy(false);
  $('live-links').replaceChildren(fileLinks({ id, files: data.files }));
  if (live.command === 'compare') showComparison(id);
  const ok = data.state === 'passed';
  NT.toast(ok ? 'The run finished.' : `The run ${STATE_TEXT[data.state].toLowerCase()} (exit ${data.exit_code}). The output says why.`,
    { kind: ok ? 'ok' : 'warn' });
  if (!$('page-runs').hidden || !$('page-compare').hidden) loadRuns();
}

function setBusy(busy) {
  $('run-start').disabled = busy;
  $('run-busy').hidden = !busy;
  $('live-stop').hidden = !busy;
  $('running-pill').hidden = !busy;
}

/* ── Runs ── */
async function loadRuns() {
  try {
    runs = (await api('/api/runs')).runs;
  } catch (e) {
    NT.toast(e.message, { kind: 'bad' });
    return;
  }
  const body = $('runs-table').tBodies[0];
  body.replaceChildren(...runs.map((r) => {
    const pick = el('input', { type: 'checkbox', 'aria-label': `Pick the run of ${when(r.started)}`,
      'data-id': r.id, disabled: !(r.files || []).includes('findings.json') });
    const what = r.command === 'compare' ? 'Compare' : r.label;
    return el('tr', {},
      el('td', { 'data-label': 'Pick' }, pick),
      el('td', { 'data-label': 'Started' }, el('a', { href: '#run', 'data-watch': r.id, text: when(r.started) })),
      el('td', { 'data-label': 'What' }, el('span', {}, what, r.run_label ? el('span', { class: 'nt-muted', text: ` · ${r.run_label}` }) : null,
        r.recorded ? el('span', { class: 'nt-pill kept', text: 'In history' }) : null)),
      el('td', { 'data-label': 'Config', text: configName(r.config) }),
      el('td', { 'data-label': 'Result' }, pill(r.state)),
      el('td', { 'data-label': 'Took', class: 'nt-num', text: took(r.seconds) }),
      el('td', { 'data-label': 'Files' }, fileLinks(r)));
  }));
  $('runs-empty').hidden = runs.length > 0;
  $('runs-table').hidden = runs.length === 0;
  syncCompareButton();
  fillCompareSelects();
}
function ticked() {
  return [...document.querySelectorAll('#runs-table input[type=checkbox]:checked')].map((c) => c.dataset.id);
}
function syncCompareButton() {
  $('runs-compare').disabled = ticked().length !== 2;
}

/* ── Compare ── */
function fillCompareSelects(base, current) {
  const usable = runs.filter((r) => (r.files || []).includes('findings.json'));
  const options = () => usable.map((r) => el('option', { value: r.id,
    text: `${when(r.started)} · ${r.label}${r.run_label ? ` · ${r.run_label}` : ''} · ${configName(r.config)}` }));
  const b = $('compare-base'), c = $('compare-current');
  const keepB = base || b.value, keepC = current || c.value;
  b.replaceChildren(...options());
  c.replaceChildren(...options());
  if (usable.length > 1) {
    b.value = usable.some((r) => r.id === keepB) ? keepB : usable[1].id;
    c.value = usable.some((r) => r.id === keepC) ? keepC : usable[0].id;
  }
  $('compare-none').hidden = usable.length > 1;
}
async function showComparison(id) {
  const res = await fetch(`/runs/${id}/compare.md`);
  $('compare-result').hidden = false;
  const out = $('compare-text');
  if (res.ok) out.replaceChildren(...markdown(await res.text()));
  else out.replaceChildren(el('p', { text: 'The comparison did not finish. Its log, on the Run page, says why.' }));
}

/* The comparison is Markdown (the same text as the pull-request comment). This draws its
   headings, tables, lists and paragraphs as page elements, as plain text: nothing in the file
   is ever read as HTML. */
function inline(text) {
  const out = [];
  const plain = text.replace(/<[^>]*>/g, '').replace(/\[([^\]]*)\]\([^)]*\)/g, '$1');
  for (const part of plain.split(/(\*\*[^*]+\*\*|`[^`]+`)/)) {
    if (!part) continue;
    if (part.startsWith('**')) out.push(el('b', { text: part.slice(2, -2) }));
    else if (part.startsWith('`')) out.push(el('code', { class: 'nt-mono', text: part.slice(1, -1) }));
    else out.push(part);
  }
  return out;
}
function markdown(text) {
  const nodes = [];
  const lines = text.replace(/<!--[\s\S]*?-->/g, '').split(/\r?\n/);
  for (let i = 0; i < lines.length; i++) {
    const line = lines[i].trim();
    if (!line || /^<\/?(details|summary)/.test(line) && !line.replace(/<[^>]*>/g, '').trim()) continue;
    const h = line.match(/^(#{1,6})\s+(.*)$/);
    if (h) { nodes.push(el(h[1].length <= 2 ? 'h3' : 'h4', {}, ...inline(h[2]))); continue; }
    if (line.startsWith('|')) {
      const rows = [];
      while (i < lines.length && lines[i].trim().startsWith('|')) rows.push(lines[i++].trim());
      i--;
      const cells = (r) => r.replace(/^\||\|$/g, '').split('|').map((c) => c.trim());
      const isRule = (r) => /^\|[\s:|-]+\|$/.test(r);
      const head = rows.length > 1 && isRule(rows[1]) ? cells(rows[0]) : null;
      const body = rows.filter((r, n) => !isRule(r) && !(head && n === 0));
      const table = el('table', { class: 'nt-table md-table' });
      if (head && head.some((c) => c)) table.append(el('thead', {}, el('tr', {}, ...head.map((c) => el('th', { scope: 'col' }, ...inline(c))))));
      table.append(el('tbody', {}, ...body.map((r) => el('tr', {}, ...cells(r).map((c) => el('td', {}, ...inline(c)))))));
      nodes.push(el('div', { class: 'nt-table-wrap' }, table));
      continue;
    }
    if (/^[-*]\s+/.test(line)) {
      const ul = el('ul');
      while (i < lines.length && /^[-*]\s+/.test(lines[i].trim())) ul.append(el('li', {}, ...inline(lines[i++].trim().replace(/^[-*]\s+/, ''))));
      i--;
      nodes.push(ul);
      continue;
    }
    nodes.push(el('p', {}, ...inline(line)));
  }
  return nodes;
}

/* ── History ── */
async function loadHistory() {
  const path = $('history-config').value;
  if (!path) return;
  const data = await api(`/api/history?path=${encodeURIComponent(path)}`).catch((e) => ({ error: e.message, runs: [] }));
  const rows = data.runs || [];
  const body = $('history-table').tBodies[0];
  body.replaceChildren(...rows.slice().reverse().map((r) => el('tr', {},
    el('td', { 'data-label': 'When', text: when(r.recorded_at) }),
    el('td', { 'data-label': 'Name', text: r.label || '' }),
    el('td', { 'data-label': 'Commit', class: 'nt-mono', text: (r.commit_sha || '').slice(0, 8) }),
    el('td', { 'data-label': 'Findings', class: 'nt-num', text: r.total_breaches ?? '' }),
    el('td', { 'data-label': 'Change', class: `nt-num ${r.delta_breaches > 0 ? 'worse' : r.delta_breaches < 0 ? 'better' : ''}`,
      text: r.delta_breaches === undefined ? '' : (r.delta_breaches > 0 ? `+${r.delta_breaches}` : `${r.delta_breaches}`) }),
    el('td', { 'data-label': 'Layer violations', class: 'nt-num', text: r.layer_violations ?? '' }),
    el('td', { 'data-label': 'Avg complexity', class: 'nt-num', text: r.avg_complexity === null || r.avg_complexity === undefined ? '' : Number(r.avg_complexity).toFixed(2) }),
    el('td', { 'data-label': 'Functions', class: 'nt-num', text: r.functions ?? '' }),
    el('td', { 'data-label': 'Flash', class: 'nt-num', text: bytes(r.flash_bytes) }),
    el('td', { 'data-label': 'RAM', class: 'nt-num', text: bytes(r.ram_bytes) }))));
  $('history-table').hidden = rows.length === 0;
  const empty = $('history-empty');
  empty.hidden = rows.length > 0;
  empty.textContent = data.error || 'No runs are in this project\'s history yet. Tick Keep in history when you start a Report or Analyse only run.';
  drawChart(rows);
}
function drawChart(rows) {
  const card = $('history-chart-card');
  const values = rows.map((r) => r.total_breaches || 0);
  card.hidden = rows.length < 2;
  if (card.hidden) return;
  const svg = $('history-chart');
  const W = 640, H = 160, pad = 28, max = Math.max(1, ...values);
  const step = (W - pad * 2) / (values.length - 1);
  const pts = values.map((v, i) => [pad + i * step, H - pad - (v / max) * (H - pad * 2)]);
  const ns = 'http://www.w3.org/2000/svg';
  const mk = (tag, attrs) => { const n = document.createElementNS(ns, tag); for (const [k, v] of Object.entries(attrs)) n.setAttribute(k, v); return n; };
  svg.setAttribute('viewBox', `0 0 ${W} ${H}`);
  svg.replaceChildren(
    mk('line', { x1: pad, y1: H - pad, x2: W - pad, y2: H - pad, class: 'axis' }),
    mk('polyline', { points: pts.map((p) => p.join(',')).join(' '), class: 'line' }),
    ...pts.map(([x, y], i) => { const c = mk('circle', { cx: x, cy: y, r: 3.5, class: 'dot' });
      c.append(Object.assign(document.createElementNS(ns, 'title'), { textContent: `${when(rows[i].recorded_at)}: ${values[i]} findings` }));
      return c; }),
  );
  const top = mk('text', { x: 4, y: pad + 4, class: 'label' }); top.textContent = String(max);
  const zero = mk('text', { x: 4, y: H - pad + 4, class: 'label' }); zero.textContent = '0';
  svg.append(top, zero);
  svg.setAttribute('aria-label', `Findings per run, oldest first: ${values.join(', ')}`);
}

/* ── Config ── */
async function loadConfig() {
  const path = $('config-path').value;
  if (!path) return;
  try {
    const data = await api(`/api/config?path=${encodeURIComponent(path)}`);
    $('config-text').value = data.text;
    configHash = data.hash;
    configDirty = false;
    status('', '');
  } catch (e) {
    status(e.message, 'bad');
  }
}
function status(text, tone) {
  const s = $('config-status');
  s.textContent = text;
  s.className = `config-status ${tone || ''}`;
}
async function checkConfig(save) {
  const body = { path: $('config-path').value, text: $('config-text').value, hash: configHash };
  try {
    const data = await api(save ? '/api/config/save' : '/api/config/check', body);
    if (!data.ok) { status(data.problem, 'bad'); return; }
    if (save) {
      configHash = data.hash;
      configDirty = false;
      status(`Saved. The old copy is in ${data.backup}.`, 'ok');
      NT.toast('Config saved.', { kind: 'ok' });
    } else {
      status('codelens can read this config.', 'ok');
    }
  } catch (e) {
    status(e.message, 'bad');
  }
}

/* ── Start ── */
async function init() {
  try {
    state = await api('/api/state');
  } catch (e) {
    document.querySelector('main').prepend(el('p', { class: 'nt-callout', text: `The codelens server did not answer: ${e.message}` }));
    return;
  }
  document.querySelector('meta[name="nt-app-version"]').content = state.version;
  document.querySelector('meta[name="nt-app-date"]').content = state.date;
  $('workspace').textContent = state.workspace;
  $('nt-about-more').content.querySelector('[data-workspace]').textContent = state.workspace;
  fillConfigSelects();
  fillCommands();
  setBusy(false);
  if (state.current) watch({ id: state.current, label: 'Run', config: '', command: '' });

  $('run-record').addEventListener('change', syncRecord);
  $('run-form').addEventListener('submit', (e) => {
    e.preventDefault();
    startRun({ command: chosenCommand(), config: $('run-config').value,
      record: $('run-record').checked, label: $('run-label').value });
  });
  $('live-stop').addEventListener('click', async () => {
    if (!live) return;
    if (!(await NT.confirm({ title: 'Stop this run?', body: 'codelens stops now; what it has written so far stays.', confirm: 'Stop' }))) return;
    api(`/api/runs/${live.id}/stop`, {}).catch((e) => NT.toast(e.message, { kind: 'bad' }));
  });

  $('runs-table').addEventListener('change', syncCompareButton);
  $('runs-table').addEventListener('click', (e) => {
    const a = e.target.closest('[data-watch]');
    if (!a) return;
    const r = runs.find((x) => x.id === a.dataset.watch);
    if (r) watch(r);
  });
  $('runs-refresh').addEventListener('click', loadRuns);
  $('runs-compare').addEventListener('click', () => {
    const [newer, older] = ticked();
    location.hash = '#compare';
    fillCompareSelects(older, newer);
  });
  $('compare-form').addEventListener('submit', async (e) => {
    e.preventDefault();
    const base = runs.find((r) => r.id === $('compare-base').value);
    if (!base || $('compare-base').value === $('compare-current').value) {
      NT.toast('Pick two different runs.', { kind: 'warn' });
      return;
    }
    $('compare-result').hidden = true;
    const run = await startRun({ command: 'compare', config: base.config, base: base.id, current: $('compare-current').value });
    if (run) NT.toast('Comparing: the result shows here when it is done.', {});
  });

  $('history-config').addEventListener('change', loadHistory);
  let shownConfig = $('config-path').value;
  $('config-path').addEventListener('change', async () => {
    if (configDirty && !(await NT.confirm({ title: 'Leave your changes?', body: 'They have not been saved.', confirm: 'Leave them' }))) {
      $('config-path').value = shownConfig;
      return;
    }
    shownConfig = $('config-path').value;
    loadConfig();
  });
  $('config-text').addEventListener('input', () => { configDirty = true; });
  $('config-reload').addEventListener('click', loadConfig);
  $('config-check').addEventListener('click', () => checkConfig(false));
  $('config-save').addEventListener('click', () => checkConfig(true));
  addEventListener('beforeunload', (e) => { if (configDirty) e.preventDefault(); });

  addEventListener('hashchange', showPage);
  showPage();
}

init();
