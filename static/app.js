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

const {icon} = paperArt;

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

function render() {
  if (!$('catalogView').hidden) return catalog.updateLibrary();
  if (state.loaded) library.show({transferPage, lang, formatDate, collator});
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
  library.filters();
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
    library.clearFilters();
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
  library.refreshFilters();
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
  else library.filters();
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
const library = createLibraryView({state, render, showPaper, addPaper, control});
const catalog = window.createCatalog();
paperArt.drawSurface($('mesh'));
setLanguage(initialLanguage());
refresh();
document.addEventListener('visibilitychange', () => {
  if (!document.hidden) refresh();
});
setInterval(() => {
  if (!document.hidden && !busy && state.loaded && !$('warning').textContent) refresh();
}, 5000);
