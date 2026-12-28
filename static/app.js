'use strict';

const $ = id => document.getElementById(id);
const messages = window.P2PXIV_MESSAGES;
const languages = ['ja', 'en', 'zh', 'ko', 'es', 'fr'];
const statusKeys = ['seeding', 'downloading', 'paused', 'checking', 'metadata', 'ready', 'error'];
const languageKey = 'p2pXiv.lang';
let lang;
let formatDate;
let collator;

function initialLanguage() {
  let stored;
  try { stored = localStorage.getItem(languageKey); } catch { /* 保存できない場合はブラウザー設定を使う。 */ }
  const candidates = [new URL(location.href).searchParams.get('lang'), stored, ...(navigator.languages || []), navigator.language];
  return candidates.map(code => code?.toLowerCase().split('-')[0])
    .find(code => languages.includes(code) && messages[code]) || 'ja';
}

function t(key, values = {}) {
  const template = messages[lang]?.[key] ?? messages.ja[key] ?? key;
  return template.replace(/\{(\w+)\}/g, (_, name) => String(values[name] ?? ''));
}

function localize(root) {
  for (const node of root.querySelectorAll('[data-i18n]')) node.textContent = t(node.dataset.i18n);
  for (const node of root.querySelectorAll('[data-label]')) node.setAttribute('aria-label', t(node.dataset.label));
  for (const node of root.querySelectorAll('[data-placeholder]')) node.placeholder = t(node.dataset.placeholder);
}

const numeric = n => n.toLocaleString(lang);
const serverError = message => window.translateP2pError?.(message, lang) || message;
const fields = new Map([['ネットワーク', 'network'], ['情報科学', 'computer'], ['電子出版', 'books']]);
const active = paper => ['seeding', 'downloading', 'checking', 'metadata'].includes(paper.status);
const category = paper => paper.category || '未分類';
const paperPath = paper => '/api/papers/' + encodeURIComponent(paper.id);
function fieldLabel(name) {
  if (name === '未分類') return t('uncategorized');
  return fields.has(name) ? t(fields.get(name)) : name;
}
const state = {items: [], info: null, category: '', statuses: new Set(), query: '', loaded: false};
let transferPage = false;
let dialogOpener = null;
let currentPaper = '';
let reviewNetwork = '';
let busy = false;
let refreshVersion = 0;
let pendingRefresh = false;
let noticeTimer;

function create(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
}

function vector(parent, tag, attrs) {
  const node = document.createElementNS('http://www.w3.org/2000/svg', tag);
  for (const [name, value] of Object.entries(attrs)) node.setAttribute(name, value);
  parent.append(node);
  return node;
}

function icon(parent, name) {
  const svg = vector(parent, 'svg', {class: 'icon', 'aria-hidden': 'true'});
  vector(svg, 'use', {href: '#' + name});
}

function button(label, className, iconName, fn) {
  const node = create('button', className);
  node.type = 'button';
  if (iconName) icon(node, iconName);
  node.append(label);
  if (fn) node.addEventListener('click', fn);
  return node;
}

function downloadLink(paper, file, label) {
  const link = create('a', 'btn');
  link.href = paperPath(paper) + '/' + file;
  icon(link, file === 'pdf' ? 'pdf' : 'save');
  link.append(label);
  if (file === 'pdf') {
    link.target = '_blank';
    link.rel = 'noopener noreferrer';
    link.title = t('newPdfTab');
  } else link.download = '';
  return link;
}

function bytes(n) {
  if (!Number.isFinite(n) || n < 0) return '—';
  const unit = Math.min(4, Math.max(0, Math.floor(Math.log(n || 1) / Math.log(1024))));
  const value = n / (1024 ** unit);
  return value.toLocaleString(lang, {maximumFractionDigits: value < 10 ? 1 : 0}) +
    ' ' + ['B', 'KiB', 'MiB', 'GiB', 'TiB'][unit];
}

function rates(info) {
  return t('peers', {count: numeric(info.peers)}) + '　↓ ' + bytes(info.down) + '/s　↑ ' + bytes(info.up) + '/s';
}

function badge(paper) {
  return create('span', 'badge ' + paper.status, t(paper.status));
}

// 数式から面を奥の列から順に描いて、山の向こう側の格子を隠す。
function drawSurface() {
  const area = $('mesh');
  const point = (u, v) => {
    const peak = (x, y, width) => Math.exp(-width * (x * x + y * y));
    const height = 99 * peak(u - .26, v + .19, 4.4) + 69 * peak(u + .59, v - .37, 7)
      - 31 * peak(u + .01, v - .44, 8) + 8 * Math.sin(3 * u + 4 * v);
    return [244 + 156 * u + 76 * v, 136 - 25 * u + 43 * v - height].map(x => +x.toFixed(1));
  };
  const path = (parent, d, stroke, width, options = {}) => vector(parent, 'path', {
    d, fill: 'none', stroke, 'stroke-width': width, ...options,
  });
  const dot = (parent, [cx, cy], r, fill) => vector(parent, 'circle', {cx, cy, r, fill});
  const accent = '#ba442e';
  const ink = '#444b41';
  const paper = '#faf9f4';
  const grid = vector(area, 'g', {opacity: '.65'});
  for (let i = 0; i < 28; i++) {
    for (let k = 0; k < 11; k++) {
      if ((i - 14) ** 2 + 1.4 * (k - 6) ** 2 < 200) dot(grid, [27 + 16 * i, 29 + 16 * k], .85, '#b6b1a2');
    }
  }
  path(area, 'M18 153 155 50 304 148 422 40 477 122M83 51 155 50 252 16 422 40M252 16 304 148', '#9c907f', .78, {'stroke-dasharray':'3 4'});
  path(area, 'M83 50V189 M422 40V165 M252 16V208', '#aba591', .65, {'stroke-dasharray':'2 3'});
  const rows = 36, cols = 50;
  const line = j => Array.from({length: cols + 1}, (_, i) => point(i * 2 / cols - 1, j * 2 / rows - 1));
  let previous = line(0);
  for (let j = 1; j <= rows; j++) {
    const row = line(j);
    const outline = 'M' + previous.join('L') + 'L' + [...row].reverse().join('L') + 'Z';
    path(area, outline, ink, .52, {fill: paper, 'stroke-linejoin': 'round'});
    let segments = '';
    for (let i = 1; i < cols; i++) segments += 'M' + previous[i] + 'L' + row[i];
    path(area, segments, ink, .66);
    previous = row;
  }
  const nodes = [point(-.6,.38), point(.23,-.18), point(.65,.65), point(-.1,.85), [422,40], [83,51], [252,16]];
  path(area, 'M' + [nodes[5], nodes[0], nodes[1], nodes[4], nodes[2], nodes[3], nodes[0]].join('L'), accent, .86, {'stroke-opacity': .82});
  for (const [i, xy] of nodes.entries()) {
    dot(area, xy, i < 3 ? 5 : 3.6, paper);
    dot(area, xy, i < 3 ? 4 : 2.8, accent);
  }
}

// カバーは分野別の図版。PDFからの描画や外部サムネイル取得は行わない。
function cover(paper) {
  const holder = create('div', 'art');
  const svg = vector(holder, 'svg', {viewBox: '0 0 90 120', 'aria-hidden': 'true'});
  const theme = fields.get(category(paper));
  const [bg, ink] = theme === 'network' ? ['#e9dcd0', '#a4442d']
    : theme === 'computer' ? ['#dce5e1', '#30595b']
    : theme === 'books' ? ['#e6e1cf', '#785931'] : ['#e3e5eb', '#465776'];
  vector(svg, 'rect', {width: 90, height: 120, fill: bg});
  const lines = vector(svg, 'g', {stroke: ink, fill: 'none', 'stroke-width': .7});
  vector(lines, 'path', {d: 'M9 11H81M9 16H38M9 20H30M9 108H81M9 104H21'});
  if (theme === 'network') {
    const points = [[14,64],[25,40],[53,33],[77,54],[66,83],[33,92],[38,60],[55,69],[20,81],[62,48]];
    for (const edge of ['0123450','061932','5627','874','6796','468','379','58']) {
      vector(lines, 'path', {d:'M' + [...edge].map(i => points[i]).join('L')});
    }
    points.forEach(([cx,cy],i) => vector(svg, 'circle', {cx,cy,r: i%3===0 ? 3.5 : 2.2, fill:ink, stroke:bg,'stroke-width':1}));
  } else if (theme === 'computer') {
    for (let i = 0; i < 20; i++) vector(lines, 'ellipse', {cx:45,cy:63,rx:12,ry:32,transform:'rotate(' + (i*9) + ' 45 63)'});
  } else {
    for (let i = 0; i < 10; i++) vector(lines, 'path', {d: 'M14 ' + (53 + 3.8*i) + 'l32-18 30 10-32 18z', fill:bg});
  }
  return holder;
}

// 画面には翻訳後の文言だけを表示し、言語変更用に元のキーかサーバー応答を保持する。
class ApiError extends Error {
  constructor(key, detail = '') {
    super(detail || key);
    this.key = key;
    this.detail = detail;
  }
}

function messageText(message) {
  if (message instanceof ApiError) return message.detail ? serverError(message.detail) : t(message.key);
  return message ? t(message) : '';
}

async function request(url, method = 'GET', body) {
  const headers = method === 'POST' ? {'X-P2PXiv': '1'} : {};
  if (typeof body === 'string') headers['Content-Type'] = 'application/json';
  const response = await fetch(url, {
    method, body, cache: 'no-store', mode: 'same-origin',
    signal: AbortSignal.timeout(method === 'GET' ? 12000 : 120000),
    headers,
  });
  const data = await response.json().catch(() => null);
  if (!response.ok) {
    const detail = data?.detail;
    if (response.status < 500 && typeof detail === 'string') throw new ApiError(null, detail.slice(0, 500));
    throw new ApiError('requestError');
  }
  if (!data || typeof data !== 'object') throw new ApiError('responseError');
  return data;
}

function validPaper(paper) {
  return paper && typeof paper.id === 'string' && /^(?:[a-fA-F0-9]{40}|[a-fA-F0-9]{64})$/.test(paper.id)
    && typeof paper.title === 'string' && typeof paper.status === 'string' && statusKeys.includes(paper.status)
    && typeof paper.has_pdf === 'boolean' && typeof paper.has_torrent === 'boolean'
    && typeof paper.magnet === 'string' && Number.isFinite(paper.progress)
    && paper.progress >= 0 && paper.progress <= 1 && Number.isFinite(Date.parse(paper.created));
}

function networkLabel() {
  if (!state.info) return t('networkUnavailable');
  return state.info.network === 'public' ? t('publicNetwork') : t('localNetwork');
}

function transferHint() {
  const scope = state.info?.network === 'public'
    ? t('publicHint')
    : state.info ? t('localHint') : t('unknownHint');
  return scope + (lang === 'ja' ? '' : ' ') + t('shareHint');
}

function filters() {
  const categories = new Map();
  const statuses = new Map();
  for (const p of state.items) {
    const c = category(p);
    categories.set(c, (categories.get(c) || 0) + 1);
    statuses.set(p.status, (statuses.get(p.status) || 0) + 1);
  }
  const names = [...new Set([...fields.keys(), ...categories.keys()])].filter(name => categories.has(name));
  if (!categories.has(state.category)) state.category = '';
  $('categories').replaceChildren();
  for (const name of ['', ...names]) {
    const node = button(name ? fieldLabel(name) : t('all'), 'category', name ? fields.get(name) || 'pdf' : 'grid', () => {
      state.category = name;
      for (const control of $('categories').children) control.setAttribute('aria-pressed', control === node);
      render();
    });
    node.setAttribute('aria-pressed', name === state.category);
    node.dataset.key = name;
    node.append(create('span', 'amount', numeric(name ? categories.get(name) : state.items.length)));
    $('categories').append(node);
  }
  $('statuses').replaceChildren();
  for (const value of statusKeys) {
    if (!statuses.has(value) && !state.statuses.has(value) && !['seeding', 'downloading', 'paused'].includes(value)) continue;
    const row = create('label', 'check');
    const box = create('input');
    box.type = 'checkbox';
    box.dataset.key = value;
    box.checked = state.statuses.has(value);
    box.addEventListener('change', () => {
      if (box.checked) state.statuses.add(value);
      else state.statuses.delete(value);
      render();
    });
    row.append(box, t(value), create('span', 'amount', numeric(statuses.get(value) || 0)));
    $('statuses').append(row);
  }
}

function clearFilters() {
  state.category = '';
  state.statuses.clear();
  state.query = '';
  $('query').value = '';
  filters();
  render();
}

function dialogTrigger(node) {
  node.setAttribute('aria-haspopup', 'dialog');
  node.setAttribute('aria-controls', 'modal');
  node.setAttribute('aria-expanded', 'false');
  return node;
}

function control(paper, fromDialog) {
  if (['mismatch', 'missing', 'unreadable'].includes(paper.archive?.result)) {
    return button(t('recheckZip'), 'btn', '', () => recheckZip(paper));
  }
  const running = active(paper);
  const label = t(running ? 'pause' : !paper.has_torrent ? 'getMetadata' : paper.progress === 1 ? 'startSeed' : 'startDownload');
  const btn = button(label, fromDialog ? 'btn primary' : 'btn', running ? 'pause' : 'play', () => {
    if (running) changeTransfer(paper, 'pause');
    else reviewTransfer(paper, btn);
  });
  if (!fromDialog && !running) dialogTrigger(btn);
  btn.disabled = !running && !state.info;
  return btn;
}

function renderPaper(paper) {
  const article = create('article');
  article.dataset.id = paper.id;
  const main = create('div', 'details');
  const line = create('div', 'byline');
  line.append(create('span', 'field', fieldLabel(category(paper))), formatDate.format(new Date(paper.created)));
  if (paper.size) line.append(create('span', '', bytes(paper.size)));
  const heading = create('h3');
  const title = dialogTrigger(button(paper.title || paper.id, 'title', '', () => showPaper(paper, title)));
  title.title = t('showDetails');
  heading.append(title);
  main.append(line, heading);
  if (paper.authors) main.append(create('p', 'authors', paper.authors));
  if (!transferPage && paper.abstract) main.append(create('p', 'abstract', paper.abstract));
  if (transferPage || (!paper.has_pdf && paper.status !== 'error')) {
    const progress = create('progress');
    progress.max = 1;
    if (paper.status !== 'metadata') progress.value = paper.progress;
    progress.setAttribute('aria-label', t('progress'));
    const percent = paper.status === 'metadata' ? t('metadata') : paper.progress.toLocaleString(lang, {style: 'percent'});
    main.append(create('p', 'rate', percent + '　' + rates(paper)), progress);
  }
  if (paper.error) main.append(create('p', 'failure', serverError(paper.error)));
  const actions = create('div', 'controls');
  actions.append(badge(paper));
  if (transferPage) actions.append(control(paper, false));
  else if (paper.has_pdf) actions.append(downloadLink(paper, 'pdf', 'PDF'));
  else {
    const more = dialogTrigger(button(t('details'), 'btn', 'next', () => showPaper(paper, more)));
    actions.append(more);
  }
  article.append(cover(paper), main, actions);
  return article;
}

function normalize(text) {
  return text.normalize('NFKC').toLocaleLowerCase(lang);
}

function render() {
  if (!$('catalogView').hidden) return catalog.updateLibrary();
  if (!state.loaded) return;
  renderArchives();
  const words = normalize(state.query).split(/\s+/).filter(Boolean);
  const results = state.items.filter(p => {
    if (transferPage) return true;
    if (state.category && category(p) !== state.category) return false;
    if (state.statuses.size && !state.statuses.has(p.status)) return false;
    const haystack = normalize([p.title, p.authors, p.abstract, category(p), fieldLabel(category(p)), p.doi, p.id,
      p.license, p.archive?.expected].join(' '));
    return words.every(word => haystack.includes(word));
  });
  const order = $('order').value;
  results.sort((a, b) => {
    if (order === 'title') return collator.compare(a.title, b.title);
    if (order === 'size') return b.size - a.size;
    return (Date.parse(b.created) - Date.parse(a.created)) * (order === 'oldest' ? -1 : 1);
  });
  $('listTitle').textContent = transferPage ? t('transferList') : state.query ? t('searchResults') : fieldLabel(state.category) || (state.statuses.size ? t('filteredResults') : t('allPapers'));
  const count = t('count', {count: numeric(results.length)});
  if ($('count').textContent !== count) $('count').textContent = count;
  if (!results.length) {
    const empty = create('div', 'empty');
    if (state.items.length) {
      empty.append(create('p', '', t('noResults')), button(t('clearFilters'), 'btn', '', () => {
        clearFilters();
        $('query').focus();
      }));
    } else {
      const add = dialogTrigger(button(t('addPaper'), 'btn primary', 'plus', () => addPaper(add)));
      empty.append(create('p', '', t('emptyLibrary')), add);
    }
    $('papers').replaceChildren(empty);
    return;
  }
  const rows = new Map([...$('papers').children].map(el => [el.dataset.id, el]));
  const visible = new Set(results.map(paper => paper.id));
  for (const [id, element] of rows) if (!visible.has(id)) element.remove();
  // 変化のあった行だけを描き直し、キーボードの位置を保つ。
  results.forEach((paper, index) => {
    const signature = JSON.stringify([lang, transferPage, state.info?.network, paper]);
    let row = rows.get(paper.id);
    if (row?.signature !== signature) {
      const focused = row?.contains(document.activeElement) ? document.activeElement.className : null;
      const updated = renderPaper(paper);
      updated.signature = signature;
      row?.replaceWith(updated);
      row = updated;
      if (focused) [...row.querySelectorAll('button,a')].find(el => el.className === focused)?.focus({preventScroll: true});
    }
    const existing = $('papers').children[index];
    if (existing !== row) $('papers').insertBefore(row, existing || null);
  });
}

let warning = null;
let modalProblem = null;
let copiedKey = '';

function notify(key) {
  clearTimeout(noticeTimer);
  $('notice').dataset.i18n = key;
  $('notice').textContent = t(key);
  noticeTimer = setTimeout(() => {
    delete $('notice').dataset.i18n;
    $('notice').textContent = '';
  }, 3500);
}

function showWarning(message, stale = false) {
  warning = message ? {message, stale} : null;
  $('warning').replaceChildren();
  if (warning) {
    $('warning').append(messageText(message) + (stale ? ' ' + t('previousList') : ''), button(t('reload'), 'btn', '', refresh));
  }
}

function modalNotice(key, labelKey = '') {
  copiedKey = labelKey;
  $('modalNotice').dataset.key = key;
  $('modalNotice').textContent = key ? t(key, {label: labelKey ? t(labelKey) : ''}) : '';
}

function reportProblem(message) {
  if ($('modal').open) {
    modalProblem = message;
    $('problem').textContent = messageText(message);
    $('problem').scrollIntoView({block: 'nearest'});
  } else showWarning(message);
}

function showModal(title, opener) {
  dialogOpener = opener;
  currentPaper = '';
  reviewNetwork = '';
  $('content').replaceChildren();
  $('actions').replaceChildren();
  modalProblem = null;
  $('problem').textContent = '';
  modalNotice('');
  $('modalTitle').dataset.i18n = title;
  $('modalTitle').textContent = t(title);
  opener.setAttribute('aria-expanded', 'true');
  $('modal').showModal();
  $('shell').setAttribute('aria-hidden', 'true');
}

function dismiss() {
  if (!busy) $('modal').requestClose();
}

$('dismiss').addEventListener('click', dismiss);
$('modal').addEventListener('cancel', event => {
  if (busy) event.preventDefault();
});
$('modal').addEventListener('close', () => {
  $('shell').removeAttribute('aria-hidden');
  dialogOpener?.setAttribute('aria-expanded', 'false');
  const trigger = dialogOpener?.isConnected ? dialogOpener :
    [...$('papers').children].find(el => el.dataset.id === currentPaper)?.querySelector('.title');
  (trigger || $('add')).focus({preventScroll: true});
  currentPaper = '';
  reviewNetwork = '';
  $('content').replaceChildren();
  $('actions').replaceChildren();
  dialogOpener = null;
});

function fieldsList(...entries) {
  const list = create('dl');
  for (const [key, value] of entries) {
    if (!value) continue;
    const cell = create('dd');
    cell.append(value);
    list.append(create('dt', '', key), cell);
  }
  return list;
}

function copyRow(labelKey, value) {
  const label = t(labelKey);
  const row = create('div', 'copyRow');
  const input = create('input');
  input.setAttribute('aria-label', label);
  input.readOnly = true;
  input.value = value;
  const copy = button(t('copy'), 'btn', 'copy', async () => {
    try {
      await navigator.clipboard.writeText(value);
      modalNotice('copied', labelKey);
      $('modalNotice').scrollIntoView({block: 'nearest'});
    } catch {
      input.select();
      reportProblem('copyError');
    }
  });
  copy.setAttribute('aria-label', t('copyLabel', {label}));
  row.append(input, copy);
  return row;
}

$('connect').addEventListener('click', () => {
  showModal('mcpTitle', $('connect'));
  renderMcp();
});

function renderMcp() {
  $('content').replaceChildren(
    create('p', '', t('mcpIntro')),
    copyRow('endpoint', location.origin + '/mcp'),
    fieldsList([t('transport'), 'Streamable HTTP'], [t('authentication'), t('bearer')],
      [t('defaultLocation'), create('code', '', 'data/mcp.token')]),
    create('p', 'hint', t('tokenHint'))
  );
  if (state.info?.mcp_read_only) $('content').append(create('p', 'scopeNote', t('readOnlyMcp')));
}

function showPaper(paper, opener) {
  showModal('paperDetails', opener);
  currentPaper = paper.id;
  renderDetail(paper);
}

function receivedZipPath(paper) {
  if (paper?.archive && paper.archive.result !== 'verified') return '';
  if (!paper || paper.has_pdf || paper.progress !== 1 || !['seeding', 'paused', 'ready'].includes(paper.status)) return '';
  const name = paper.files?.length === 1 ? paper.files[0]?.name : null;
  return typeof name === 'string' && /\.zip$/i.test(name) ? 'objects/' + paper.id + '/' + name : '';
}

function archiveDate(value) {
  return value ? new Date(value).toLocaleString(lang, {dateStyle: 'medium', timeStyle: 'medium'}) : '';
}

function archiveBadge(result) {
  const labels = {pending: 'zipPending', checking: 'zipChecking', verified: 'zipVerified',
    missing: 'zipMissing', unreadable: 'zipUnreadable', mismatch: 'zipMismatch'};
  return create('span', 'zipState ' + result, t(labels[result] || 'zipPending'));
}

function renderArchives() {
  const archives = state.items.filter(p => p.archive).sort((a, b) => Date.parse(b.created) - Date.parse(a.created));
  $('archives').hidden = transferPage || !archives.length;
  if ($('archives').hidden) return;
  $('archiveTitle').textContent = t('zipHistory', {count: numeric(archives.length)});
  const parent = $('archiveRows');
  const selected = document.activeElement.closest('#archiveRows button')?.dataset.id;
  const rows = archives.map(p => {
    const row = dialogTrigger(button('', 'archiveRow', '', () => {
      const item = state.items.find(item => item.id === p.id);
      if (item) showPaper(item, row);
    }));
    row.dataset.id = p.id;
    const summary = create('span', 'archiveName');
    summary.append(create('strong', '', p.title || p.id), create('small', '',
      archiveDate(p.created) + ' · ' + bytes(p.size) + ' · ' + p.archive.expected.slice(0, 12) + '…'));
    row.append(summary, archiveBadge(p.archive.result));
    return row;
  });
  parent.replaceChildren(...rows);
  if (selected) rows.find(row => row.dataset.id === selected)?.focus({preventScroll: true});
}

async function recheckZip(paper) {
  const result = await submit(paperPath(paper) + '/recheck');
  if (!result) return;
  render();
  if ($('modal').open && currentPaper === paper.id) renderDetail(result);
  refresh();
}

function renderDetail(paper) {
  reviewNetwork = '';
  $('modalTitle').dataset.i18n = 'paperDetails';
  $('modalTitle').textContent = t('paperDetails');
  const body = $('content');
  const scroll = body.parentElement.scrollTop;
  const filesExpanded = body.querySelector(':scope > details')?.open;
  const focus = document.activeElement.closest('#actions') ? document.activeElement.textContent : '';
  const zipPath = receivedZipPath(paper);
  const metadata = fieldsList(
    [t('status'), badge(paper)], [t('category'), fieldLabel(category(paper))],
    [t('dateAdded'), formatDate.format(new Date(paper.created))], [t('license'), paper.license], ['DOI', paper.doi],
    [t('size'), paper.size ? bytes(paper.size) : t('unknownSize')],
    [t('zipCheck'), paper.archive ? archiveBadge(paper.archive.result) : null],
    [t('zipSaved'), archiveDate(paper.archive?.saved_at)],
    [t('zipChecked'), archiveDate(paper.archive?.checked_at)],
    [t('zipExpected'), paper.archive && !paper.sha256 ? create('code', '', paper.archive.expected) : null],
    [t('zipPath'), zipPath ? create('code', '', zipPath) : null],
    ['Info hash', create('code', '', paper.id)], ['SHA-256', paper.sha256 ? create('code', '', paper.sha256) : null],
  );
  body.replaceChildren(create('h3', '', paper.title || paper.id));
  if (paper.authors) body.append(create('p', 'authors', paper.authors));
  if (paper.abstract) body.append(create('p', '', paper.abstract));
  body.append(metadata);
  window.renderCaseUpdates(body, paper);
  if (Array.isArray(paper.files) && paper.files.length) {
    const files = create('details');
    files.open = Boolean(filesExpanded);
    files.append(create('summary', '', t('files', {count: numeric(paper.files.length)})));
    const list = create('ul');
    for (const file of paper.files) list.append(create('li', '', file.name + '　' + bytes(file.size)));
    files.append(list);
    body.append(files);
  }
  if (paper.magnet) body.append(copyRow('magnetLink', paper.magnet));
  if (paper.error) body.append(create('p', 'failure', serverError(paper.error)));
  body.append(create('p', 'hint', transferHint()));
  $('actions').replaceChildren();
  if (paper.has_pdf) $('actions').append(downloadLink(paper, 'pdf', t('openPdf')));
  if (paper.has_torrent) $('actions').append(downloadLink(paper, 'torrent', '.torrent'));
  if (paper.archive?.result === 'verified') {
    $('actions').append(button(t('recheckZip'), 'btn', '', () => recheckZip(paper)));
  }
  const toggle = control(paper, true);
  $('actions').append(toggle);
  if (focus) ([...$('actions').children].find(el => el.textContent === focus) || toggle).focus({preventScroll: true});
  body.parentElement.scrollTop = scroll;
}

function renderStorage() {
  const section = $('storage');
  const storage = state.info?.storage;
  section.hidden = !transferPage || !storage;
  if (section.hidden) return;
  section.replaceChildren();
  for (const [label, key] of [['freeSpace', 'free'], ['reservedSpace', 'reserved'], ['availableSpace', 'available']]) {
    const metric = create('div', '', t(label));
    metric.append(create('strong', '', bytes(storage[key])));
    section.append(metric);
  }
  if (storage.free == null) section.append(create('p', 'failure', t('spaceUnavailable')));
  else if (storage.free < storage.reserved) section.append(create('p', 'failure', t('lowSpace')));
  if (storage.unknown) section.append(create('p', 'hint', t('unknownDownloads', {count: numeric(storage.unknown)})));
}

function updateBudget(paper) {
  const budget = $('budget');
  const confirm = $('confirmTransfer');
  if (!budget || !confirm || !paper) return;
  const available = state.info?.storage?.available;
  const needed = paper.remaining;
  let warning = '';
  if (paper.has_torrent && needed !== 0) {
    if (!Number.isFinite(available) || !Number.isFinite(needed)) warning = 'spaceUnavailable';
    else if (needed > available) warning = 'lowSpace';
  }
  confirm.disabled = busy || Boolean(warning) || !reviewNetwork || reviewNetwork !== state.info?.network;
  budget.replaceChildren();
  if (paper.has_torrent && needed > 0) {
    budget.append(t('spaceNeeded', {needed: bytes(needed), available: bytes(available)}));
  }
  if (warning) budget.append(create('p', 'failure', t(warning)));
}

function reviewTransfer(paper, opener) {
  if (!$('modal').open) showModal('reviewTransfer', opener);
  currentPaper = paper.id;
  reviewNetwork = state.info?.network || '';
  modalProblem = null;
  $('problem').textContent = '';
  modalNotice('');
  renderReview(paper);
  $('content').parentElement.scrollTop = 0;
  $('actions').querySelector('button').focus({preventScroll: true});
}

function renderReview(paper) {
  $('modalTitle').dataset.i18n = 'reviewTransfer';
  $('modalTitle').textContent = t('reviewTransfer');
  const body = $('content');
  body.replaceChildren(create('h3', '', paper.title || paper.id),
    fieldsList([t('scope'), networkLabel()], [t('totalSize'), paper.has_torrent ? bytes(paper.size) : t('unknownSize')],
      ['Info hash', create('code', '', paper.id)]),
    create('p', 'scopeNote ' + reviewNetwork, transferHint()));
  if (paper.has_torrent) {
    const files = create('ul', 'reviewFiles');
    files.tabIndex = 0;
    for (const file of paper.files) {
      const item = create('li');
      item.append(create('bdi', '', file.name), create('span', '', bytes(file.size)));
      files.append(item);
    }
    body.append(create('h4', '', t('files', {count: numeric(paper.files.length)})), files);
  } else {
    body.append(create('p', '', t(paper.metadata_only ? 'waitingMetadata' : 'metadataHint')));
  }
  if (paper.metadata_only) {
    $('actions').replaceChildren(button(t('pause'), 'btn', 'pause', () => changeTransfer(paper, 'pause')));
    return;
  }
  const budget = create('div');
  budget.id = 'budget';
  budget.setAttribute('role', 'status');
  body.append(budget, create('p', 'hint', t('reviewSaved')));
  const label = !paper.has_torrent ? 'getMetadata' : paper.remaining === 0 ? 'startSeed' : 'startDownload';
  const confirm = button(t(label), 'btn primary', 'play', () => {
    if (reviewNetwork && reviewNetwork === state.info?.network) {
      changeTransfer(paper, paper.has_torrent ? 'start' : 'metadata');
    }
  });
  confirm.id = 'confirmTransfer';
  $('actions').replaceChildren(button(t('cancelReview'), 'btn', '', dismiss), confirm);
  updateBudget(paper);
}

function setBusy(value) {
  busy = value;
  $('dismiss').disabled = busy;
  $('modal').setAttribute('aria-busy', busy);
  modalNotice(busy ? 'busy' : '');
  if (busy) {
    modalProblem = null;
    $('problem').textContent = '';
    showWarning(null);
  }
  for (const item of document.querySelectorAll('#actions button, .methods button, #papers .controls button, #archiveRows button, #add, #connect')) {
    if (busy && !item.disabled) {
      item.disabled = true;
      item.dataset.busy = '1';
    } else if (!busy && item.dataset.busy) {
      item.disabled = false;
      delete item.dataset.busy;
    }
  }
  if ($('submitPaper')) $('submitPaper').inert = busy;
}

async function submit(url, body) {
  if (busy) return;
  ++refreshVersion;
  pendingRefresh = false;
  setBusy(true);
  try {
    const result = await request(url, 'POST', body);
    if (!validPaper(result)) throw new ApiError('resultError');
    state.items = [result, ...state.items.filter(p => p.id !== result.id)];
    state.loaded = true;
    return result;
  } catch (error) {
    reportProblem(error instanceof ApiError ? error : 'submitError');
  } finally {
    setBusy(false);
  }
}

async function changeTransfer(paper, action) {
  const pause = action === 'pause';
  const suffix = pause ? '/pause' : '/' + action + '?network=' + encodeURIComponent(reviewNetwork);
  const result = await submit(paperPath(paper) + suffix);
  if (!result) {
    refresh();
    return;
  }
  filters();
  render();
  if (action === 'metadata') {
    renderReview(result);
    refresh();
    return;
  }
  const message = pause ? 'pausedNotice' : 'startedNotice';
  if ($('modal').open && currentPaper === paper.id) {
    renderDetail(result);
    modalNotice(message);
  } else notify(message);
  refresh();
}

function updateFileNames() {
  for (const picker of document.querySelectorAll('#submitPaper .filePicker')) {
    picker.querySelector('.fileName').textContent = picker.querySelector('input').files[0]?.name || t('noFile');
  }
}

function updateAddLabels() {
  const pdf = !$('submitPaper').querySelector('[data-panel="pdf"]').hidden;
  $('startLabel').textContent = t(pdf ? 'autoSeed' : 'autoDownload');
  $('startHint').textContent = transferHint();
  $('actions').querySelector('[type="submit"]').textContent = t(pdf ? 'register' : 'add');
  updateFileNames();
}

function addPaper(opener) {
  showModal('addPaper', opener);
  $('content').append($('addForm').content.cloneNode(true));
  const form = $('submitPaper');
  const submitButton = button('', 'btn primary');
  submitButton.type = 'submit';
  submitButton.setAttribute('form', form.id);
  const cancel = button('', 'btn', '', dismiss);
  cancel.dataset.i18n = 'cancel';
  $('actions').append(cancel, submitButton);
  localize($('modal'));
  form.addEventListener('change', event => {
    if (event.target.type === 'file') updateFileNames();
  });
  let mode = 'pdf';
  const methods = $('content').querySelectorAll('[data-mode]');
  function choose(nextMode) {
    mode = nextMode;
    for (const btn of methods) btn.setAttribute('aria-pressed', btn.dataset.mode === mode);
    for (const panel of form.querySelectorAll('[data-panel]')) panel.disabled = panel.hidden = panel.dataset.panel !== mode;
    modalProblem = null;
    $('problem').textContent = '';
    form.elements.review.checked = false;
    form.elements.review.disabled = !state.info;
    updateAddLabels();
  }
  choose(mode);
  for (const btn of methods) btn.addEventListener('click', () => choose(btn.dataset.mode));
  form.addEventListener('submit', async event => {
    event.preventDefault();
    const data = new FormData(form);
    const review = data.has('review');
    data.delete('review');
    const firstField = form.querySelector('fieldset:not([hidden]) :is(input,textarea)');
    const file = data.get('file');
    firstField.removeAttribute('aria-invalid');
    firstField.removeAttribute('aria-describedby');
    let problemKey;
    if (mode === 'magnet') {
      if (!data.get('magnet')?.trim()) problemKey = 'requiredMagnet';
    } else if (!firstField.files.length) problemKey = 'requiredFile';
    else if (file.size > (mode === 'pdf' ? 100 : 4) * 1024 ** 2) problemKey = 'tooLarge';
    if (problemKey) {
      reportProblem(problemKey);
      firstField.setAttribute('aria-invalid', 'true');
      firstField.setAttribute('aria-describedby', 'problem');
      firstField.focus();
      return;
    }
    const result = await submit(mode === 'pdf' ? '/api/publish' : '/api/import', data);
    if (!result) return;
    $('order').value = 'newest';
    clearFilters();
    if (review && state.info) reviewTransfer(result, opener);
    else {
      dismiss();
      notify('addedNotice');
    }
    refresh();
  });
}

$('add').addEventListener('click', () => addPaper($('add')));
$('searchForm').addEventListener('submit', event => {
  event.preventDefault();
  state.query = $('query').value.trim();
  render();
  $('listTitle').focus({preventScroll: true});
});
$('query').addEventListener('input', event => {
  if (!event.isComposing) {
    state.query = event.currentTarget.value.trim();
    render();
  }
});
$('query').addEventListener('compositionend', () => {
  state.query = $('query').value.trim();
  render();
});
$('order').addEventListener('change', render);
$('toggleFilters').addEventListener('click', () => {
  const btn = $('toggleFilters');
  btn.setAttribute('aria-expanded', btn.getAttribute('aria-expanded') !== 'true');
});

function route(resetScroll = true) {
  transferPage = location.hash === '#transfers';
  const catalogPage = location.hash === '#catalog';
  const target = transferPage ? '#transfers' : catalogPage ? '#catalog' : '#library';
  for (const link of document.querySelectorAll('nav a')) {
    if (link.hash === target) link.setAttribute('aria-current', 'page');
    else link.removeAttribute('aria-current');
  }
  $('layout').classList.toggle('transfers', transferPage);
  $('layout').hidden = catalogPage;
  if (catalogPage) $('archives').hidden = true;
  $('searchForm').hidden = transferPage || catalogPage;
  $('toggleFilters').hidden = transferPage;
  $('headline').textContent = catalogPage ? t('catalogHeadline') : transferPage ? t('transfers') : t('headline');
  $('summary').hidden = !transferPage;
  renderStorage();
  document.title = t(target.slice(1)) + ' · p2pXiv';
  catalog.route(catalogPage);
  if (!catalogPage) render();
  if (resetScroll) window.scrollTo(0, 0);
}
window.addEventListener('hashchange', () => route());

function updateViews(items, info) {
  const previous = state.items;
  const scopeChanged = info?.network !== state.info?.network;
  const mcpChanged = info?.mcp_read_only !== state.info?.mcp_read_only;
  const changed = !state.loaded || JSON.stringify(previous) !== JSON.stringify(items);
  state.items = items;
  state.info = info;
  state.loaded = true;
  updateNetworkLabels();
  renderStorage();
  if (mcpChanged && $('modal').open && $('modalTitle').dataset.i18n === 'mcpTitle') renderMcp();
  if (scopeChanged && $('submitPaper')) {
    $('submitPaper').elements.review.checked = false;
    $('submitPaper').elements.review.disabled = !info;
    $('startHint').textContent = transferHint();
  }
  if (reviewNetwork && $('modal').open) {
    const paper = items.find(item => item.id === currentPaper);
    if (!paper) dismiss();
    else if (scopeChanged || (active(paper) && !paper.metadata_only) || (paper.status === 'error' && !$('budget'))) {
      renderDetail(paper);
    } else if (paper.has_torrent && !$('budget')) renderReview(paper);
    else if (!paper.metadata_only && !$('budget')) renderDetail(paper);
    else updateBudget(paper);
  }
  if (!changed && !scopeChanged) return;
  const selected = document.activeElement;
  const selectedFilter = $('filters').contains(selected) ? selected.dataset.key : undefined;
  const filterGroup = selected.closest('#statuses, #categories');
  filters();
  if (selectedFilter !== undefined && filterGroup) {
    [...filterGroup.querySelectorAll('[data-key]')].find(el => el.dataset.key === selectedFilter)?.focus({preventScroll: true});
  }
  render();
  if ($('modal').open && currentPaper && !reviewNetwork) {
    const p = items.find(p => p.id === currentPaper);
    const prev = previous.find(p => p.id === currentPaper);
    if (p && (scopeChanged || p.status !== prev?.status || p.has_torrent !== prev?.has_torrent ||
      p.has_pdf !== prev?.has_pdf || receivedZipPath(p) !== receivedZipPath(prev) ||
      p.archive?.result !== prev?.archive?.result || p.archive?.checked_at !== prev?.archive?.checked_at)) renderDetail(p);
  }
}

async function refresh() {
  if (busy || pendingRefresh) return;
  pendingRefresh = true;
  const version = ++refreshVersion;
  const [papers, status] = await Promise.allSettled([request('/api/papers'), request('/api/status')]);
  if (version !== refreshVersion) return;
  pendingRefresh = false;
  const items = papers.value?.items;
  const server = status.value;
  const validInfo = server && ['local', 'public'].includes(server.network) &&
    [server.up, server.down, server.peers, server.port].every(Number.isFinite);
  if (!Array.isArray(items) || !items.every(validPaper)) {
    if (!state.loaded) $('papers').replaceChildren();
    showWarning(papers.status === 'rejected' ? papers.reason instanceof ApiError ? papers.reason : 'connectionError' : 'papersError', state.loaded);
    return;
  }
  updateViews(items, validInfo ? server : null);
  if (validInfo) showWarning(null);
  else showWarning(status.status === 'rejected' ? status.reason instanceof ApiError ? status.reason : 'connectionError' : 'networkError');
}

function updateNetworkLabels() {
  $('networkStatus').textContent = state.info ? networkLabel() : '';
  $('summary').textContent = state.info ? networkLabel() + '　' + rates(state.info) : networkLabel();
}

function setLanguage(next, remember = false) {
  if (!languages.includes(next) || !messages[next]) return;
  lang = next;
  if (remember) {
    try { localStorage.setItem(languageKey, lang); } catch { /* このタブの表示は切り替える。 */ }
    const url = new URL(location.href);
    if (url.searchParams.has('lang')) {
      url.searchParams.set('lang', lang);
      history.replaceState(history.state, '', url);
    }
  }
  document.documentElement.lang = lang;
  $('language').value = $('dialogLanguage').value = lang;
  formatDate = new Intl.DateTimeFormat(lang, {year: 'numeric', month: '2-digit', day: '2-digit'});
  collator = new Intl.Collator(lang, {numeric: true});
  localize(document);
  updateNetworkLabels();
  if (!state.loaded) $('listTitle').textContent = t('allPapers');
  else filters();
  route(false);
  if (warning) showWarning(warning.message, warning.stale);
  if ($('modal').open) {
    if ($('submitPaper')) updateAddLabels();
    else if (currentPaper) {
      const current = state.items.find(item => item.id === currentPaper);
      if (current) {
        if (reviewNetwork) renderReview(current);
        else renderDetail(current);
      }
    } else renderMcp();
    $('problem').textContent = messageText(modalProblem);
    modalNotice($('modalNotice').dataset.key, copiedKey);
  }
}

$('dialogLanguage').replaceChildren(...[...$('language').options].map(option => option.cloneNode(true)));
for (const picker of document.querySelectorAll('select.language')) {
  picker.addEventListener('change', () => setLanguage(picker.value, true));
}
const catalog = window.createCatalog();
drawSurface();
setLanguage(initialLanguage());
refresh();
document.addEventListener('visibilitychange', () => {
  if (!document.hidden) refresh();
});
setInterval(() => {
  if (!document.hidden && !busy && state.loaded && !$('warning').textContent) refresh();
}, 5000);
