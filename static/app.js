'use strict';

const $ = id => document.getElementById(id);
const statusNames = {
  seeding: '配布中', downloading: '受信中', paused: '一時停止', checking: '検証中',
  metadata: '情報取得中', ready: '待機中', error: 'エラー',
};
const fields = new Map([['ネットワーク', 'network'], ['情報科学', 'computer'], ['電子出版', 'books']]);
const active = paper => ['seeding', 'downloading', 'checking', 'metadata'].includes(paper.status);
const category = paper => paper.category || '未分類';
const paperPath = paper => '/api/papers/' + encodeURIComponent(paper.id);
const formatDate = new Intl.DateTimeFormat('ja-JP', {year: 'numeric', month: '2-digit', day: '2-digit'});
const collator = new Intl.Collator('ja', {numeric: true});
const state = {items: [], info: null, category: '', statuses: new Set(), query: '', loaded: false};
let transferPage = false;
let dialogOpener = null;
let currentPaper = '';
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
    link.title = 'PDFを新しいタブで開く';
  } else link.download = '';
  return link;
}

function bytes(n) {
  if (!Number.isFinite(n) || n < 0) return '—';
  const unit = Math.min(4, Math.max(0, Math.floor(Math.log(n || 1) / Math.log(1024))));
  const value = n / (1024 ** unit);
  return value.toLocaleString('ja-JP', {maximumFractionDigits: value < 10 ? 1 : 0}) +
    ' ' + ['B', 'KiB', 'MiB', 'GiB', 'TiB'][unit];
}

function rates(info) {
  return info.peers + ' ピア　↓ ' + bytes(info.down) + '/s　↑ ' + bytes(info.up) + '/s';
}

function badge(paper) {
  return create('span', 'badge ' + paper.status, statusNames[paper.status]);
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

function errorText(error) {
  return error instanceof ApiError ? error.message : '接続できませんでした。p2pXivの起動状態を確認してください。';
}
class ApiError extends Error {}

async function request(url, method = 'GET', body) {
  const response = await fetch(url, {
    method, body, cache: 'no-store', mode: 'same-origin',
    signal: AbortSignal.timeout(method === 'GET' ? 12000 : 120000),
    headers: method === 'POST' ? {'X-P2PXiv': '1'} : {},
  });
  const data = await response.json().catch(() => null);
  if (!response.ok) {
    const detail = data?.detail;
    if (response.status < 500 && typeof detail === 'string') throw new ApiError(detail.slice(0, 500));
    throw new ApiError('処理できませんでした。接続を確認して一覧を更新してください。');
  }
  if (!data || typeof data !== 'object') throw new ApiError('応答を読み取れません。p2pXivの設定を確認してください。');
  return data;
}

function validPaper(paper) {
  return paper && typeof paper.id === 'string' && /^(?:[a-fA-F0-9]{40}|[a-fA-F0-9]{64})$/.test(paper.id)
    && typeof paper.title === 'string' && typeof paper.status === 'string' && Object.hasOwn(statusNames, paper.status)
    && typeof paper.has_pdf === 'boolean' && typeof paper.has_torrent === 'boolean'
    && typeof paper.magnet === 'string' && Number.isFinite(paper.progress)
    && paper.progress >= 0 && paper.progress <= 1 && Number.isFinite(Date.parse(paper.created));
}

function networkLabel() {
  if (!state.info) return '接続情報を取得できません';
  return state.info.network === 'public' ? '公開ネットワーク' : '端末内のみ';
}

function transferHint() {
  const scope = state.info?.network === 'public'
    ? '公開ネットワークでピアにIPアドレスが伝わります。'
    : state.info ? '現在の接続範囲はこの端末内です。' : '開始前にネットワークの設定を確認してください。';
  return scope + '受信中も取得済みの部分を配布します。共有が許可された資料だけを扱ってください。';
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
    const node = button(name || 'すべて', 'category', name ? fields.get(name) || 'pdf' : 'grid', () => {
      state.category = name;
      for (const control of $('categories').children) control.setAttribute('aria-pressed', control === node);
      render();
    });
    node.setAttribute('aria-pressed', name === state.category);
    node.dataset.key = name;
    node.append(create('span', 'amount', name ? categories.get(name) : state.items.length));
    $('categories').append(node);
  }
  $('statuses').replaceChildren();
  for (const [value, label] of Object.entries(statusNames)) {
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
    row.append(box, label, create('span', 'amount', statuses.get(value) || 0));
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
  const running = active(paper);
  const label = running ? '一時停止' : paper.progress === 1 ? '配布を開始' : '受信を開始';
  const btn = button(label, fromDialog ? 'btn primary' : 'btn', running ? 'pause' : 'play', () => {
    if (!fromDialog && !running && state.info?.network !== 'local') {
      showPaper(paper, btn);
      return;
    }
    changeTransfer(paper, running);
  });
  if (!fromDialog && !running && state.info?.network !== 'local') dialogTrigger(btn);
  btn.disabled = !running && !state.info;
  return btn;
}

function renderPaper(paper) {
  const article = create('article');
  article.dataset.id = paper.id;
  const main = create('div', 'details');
  const line = create('div', 'byline');
  line.append(create('span', 'field', category(paper)), formatDate.format(new Date(paper.created)));
  if (paper.size) line.append(create('span', '', bytes(paper.size)));
  const heading = create('h3');
  const title = dialogTrigger(button(paper.title || paper.id, 'title', '', () => showPaper(paper, title)));
  title.title = '論文の詳細と共有方法を表示';
  heading.append(title);
  main.append(line, heading);
  if (paper.authors) main.append(create('p', 'authors', paper.authors));
  if (!transferPage && paper.abstract) main.append(create('p', 'abstract', paper.abstract));
  if (transferPage || (!paper.has_pdf && paper.status !== 'error')) {
    const progress = create('progress');
    progress.max = 1;
    if (paper.status !== 'metadata') progress.value = paper.progress;
    progress.setAttribute('aria-label', '受信の進捗');
    const percent = paper.status === 'metadata' ? '情報取得中' : Math.round(paper.progress * 100) + '%';
    main.append(create('p', 'rate', percent + '　' + rates(paper)), progress);
  }
  if (paper.error) main.append(create('p', 'failure', paper.error));
  const actions = create('div', 'controls');
  actions.append(badge(paper));
  if (transferPage) actions.append(control(paper, false));
  else if (paper.has_pdf) actions.append(downloadLink(paper, 'pdf', 'PDF'));
  else {
    const more = dialogTrigger(button('詳細', 'btn', 'next', () => showPaper(paper, more)));
    actions.append(more);
  }
  article.append(cover(paper), main, actions);
  return article;
}

function normalize(text) {
  return text.normalize('NFKC').toLocaleLowerCase('ja');
}

function render() {
  if (!state.loaded) return;
  const words = normalize(state.query).split(/\s+/).filter(Boolean);
  const results = state.items.filter(p => {
    if (transferPage) return true;
    if (state.category && category(p) !== state.category) return false;
    if (state.statuses.size && !state.statuses.has(p.status)) return false;
    const haystack = normalize([p.title, p.authors, p.abstract, category(p), p.doi, p.id, p.license].join(' '));
    return words.every(word => haystack.includes(word));
  });
  const order = $('order').value;
  results.sort((a, b) => {
    if (order === 'title') return collator.compare(a.title, b.title);
    if (order === 'size') return b.size - a.size;
    return (Date.parse(b.created) - Date.parse(a.created)) * (order === 'oldest' ? -1 : 1);
  });
  $('listTitle').textContent = transferPage ? '転送一覧' : state.query ? '検索結果' : state.category || (state.statuses.size ? '絞り込み結果' : 'すべての論文');
  const count = results.length + '件';
  if ($('count').textContent !== count) $('count').textContent = count;
  if (!results.length) {
    const empty = create('div', 'empty');
    if (state.items.length) {
      empty.append(create('p', '', '条件に一致する論文がありません。'), button('絞り込みを解除', 'btn', '', () => {
        clearFilters();
        $('query').focus();
      }));
    } else {
      const add = dialogTrigger(button('論文を追加', 'btn primary', 'plus', () => addPaper(add)));
      empty.append(create('p', '', 'ライブラリに論文がありません。'), add);
    }
    $('papers').replaceChildren(empty);
    return;
  }
  const rows = new Map([...$('papers').children].map(el => [el.dataset.id, el]));
  const visible = new Set(results.map(paper => paper.id));
  for (const [id, element] of rows) if (!visible.has(id)) element.remove();
  // 変化のあった行だけを描き直し、キーボードの位置を保つ。
  results.forEach((paper, index) => {
    const signature = JSON.stringify([transferPage, state.info?.network, paper]);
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

function notify(message) {
  clearTimeout(noticeTimer);
  $('notice').textContent = message;
  noticeTimer = setTimeout(() => { $('notice').textContent = ''; }, 3500);
}

function reportProblem(message) {
  if ($('modal').open) {
    $('problem').textContent = message;
    $('problem').scrollIntoView({block: 'nearest'});
  } else {
    $('warning').replaceChildren(message, button('再読み込み', 'btn', '', refresh));
  }
}

function showModal(title, opener) {
  dialogOpener = opener;
  currentPaper = '';
  $('content').replaceChildren();
  $('actions').replaceChildren();
  $('problem').textContent = '';
  $('modalNotice').textContent = '';
  $('modalTitle').textContent = title;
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

function copyRow(label, value) {
  const row = create('div', 'copyRow');
  const input = create('input');
  input.setAttribute('aria-label', label);
  input.readOnly = true;
  input.value = value;
  const copy = button('コピー', 'btn', 'copy', async () => {
    try {
      await navigator.clipboard.writeText(value);
      $('modalNotice').textContent = label + 'をコピーしました。';
      $('modalNotice').scrollIntoView({block: 'nearest'});
    } catch {
      input.select();
      reportProblem('自動コピーできませんでした。選択した文字列を手動でコピーしてください。');
    }
  });
  copy.setAttribute('aria-label', label + 'をコピー');
  row.append(input, copy);
  return row;
}

$('connect').addEventListener('click', () => {
  showModal('MCP接続', $('connect'));
  $('content').append(
    create('p', '', '同じ端末のMCPクライアントに以下の接続先を設定します。'),
    copyRow('接続先URL', location.origin + '/mcp'),
    fieldsList(['通信方式', 'Streamable HTTP'], ['認証方式', 'Bearer トークン'],
      ['既定の保存先', create('code', '', 'data/mcp.token')]),
    create('p', 'hint', 'トークンファイルの内容をクライアントの認証設定に入力してください。トークンは第三者と共有しないでください。')
  );
});

function showPaper(paper, opener) {
  showModal('論文の詳細', opener);
  currentPaper = paper.id;
  renderDetail(paper);
}

function receivedZipPath(paper) {
  if (!paper || paper.has_pdf || paper.progress !== 1 || !['seeding', 'paused', 'ready'].includes(paper.status)) return '';
  const name = paper.files?.length === 1 ? paper.files[0]?.name : null;
  return typeof name === 'string' && /\.zip$/i.test(name) ? 'objects/' + paper.id + '/' + name : '';
}

function renderDetail(paper) {
  const body = $('content');
  const scroll = body.parentElement.scrollTop;
  const focus = document.activeElement.closest('#actions') ? document.activeElement.textContent : '';
  const zipPath = receivedZipPath(paper);
  const metadata = fieldsList(
    ['状態', badge(paper)], ['分野', category(paper)],
    ['登録日', formatDate.format(new Date(paper.created))], ['ライセンス', paper.license], ['DOI', paper.doi],
    ['サイズ', paper.size ? bytes(paper.size) : '情報取得前'],
    ['ZIPの保存先', zipPath ? create('code', '', zipPath) : null],
    ['Info hash', create('code', '', paper.id)], ['SHA-256', paper.sha256 ? create('code', '', paper.sha256) : null],
  );
  body.replaceChildren(create('h3', '', paper.title || paper.id));
  if (paper.authors) body.append(create('p', 'authors', paper.authors));
  if (paper.abstract) body.append(create('p', '', paper.abstract));
  body.append(metadata);
  if (Array.isArray(paper.files) && paper.files.length) {
    const files = create('details');
    files.append(create('summary', '', 'ファイル一覧（' + paper.files.length + '件）'));
    const list = create('ul');
    for (const file of paper.files) list.append(create('li', '', file.name + '　' + bytes(file.size)));
    files.append(list);
    body.append(files);
  }
  if (paper.magnet) body.append(copyRow('マグネットリンク', paper.magnet));
  if (paper.error) body.append(create('p', 'failure', paper.error));
  body.append(create('p', 'hint', transferHint()));
  $('actions').replaceChildren();
  if (paper.has_pdf) $('actions').append(downloadLink(paper, 'pdf', 'PDFを開く'));
  if (paper.has_torrent) $('actions').append(downloadLink(paper, 'torrent', '.torrent'));
  const toggle = control(paper, true);
  $('actions').append(toggle);
  if (focus) ([...$('actions').children].find(el => el.textContent === focus) || toggle).focus({preventScroll: true});
  body.parentElement.scrollTop = scroll;
}

function setBusy(value) {
  busy = value;
  $('dismiss').disabled = busy;
  $('modal').setAttribute('aria-busy', busy);
  $('modalNotice').textContent = busy ? '処理中です…' : '';
  if (busy) {
    $('problem').textContent = '';
    $('warning').replaceChildren();
  }
  for (const item of document.querySelectorAll('#actions button, .methods button, #papers .controls button, #add, #connect')) {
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
    if (!validPaper(result)) throw new ApiError('変更結果を読み取れませんでした。一覧を更新してください。');
    state.items = [result, ...state.items.filter(p => p.id !== result.id)];
    state.loaded = true;
    return result;
  } catch (error) {
    reportProblem(error instanceof ApiError ? error.message : '処理結果を確認できませんでした。再送前に一覧を確認してください。');
  } finally {
    setBusy(false);
  }
}

async function changeTransfer(paper, pause) {
  const result = await submit(paperPath(paper) + (pause ? '/pause' : '/start'));
  if (!result) return;
  filters();
  render();
  const message = pause ? '転送を一時停止しました。' : '転送を開始しました。';
  if ($('modal').open && currentPaper === paper.id) {
    renderDetail(result);
    $('modalNotice').textContent = message;
  } else notify(message);
  refresh();
}

function addPaper(opener) {
  showModal('論文を追加', opener);
  $('content').append($('addForm').content.cloneNode(true));
  const form = $('submitPaper');
  const submitButton = button('登録する', 'btn primary');
  submitButton.type = 'submit';
  submitButton.setAttribute('form', form.id);
  $('actions').append(button('キャンセル', 'btn', '', dismiss), submitButton);
  let mode = 'pdf';
  const methods = $('content').querySelectorAll('[data-mode]');
  function choose(nextMode) {
    mode = nextMode;
    for (const btn of methods) btn.setAttribute('aria-pressed', btn.dataset.mode === mode);
    for (const panel of form.querySelectorAll('[data-panel]')) panel.disabled = panel.hidden = panel.dataset.panel !== mode;
    $('problem').textContent = '';
    $('startLabel').textContent = mode === 'pdf' ? '登録後すぐに配布を開始する' : '追加後すぐに受信を開始する';
    form.elements.start.checked = false;
    form.elements.start.disabled = !state.info;
    $('startHint').textContent = transferHint();
    submitButton.textContent = mode === 'pdf' ? '登録する' : '追加する';
  }
  choose(mode);
  for (const btn of methods) btn.addEventListener('click', () => choose(btn.dataset.mode));
  form.addEventListener('submit', async event => {
    event.preventDefault();
    const data = new FormData(form);
    const firstField = form.querySelector('fieldset:not([hidden]) :is(input,textarea)');
    const file = data.get('file');
    firstField.removeAttribute('aria-invalid');
    firstField.removeAttribute('aria-describedby');
    if (file && file.size > (mode === 'pdf' ? 100 : 4) * 1024 ** 2) {
      reportProblem('ファイルが上限を超えています。小さいファイルを選択してください。');
      firstField.setAttribute('aria-invalid', 'true');
      firstField.setAttribute('aria-describedby', 'problem');
      firstField.focus();
      return;
    }
    const result = await submit(mode === 'pdf' ? '/api/publish' : '/api/import', data);
    if (!result) return;
    $('order').value = 'newest';
    clearFilters();
    dismiss();
    notify('論文を追加しました。');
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

function route() {
  transferPage = location.hash === '#transfers';
  const target = transferPage ? '#transfers' : '#library';
  for (const link of document.querySelectorAll('nav a')) {
    if (link.hash === target) link.setAttribute('aria-current', 'page');
    else link.removeAttribute('aria-current');
  }
  $('layout').classList.toggle('transfers', transferPage);
  $('searchForm').hidden = transferPage;
  $('toggleFilters').hidden = transferPage;
  $('headline').textContent = transferPage ? '転送' : '論文を探す';
  $('summary').hidden = !transferPage;
  document.title = (transferPage ? '転送' : 'ライブラリ') + ' · p2pXiv';
  render();
  window.scrollTo(0, 0);
}
window.addEventListener('hashchange', route);

function updateViews(items, info) {
  const previous = state.items;
  const scopeChanged = info?.network !== state.info?.network;
  const changed = !state.loaded || JSON.stringify(previous) !== JSON.stringify(items);
  state.items = items;
  state.info = info;
  state.loaded = true;
  $('networkStatus').textContent = info ? networkLabel() : '';
  $('summary').textContent = info ? networkLabel() + '　' + rates(info) : networkLabel();
  if (scopeChanged && $('submitPaper')) {
    $('submitPaper').elements.start.checked = false;
    $('submitPaper').elements.start.disabled = !info;
    $('startHint').textContent = transferHint();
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
  if ($('modal').open && currentPaper) {
    const p = items.find(p => p.id === currentPaper);
    const prev = previous.find(p => p.id === currentPaper);
    if (p && (scopeChanged || p.status !== prev?.status || p.has_torrent !== prev?.has_torrent ||
      p.has_pdf !== prev?.has_pdf || receivedZipPath(p) !== receivedZipPath(prev))) renderDetail(p);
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
  let problem = '';
  if (!validInfo) problem = status.status === 'rejected' ? errorText(status.reason) : '接続情報を読み取れませんでした。';
  if (!Array.isArray(items) || !items.every(validPaper)) {
    problem = papers.status === 'rejected' ? errorText(papers.reason) : '論文データを読み取れませんでした。';
    if (!state.loaded) $('papers').replaceChildren();
    else problem += ' 前回取得した一覧を表示しています。';
  } else {
    updateViews(items, validInfo ? server : null);
  }
  if (problem) $('warning').replaceChildren(problem, button('再読み込み', 'btn', '', refresh));
  else $('warning').replaceChildren();
}

drawSurface();
route();
refresh();
document.addEventListener('visibilitychange', () => {
  if (!document.hidden) refresh();
});
setInterval(() => {
  if (!document.hidden && !busy && state.loaded && !$('warning').textContent) refresh();
}, 5000);
