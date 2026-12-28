import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import test from 'node:test';
import vm from 'node:vm';

const source = name => readFileSync(new URL('../static/' + name, import.meta.url), 'utf8');
const html = source('index.html');
const scripts = [...html.matchAll(/<script defer src="\/static\/([\w.-]+)"/g)].map(m => m[1]);
const key = 'a'.repeat(64);
const other = 'b'.repeat(64);
const id = 'c'.repeat(40);
const paper = {id, title: '選んだ論文', status: 'paused', has_pdf: true, has_torrent: true,
  files: [{name: 'dir/paper.PDF'}], magnet: '', progress: 1, created: '2025-01-02T00:00:00Z'};
const sub = {pubkey: key, label: '例', state: 'ready', seq: 1};
const catalog = {network: 'local', publisher: '', publishing: false, publication_state: 'stopped',
  subscriptions: [sub], recommendations: [{pubkey: other, label: '<i>候補</i>', source: key}]};
// 署名の真偽はAPIで検証する。ここでは公開フィールドの形式と受け渡しだけを扱う。
const pointer = {publisher: key, salt: '', seq: 2, infohash: 'd'.repeat(40), signature: 'e'.repeat(128)};
const published = {...catalog, publisher: key, seq: pointer.seq, infohash: pointer.infohash,
  publishing: true, publication_state: 'local', subscriptions: [], recommendations: []};
const tick = () => new Promise(resolve => setImmediate(resolve));

// HTMLの解釈や実通信は行わず、画面のイベントに対するDOMへの出力とfetchの入出力を検査する。
class Element {
  children = [];
  dataset = {};
  events = {};
  classList = {toggle() {}};
  value = '';
  constructor(tag) { this.tag = tag; }
  append(...children) { this.children.push(...children); }
  replaceChildren(...children) { this.children = children; }
  set textContent(value) { this.children = [String(value)]; }
  get textContent() { return this.children.map(c => c instanceof Element ? c.textContent : c).join(''); }
  set innerHTML(_) { throw Error('HTMLとして解釈不可'); }
  setAttribute(name, value) { this[name] = String(value); }
  removeAttribute(name) { delete this[name]; }
  addEventListener(type, handler) { this.events[type] = handler; }
  fire(type = 'click') {
    assert.ok(!this.disabled, this.textContent);
    this.events[type]({preventDefault() {}, currentTarget: this});
  }
  all() { return [this, ...this.children.filter(c => c instanceof Element).flatMap(c => c.all())]; }
  contains(node) { return this.all().includes(node); }
  closest() { return null; }
  select() { this.selected = true; }
  reset() { for (const field of this.all()) if (field.tag === 'input') field.value = ''; }
  focus() {}
  scrollIntoView() {}
}

async function screen({papers = [], result = () => ({items: [], total: 0}), current = catalog,
  reference = pointer, clipboard, onPost = () => current} = {}) {
  const elements = new Map([...html.split('<template')[0].matchAll(/<(\w+)[^>]* id="(\w+)"[^>]*>/g)]
    .map(([tag, type, name]) => [name, Object.assign(new Element(type), {hidden: tag.includes(' hidden')})]));
  const get = id => elements.get(id);
  get('language').options = [];
  const catalogLink = Object.assign(new Element('a'), {hash: '#catalog'});
  const root = get('catalogView');
  const all = () => [...get('catalogIntro').all(), ...root.all()];
  const document = {
    getElementById: get, createElement: tag => new Element(tag), createElementNS: (_, tag) => new Element(tag),
    documentElement: {}, activeElement: new Element('body'), addEventListener() {},
    querySelectorAll(selector) {
      if (selector === 'nav a') return [catalogLink];
      const attr = selector.match(/^\[data-(\w+)\]$/)?.[1];
      return attr ? all().filter(node => Object.hasOwn(node.dataset, attr)) : [];
    },
  };
  const calls = [];
  const timers = new Map();
  const fetch = async (path, init) => {
    const url = new URL(path, 'http://localhost');
    calls.push({path: url.pathname, params: url.searchParams, ...init});
    const json = async () => {
      if (init.method === 'POST') return onPost(url.pathname, JSON.parse(init.body));
      if (url.pathname === '/api/status') return {network: current.network, up: 0, down: 0, peers: 0, port: 1};
      if (url.pathname === '/api/papers') return {items: papers};
      if (url.pathname === '/api/catalog') return current;
      if (url.pathname === '/api/catalog/pointer') return reference;
      if (url.pathname === '/api/catalog/search') return {
        limit: Number(url.searchParams.get('limit')), offset: Number(url.searchParams.get('offset')),
        ...await result(url.searchParams),
      };
      throw Error(path);
    };
    return {ok: true, json};
  };
  const ctx = vm.createContext({window: {addEventListener() {}}, fetch, document, navigator: {language: 'ja', clipboard},
    URL, URLSearchParams, AbortSignal, location: new URL('http://localhost/#catalog'), setInterval() {},
    setTimeout(fn, ms) { timers.set(ms, fn); return ms; }, clearTimeout(ms) { timers.delete(ms); }});
  for (const script of scripts) vm.runInContext(source(script), ctx, {filename: script});
  await tick();
  assert.equal(catalogLink['aria-current'], 'page');
  assert.ok(get('layout').hidden && get('searchForm').hidden && !root.hidden);
  const find = predicate => {
    const match = all().find(predicate);
    assert.ok(match, String(predicate));
    return match;
  };
  const button = text => find(node => node.tag === 'button' && node.textContent === text);
  const posts = () => calls.filter(call => call.method === 'POST').map(call => {
    assert.equal(call.mode, 'same-origin');
    assert.equal(call.headers['X-P2PXiv'], '1');
    assert.equal(call.headers['Content-Type'], 'application/json');
    return [call.path, JSON.parse(call.body)];
  });
  return {calls, posts, find, button, ctx, root, all, timers};
}

test('入力できる公開鍵とBEP 46のリンクを限定し、6言語の表示を切り替える', async () => {
  const {ctx, root, posts} = await screen();
  assert.equal(ctx.catalogSubscriptionKey(' ' + key.toUpperCase()), key);
  const uri = 'magnet:?xs=urn:btpk:' + key;
  assert.equal(ctx.catalogSubscriptionKey(uri), uri);
  for (const invalid of [id, 'x'.repeat(64), 'magnet:?xt=urn:btih:' + id, uri + '&s=01', uri + '&tr=x', uri + '#x']) {
    assert.equal(ctx.catalogSubscriptionKey(invalid), '');
  }
  for (const lang of ['ja', 'en', 'zh', 'ko', 'es', 'fr']) {
    ctx.setLanguage(lang);
    const table = ctx.window.P2PXIV_MESSAGES[lang];
    assert.ok(root.textContent.includes(table.catalogSubscribe));
    assert.ok(root.textContent.includes(table.catalogCandidates));
    assert.ok(root.textContent.includes(table.catalogLocal));
    assert.ok(root.textContent.includes(table.catalogPointerPaste));
    assert.equal(ctx.window.translateP2pError('目録の署名を確認できません。', lang), table.catalogSignatureError);
    assert.equal(ctx.window.translateP2pError('自身の公開鍵は購読できません。', lang), table.catalogSelfError);
  }
  assert.deepEqual(posts(), []);
});

test('候補の表示・検索で購読せず、手動での購読、更新、解除だけを送る', async () => {
  const {root, posts, find, button, timers} = await screen({
    onPost: path => path.endsWith('/sync') ? {...catalog, subscriptions: [{...sub, state: 'queued'}]} : catalog,
  });
  assert.ok(root.textContent.includes('<i>候補</i>'));
  const form = find(n => n.className === 'catalogSubscribe');
  const field = find(n => n.id === 'catalogKey');
  field.value = 'bad';
  form.fire('submit');
  assert.deepEqual(posts(), []);
  const uri = 'magnet:?xs=urn:btpk:' + key;
  field.value = uri;
  find(n => n.id === 'catalogLabel').value = '  研究室 ';
  form.fire('submit');
  await tick();
  find(n => n.tag === 'button' && n['aria-label']?.startsWith('購読する')).fire();
  await tick();
  const input = find(n => n.tag === 'textarea');
  input.value = '{';
  button('手動更新').fire();
  assert.equal(posts().length, 2);
  input.value = JSON.stringify(pointer);
  button('手動更新').fire();
  await tick();
  assert.ok(root.textContent.includes('更新待ち'));
  timers.get(3000)();
  await tick();
  assert.ok(root.textContent.includes('更新済み'));
  button('購読解除').fire();
  await tick();
  assert.deepEqual(posts(), [
    ['/api/catalog/subscribe', {pubkey: uri, label: '研究室'}],
    ['/api/catalog/subscribe', {pubkey: other, label: '<i>候補</i>'}],
    ['/api/catalog/sync', {pubkey: key, pointer}], ['/api/catalog/unsubscribe', {pubkey: key}],
  ]);
});

test('発行側でコピーしたJSONを購読側へ貼り付け、手動更新でだけ署名付き参照を送る', async () => {
  const writes = [];
  const sender = await screen({current: published, clipboard: {writeText: async value => writes.push(value)}});
  sender.button('自分の目録').fire();
  assert.equal(sender.calls.filter(c => c.path === '/api/catalog/pointer').length, 0);
  sender.button('コピー').fire();
  await tick();
  assert.deepEqual(writes.map(value => JSON.parse(value)), [pointer]);
  assert.ok(sender.root.textContent.includes('署名付き参照（JSON）をコピーしました。'));
  assert.deepEqual(sender.calls.filter(c => c.path === '/api/catalog/pointer').map(c => c.method), ['GET']);
  assert.deepEqual(sender.posts(), []);
  const reader = await screen();
  const input = reader.find(n => n.tag === 'textarea');
  input.value = writes[0];
  input.fire('input');
  reader.ctx.setLanguage('en');
  const restored = reader.find(n => n.tag === 'textarea');
  assert.equal(restored.value, writes[0]);
  assert.deepEqual(reader.posts(), []);
  reader.button('Sync now').fire();
  await tick();
  assert.deepEqual(reader.posts(), [['/api/catalog/sync', {pubkey: key, pointer}]]);
  assert.equal(reader.find(n => n.tag === 'textarea').value, '');
});

test('コピーできない環境ではJSONを選択し、表示中と異なる版や余分な項目はコピーしない', async () => {
  const denied = await screen({current: published, clipboard: {async writeText() { throw Error('denied'); }}});
  denied.button('自分の目録').fire();
  denied.button('コピー').fire();
  await tick();
  const output = denied.find(n => n.tag === 'textarea' && n.readOnly);
  assert.ok(output.selected && !output.hidden);
  assert.deepEqual(JSON.parse(output.value), pointer);
  assert.ok(denied.root.textContent.includes('手動でコピーしてください'));
  for (const bad of [{seq: 3}, {publisher: other}, {extra: '非公開'}, {signature: null}]) {
    const writes = [];
    const sender = await screen({current: published, reference: {...pointer, ...bad},
      clipboard: {writeText: async value => writes.push(value)}});
    sender.button('自分の目録').fire();
    sender.button('コピー').fire();
    await tick();
    assert.deepEqual(writes, []);
    assert.ok(sender.find(n => n.tag === 'textarea' && n.readOnly).hidden);
    assert.ok(sender.root.textContent.includes('応答を読み取れません'));
  }
});

test('形式違反や別の購読先の参照は入力欄で案内し、同期APIには送らない', async () => {
  const {find, button, posts, root} = await screen();
  const input = find(n => n.tag === 'textarea');
  for (const bad of ['', '{', 'null', '[]', ...[{seq: -1}, {seq: '2'}, {signature: 'aa'}, {salt: '01'},
    {infohash: other}, {extra: '不要'}].map(change => JSON.stringify({...pointer, ...change}))]) {
    input.value = bad;
    input.fire('input');
    button('手動更新').fire();
    assert.equal(input['aria-invalid'], 'true');
    assert.ok(root.textContent.includes('省略せずに貼り付けてください'));
  }
  input.value = JSON.stringify({...pointer, publisher: other});
  input.fire('input');
  button('手動更新').fire();
  assert.ok(root.textContent.includes('この購読先と異なります'));
  assert.ok(find(n => n.tag === 'details' && n.contains(input)).open);
  assert.deepEqual(posts(), []);
});

test('公開モードでは参照の貼り付けや取得なしで従来どおり更新する', async () => {
  const {button, calls, all, posts} = await screen({current: {...catalog, network: 'public'}});
  assert.ok(!all().some(n => n.tag === 'textarea'));
  button('手動更新').fire();
  await tick();
  assert.deepEqual(posts(), [['/api/catalog/sync', {pubkey: key}]]);
  assert.ok(!calls.some(c => c.path === '/api/catalog/pointer'));
});

test('検索語とページを端末に送り、選択した版を停止状態で追加する', async () => {
  const local = {pubkey: 'local', id, title: '手元の版'};
  const remote = {pubkey: key, id: 'd'.repeat(64), title: '<img src=x>公開元の版'};
  const combined = {...local, sources: ['local', key], variants: [local, remote]};
  const {calls, posts, button, find, root} = await screen({
    papers: [paper],
    result: () => ({items: [combined], total: 21}),
    onPost: () => ({...paper, id: remote.id, has_pdf: false, has_torrent: false, files: []}),
  });
  assert.ok(root.textContent.includes(remote.title));
  assert.ok(root.textContent.includes('登録済み'));
  assert.ok(root.textContent.includes('例 · ' + key.slice(0, 8)));
  const query = '言語 & + DOI/123?';
  find(n => n.id === 'catalogQuery').value = query;
  find(n => n.className === 'catalogSearch').fire('submit');
  await tick();
  button('次のページ').fire();
  await tick();
  const search = calls.at(-1);
  assert.equal(search.path, '/api/catalog/search');
  assert.deepEqual(Object.fromEntries(search.params), {q: query, limit: '20', offset: '20'});
  assert.ok(button('次のページ').disabled);
  assert.deepEqual(posts(), []);
  button('一時停止で追加').fire();
  await tick();
  assert.deepEqual(posts(), [['/api/catalog/acquire', {pubkey: key, id: remote.id}]]);
  assert.ok(calls.every(call => !call.path.includes('/start') && !call.path.includes('/metadata')));
});

test('新しい検索の後に返った古い応答で結果を上書きしない', async () => {
  let resolve;
  const old = new Promise(done => { resolve = done; });
  const page = title => ({items: [{id, pubkey: 'local', title, sources: ['local'], variants: []}], total: 1});
  const {root, find} = await screen({result: params => params.get('q') === 'old' ? old : page('新版')});
  for (const query of ['old', 'new']) {
    find(n => n.id === 'catalogQuery').value = query;
    find(n => n.className === 'catalogSearch').fire('submit');
  }
  await tick();
  resolve(page('旧版'));
  await tick();
  assert.ok(root.textContent.includes('新版') && !root.textContent.includes('旧版'));
});

test('発行対象を登録済みPDFの書誌に限定し、確認、空版の発行、配信停止を分ける', async () => {
  const papers = [paper, {...paper, id: '1'.repeat(64)}, {...paper, id: '2'.repeat(40), sample: true},
    {...paper, id: '3'.repeat(40), files: [{name: 'archive.zip'}]},
    {...paper, id: '4'.repeat(40), has_torrent: false}, {...paper, id: '5'.repeat(40), archive: {}}];
  const {all, button, posts, root} = await screen({papers, reference: {...pointer, publisher: other},
    onPost: path => ({...published, publisher: other, subscriptions: [sub], publishing: path.endsWith('/publish')})});
  button('自分の目録').fire();
  const boxes = all().filter(n => n.type === 'checkbox');
  assert.deepEqual(boxes.map(n => n.value), [id, '1'.repeat(64), key]);
  assert.ok(boxes.every(n => !n.checked));
  for (const box of [boxes[0], boxes[2]]) {
    box.checked = true;
    box.fire('change');
  }
  button('発行内容を確認').fire();
  assert.ok(root.textContent.includes('選んだ論文'));
  assert.deepEqual(posts(), []);
  button('この内容で発行').fire();
  await tick();
  button('署名付き参照（JSON）').fire();
  await tick();
  const output = all().find(n => n.tag === 'textarea' && n.readOnly);
  assert.ok(output.selected && !output.hidden);
  assert.equal(JSON.parse(output.value).publisher, other);
  button('発行内容を確認').fire();
  assert.ok(root.textContent.includes('配信を続けます'));
  button('キャンセル').fire();
  assert.equal(posts().length, 1);
  button('発行内容を確認').fire();
  button('空の目録を発行').fire();
  await tick();
  button('配信を停止').fire();
  await tick();
  assert.deepEqual(posts(), [
    ['/api/catalog/publish', {ids: [id], recommendations: [key], network: 'local'}],
    ['/api/catalog/publish', {ids: [], recommendations: [], network: 'local'}],
    ['/api/catalog/stop', {}],
  ]);
});
