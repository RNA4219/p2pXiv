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
  getAttribute(name) { return this[name] ?? null; }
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
  reference = pointer, clipboard, onPost = () => current, postStatus = 200, relations = () => null} = {}) {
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
      if (url.pathname.startsWith('/api/catalog/relations/')) return relations(url.pathname.split('/').at(-1));
      if (url.pathname === '/api/catalog/search') return {
        limit: Number(url.searchParams.get('limit')), offset: Number(url.searchParams.get('offset')),
        ...await result(url.searchParams),
      };
      throw Error(path);
    };
    const status = init.method === 'POST' ? postStatus : 200;
    return {ok: status < 400, status, json};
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

test('目録の入力検査、再照会間隔と書誌の変更判定はDOMや通信を必要としない', () => {
  const ctx = vm.createContext({URLSearchParams});
  const dataFile = scripts.find(name => name === 'catalog-data.js');
  assert.ok(dataFile);
  vm.runInContext(source(dataFile), ctx, {filename: dataFile});
  const parts = vm.runInContext('catalogParts', ctx);
  assert.equal(parts.parsePointer(JSON.stringify(pointer), key).data.infohash, pointer.infohash);
  assert.equal(parts.parsePointer(JSON.stringify(pointer), other).error, 'catalogPointerMismatch');
  assert.equal(parts.parsePointer('{', key).error, 'catalogPointerInvalid');
  const waiting = {...catalog, network: 'public', publication_state: 'retry'};
  assert.equal(parts.syncDelay(catalog), 0);
  assert.equal(parts.syncDelay(waiting), 15000);
  assert.equal(parts.syncDelay({...waiting, subscriptions: [{...sub, replica_state: 'queued'}]}), 3000);
  const signature = changes => parts.librarySignature({loaded: true, items: [{...paper, ...changes}]});
  assert.equal(signature({progress: 0.5}), signature({progress: 1}));
  assert.notEqual(signature({}), signature({title: '別の書誌'}));
});

test('入力できる公開鍵とBEP 46のリンクを限定し、6言語の表示を切り替える', async () => {
  const {ctx, root, posts} = await screen();
  const {subscriptionKey} = vm.runInContext('catalogParts', ctx);
  assert.equal(subscriptionKey(' ' + key.toUpperCase()), key);
  const uri = 'magnet:?xs=urn:btpk:' + key;
  assert.equal(subscriptionKey(uri), uri);
  for (const invalid of [id, 'x'.repeat(64), 'magnet:?xt=urn:btih:' + id, uri + '&s=01', uri + '&tr=x', uri + '#x']) {
    assert.equal(subscriptionKey(invalid), '');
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

test('初期候補と紹介先を別々に表示し、鍵を確認して選んだ相手だけを購読する', async () => {
  const starter = {pubkey: 'f'.repeat(64), label: '地元のLLM（試験用）'};
  const {ctx, root, posts, find} = await screen({current: {...catalog, starters: [starter, sub]}});
  for (const lang of ['ja', 'en', 'zh', 'ko', 'es', 'fr']) {
    ctx.setLanguage(lang);
    const labels = ctx.window.P2PXIV_MESSAGES[lang];
    for (const name of ['catalogStarters', 'catalogCompareKey', 'catalogCandidates', 'catalogReplicaEnable']) {
      assert.ok(root.textContent.includes(labels[name]));
    }
  }
  assert.ok(root.textContent.includes(starter.pubkey));
  assert.deepEqual(posts(), []);
  find(n => n.className === 'catalogEntry' && n.textContent.includes(starter.label))
    .all().find(n => n.tag === 'button').fire();
  await tick();
  assert.deepEqual(posts(), [['/api/catalog/subscribe', starter]]);
});

test('招待JSONの公開鍵と表示名を事前に照合し、別形式や余分な項目を送信しない', async () => {
  const {posts, find} = await screen();
  const invite = {schema: 'p2pxiv-publisher-v1', pubkey: other.toUpperCase(), label: '<i>試験</i>'};
  const keyField = find(n => n.id === 'catalogKey');
  const preview = find(n => n.className === 'catalogInvitation');
  const form = find(n => n.className === 'catalogSubscribe');
  for (const bad of [pointer, {...invite, secret: 'x'}, {...invite, label: null}, {...invite, pubkey: id},
    {...invite, schema: 'other'}, {...invite, label: 'a'.repeat(121)}]) {
    keyField.value = JSON.stringify(bad);
    keyField.fire('input');
    form.fire('submit');
    assert.equal(preview.textContent, '');
  }
  keyField.value = JSON.stringify(invite, null, 2);
  keyField.fire('input');
  assert.ok(preview.textContent.includes(invite.label) && preview.textContent.includes(other));
  assert.deepEqual(posts(), []);
  form.fire('submit');
  await tick();
  assert.deepEqual(posts(), [['/api/catalog/subscribe', {pubkey: other, label: invite.label}]]);
  assert.equal(preview.textContent, '');
});

test('複製は確認後に購読先と配布範囲を指定して開始・解除し、同期中は状態だけを確認する', async () => {
  for (const network of ['local', 'public']) {
    const current = {...catalog, network, subscriptions: [{...sub, replicate: false, replica_state: 'stopped'}]};
    const {button, posts, timers, find, root} = await screen({current, onPost: (_, body) => {
      current.subscriptions = [{...sub, replicate: body.enabled, seeding: false,
        replica_state: body.enabled ? 'queued' : 'stopped'}];
      return {...current};
    }});
    button('目録の複製を維持').fire();
    const panel = find(n => n.className === 'catalogReplicaReview');
    assert.ok(!panel.hidden && panel.textContent.includes(key) && panel.textContent.includes('PDFは含みません'));
    assert.equal(panel.textContent.includes('接続元IPアドレス'), network === 'public');
    assert.equal(panel.textContent.includes('署名付き参照をそのまま'), network === 'public');
    button('キャンセル').fire();
    assert.ok(panel.hidden);
    assert.deepEqual(posts(), []);
    button('目録の複製を維持').fire();
    button('複製を開始').fire();
    await tick();
    assert.ok(root.textContent.includes('更新待ち'));
    current.subscriptions = [{...sub, replicate: true, seeding: true,
      replica_state: network === 'public' ? 'announced' : 'local'}];
    timers.get(3000)();
    await tick();
    assert.ok(root.textContent.includes('複製の状態　配信中'));
    assert.equal(root.textContent.includes('DHTに再告知済み'), network === 'public');
    button('目録の複製を解除').fire();
    assert.deepEqual(posts(), [['/api/catalog/replicate', {pubkey: key, enabled: true, network}]]);
    button('複製を停止').fire();
    await tick();
    assert.deepEqual(posts().at(-1), ['/api/catalog/replicate', {pubkey: key, enabled: false, network}]);
  }
});

test('複製失敗と再試行待ちを表示し、購読状態と区別する', async () => {
  const current = {...catalog, network: 'public', subscriptions: [
    {...sub, replicate: true, seeding: false, replica_state: 'retry', replica_error: '試験用エラー'},
  ]};
  const {root, timers, posts} = await screen({current});
  assert.ok(root.textContent.includes('更新済み') && root.textContent.includes('再試行待ち'));
  assert.ok(root.textContent.includes('試験用エラー') && timers.has(15000));
  assert.deepEqual(posts(), []);
});

test('初回の同期を待つローカル複製では定期通信せず、配布範囲が変われば再確認する', async () => {
  const current = {...catalog, subscriptions: [
    {...sub, seq: null, state: 'local', replicate: true, seeding: false, replica_state: 'queued'},
  ]};
  const {ctx, button, timers, posts, root} = await screen({current});
  assert.equal(timers.has(3000), false);
  assert.ok(root.textContent.includes('署名付きの参照情報と --peer'));
  button('目録の複製を解除').fire();
  vm.runInContext("state.info.network = 'public'", ctx);
  button('複製を停止').fire();
  assert.deepEqual(posts(), []);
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
  const selected = {pubkey: key, id: 'd'.repeat(64), catalog_seq: 7, catalog_infohash: 'e'.repeat(40)};
  const remote = {...selected, title: '<img src=x>公開元の版', license: 'CC BY 4.0'};
  const combined = {...local, sources: ['local', key], variants: [local, remote]};
  const {calls, posts, button, find, root} = await screen({
    papers: [paper],
    result: () => ({items: [combined], total: 21}),
    onPost: () => ({...paper, id: remote.id, has_pdf: false, has_torrent: false, files: []}),
  });
  assert.ok(root.textContent.includes(remote.title));
  const variant = find(n => n.className === 'catalogSource' && n.textContent.includes(remote.title));
  assert.ok(variant.textContent.includes(remote.license));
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
  assert.deepEqual(posts(), [['/api/catalog/acquire', selected]]);
  const updated = calls.filter(call => call.path === '/api/catalog/search').at(-1);
  assert.notEqual(updated, search);
  assert.deepEqual(Object.fromEntries(updated.params), {q: query, limit: '20', offset: '20'});
  assert.ok(calls.every(call => !call.path.includes('/start') && !call.path.includes('/metadata')));
});

test('代表行は検索時の版を送り、409 の後は新しいライセンスを確認せずに再登録しない', async () => {
  const selected = {pubkey: key, id, catalog_seq: 7, catalog_infohash: 'e'.repeat(40)};
  const item = {...selected, title: '同じ論文', license: 'CC BY 4.0', sources: [key], variants: []};
  const detail = '目録が更新されました。再検索して書誌とライセンスを確認してください。';
  const {button, posts, root, find} = await screen({
    result: () => ({items: [{...item}], total: 1}),
    postStatus: 409, onPost: () => ({detail}),
  });
  Object.assign(item, {catalog_seq: 8, catalog_infohash: 'f'.repeat(40), license: 'All rights reserved'});
  button('一時停止で追加').fire();
  await tick();
  assert.ok(root.textContent.includes(detail));
  assert.deepEqual(posts(), [['/api/catalog/acquire', selected]]);
  find(n => n.className === 'catalogSearch').fire('submit');
  await tick();
  assert.ok(root.textContent.includes(item.license));
  assert.equal(posts().length, 1);
});

test('出典と版の選択したIDだけを照会し、版・引用・査読を発行者別のテキストで表示する', async () => {
  const second = 'd'.repeat(64);
  const source = {id, title: '版違い', pubkey: key};
  const item = {...source, sources: [key, other], variants: [source, {...source, pubkey: other}, {...source, id: second}]};
  const text = '<a href="https://example.invalid">査読</a>\n検証待ち';
  const {calls, posts, root, all, ctx} = await screen({result: () => ({items: [item], total: 1}),
    relations: selected => ({id: selected, truncated: true,
      versions: [{pubkey: key, version: 2, previous: id}, {pubkey: other, version: null, previous: ''}],
      next_versions: [{pubkey: other, version: 3, id: '1'.repeat(40)}],
      cites: [{pubkey: key, id: '2'.repeat(40)}], cited_by: [{pubkey: other, id: '3'.repeat(40)}],
      reviews: [{pubkey: key, kind: 'review', text}, {pubkey: other, kind: 'verification', text: '確認済み'}]})});
  const requests = () => calls.filter(call => call.path.startsWith('/api/catalog/relations/'));
  const buttons = () => all().filter(n => n.tag === 'button' && n.textContent === '版・引用・査読を確認');
  assert.deepEqual(requests(), []);
  assert.equal(buttons().length, 2);
  buttons()[1].fire();
  await tick();
  assert.deepEqual(requests().map(r => [r.method, r.path]), [['GET', '/api/catalog/relations/' + second]]);
  const block = all().find(n => n.className === 'catalogRelations');
  for (const value of [text, '確認済み', '出典　例', key, other, '第2版', '第3版', id,
    '1'.repeat(40), '2'.repeat(40), '3'.repeat(40), '一部のみ表示']) assert.ok(block.textContent.includes(value));
  assert.ok(!block.textContent.includes('null'));
  buttons()[1].fire();
  assert.ok(!root.textContent.includes(text));
  for (const lang of ['en', 'zh', 'ko', 'es', 'fr']) {
    ctx.setLanguage(lang);
    assert.ok(root.textContent.includes(ctx.window.P2PXIV_MESSAGES[lang].catalogRelations));
  }
  assert.equal(requests().length, 1);
  assert.deepEqual(posts(), []);
});

test('関係情報のID不一致を拒否し、再試行で空の結果を示す', async () => {
  const item = {id, pubkey: key, title: '例', sources: [key], variants: []};
  let responseId = other;
  const {button, root} = await screen({result: () => ({items: [item], total: 1}),
    relations: () => ({id: responseId, truncated: false, versions: [], next_versions: [], cites: [], cited_by: [], reviews: []})});
  button('版・引用・査読を確認').fire();
  await tick();
  assert.ok(root.textContent.includes('応答を読み取れません'));
  responseId = id;
  button('版・引用・査読を確認').fire();
  await tick();
  assert.ok(root.textContent.includes('この端末に版・引用・査読の記録はありません'));
});

test('関係を含む既存の目録をWebから再発行するときだけ確認画面で警告する', async () => {
  for (const has_relations of [true, false]) {
    const {root, button, posts} = await screen({current: {...published, has_relations}});
    button('自分の目録').fire();
    assert.ok(!root.textContent.includes('新しい目録に含まれません'));
    button('発行内容を確認').fire();
    assert.equal(root.textContent.includes('新しい目録に含まれません'), has_relations);
    assert.deepEqual(posts(), []);
  }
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

test('発行確認中の定期照会は同期状態だけの変化では確認を保ち、購読先が変わると確認をやり直す', async () => {
  for (const changed of [false, true]) {
    const current = {...catalog, network: 'public'};
    const inProgress = {...current, subscriptions: [{...sub, state: 'syncing', pubkey: changed ? other : key}]};
    const {button, all, posts, timers} = await screen({current, onPost: () => inProgress});
    button('手動更新').fire();
    await tick();
    button('自分の目録').fire();
    button('発行内容を確認').fire();
    assert.ok(button('空の目録を発行'));
    timers.get(3000)();
    await tick();
    assert.equal(all().some(n => n.tag === 'button' && n.textContent === '空の目録を発行'), !changed);
    if (changed) assert.ok(button('発行内容を確認'));
    assert.deepEqual(posts(), [['/api/catalog/sync', {pubkey: key}]]);
  }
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
