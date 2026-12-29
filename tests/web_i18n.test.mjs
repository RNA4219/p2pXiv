import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import test from 'node:test';
import { fileURLToPath } from 'node:url';
import vm from 'node:vm';

const source = name => readFileSync(new URL('../static/' + name, import.meta.url), 'utf8');
const html = source('index.html');
const context = vm.createContext({window: {}});
const scripts = [...html.matchAll(/<script defer src="\/static\/([\w.-]+)"/g)].map(m => m[1]);
assert.equal(scripts.pop(), 'app.js');
for (const file of scripts) vm.runInContext(source(file), context, {filename: file});
const {P2PXIV_MESSAGES: messages, translateP2pError} = context.window;
const langs = ['ja', 'en', 'zh', 'ko', 'es', 'fr'];
const slots = text => (text.match(/\{\w+\}/g) || []).sort();

test('言語選択と全メッセージのキー・置換箇所が一致する', () => {
  const options = [...html.matchAll(/<option value="(\w+)" lang="(\w+)"/g)];
  assert.deepEqual(options.map(m => m.slice(1)), langs.map(l => [l, l]));
  assert.deepEqual(Object.keys(messages).sort(), [...langs].sort());
  for (const lang of langs) {
    const table = messages[lang];
    assert.deepEqual(Object.keys(table).sort(), Object.keys(messages.ja).sort());
    for (const [key, value] of Object.entries(table)) {
      assert.ok(value.trim(), lang + ':' + key);
      assert.deepEqual(slots(value), slots(messages.ja[key]), lang + ':' + key);
    }
  }
  for (const [, key] of html.matchAll(/data-(?:i18n|label|placeholder)="(\w+)"/g)) {
    assert.ok(Object.hasOwn(messages.ja, key), key);
  }
  for (const file of [...scripts, 'app.js']) {
    for (const [, key] of source(file).matchAll(/\bt\('([a-zA-Z]+)'/g)) {
      assert.ok(Object.hasOwn(messages.ja, key), key);
    }
  }
});

test('事例集はミラーとの一致と元サイトの最終確認日時を別々に表示する', async () => {
  function create(tag, cls = '', text = '') {
    return {
      tag, cls, text, children: [],
      append(...nodes) { this.children.push(...nodes); },
      replaceChildren() { this.children = []; },
      setAttribute() {}, addEventListener() {},
    };
  }
  const data = {current: true, commit: 'a'.repeat(40), sha256: 'b'.repeat(64),
    unchanged: 3, added: [], removed: [], changed: []};
  const ui = vm.createContext({
    window: {P2PXIV_MESSAGES: Object.fromEntries(langs.map(lang => [lang, {}]))},
    state: {info: {network: 'public'}, items: []}, create, $: () => create('dialog'),
    t: key => messages[ui.lang][key], numeric: String, receivedZipPath: () => 'ok',
    button: (label, cls, icon, click) => ({...create('button'), click}), paperPath: () => '/api/papers/id',
    request: async () => data,
  });
  vm.runInContext(source('case-updates.js'), ui, {
    filename: fileURLToPath(new URL('../static/case-updates.js', import.meta.url)),
  });
  const stamp = '2026-12-29T10:35:00+09:00';
  for (const lang of langs) {
    ui.lang = lang;
    const body = create('div');
    ui.window.renderCaseUpdates(body, {id: 'id', title: 'Human-Slop-Papers'});
    const panel = body.children[0];
    const check = panel.children.find(item => item.id === 'case-check');
    const result = panel.children.at(-1);
    for (const current of [true, false]) {
      data.current = current;
      for (const state of ['stale', 'ok', null, 'invalid']) {
        data.source = state && {state, checked_at: stamp};
        await check.click();
        const [heading, line] = result.children;
        const table = messages[lang];
        assert.equal(heading.text, current ? table.caseCurrent : table.caseAvailable);
        assert.ok(line.text.includes(table.caseSourceCheck));
        assert.equal(result.children.some(item => item.text === table.caseSourceStale), state === 'stale');
        if (state === 'stale' || state === 'ok') {
          assert.equal(line.children[0].dateTime, stamp);
          assert.equal(line.children[0].text, new Date(stamp).toLocaleString(lang,
            {dateStyle: 'medium', timeStyle: 'long'}));
        } else assert.equal(line.children[0], table.caseSourceUnknown);
      }
    }
  }
});

test('事例集の更新は公開モードで明示的に確認し、受信済みの版は端末内で比較する', () => {
  const js = source('case-updates.js');
  assert.equal(typeof context.window.renderCaseUpdates, 'function');
  assert.match(source('app.js'), /window\.renderCaseUpdates\(body, paper\)/);
  assert.match(html, /href="\/static\/case-updates\.css"/);
  assert.match(js, /receivedZipPath\(paper\).*startsWith\('Human-Slop-Papers'\)/);
  assert.match(js, /state\.info\?\.network !== 'public'/);
  assert.match(js, /'\/case-updates' : '\/case-diff\/'/);
  assert.match(js, /request\(paperPath\(paper\) \+ endpoint, 'POST'\)/);
  assert.doesNotMatch(js, /\b(?:fetch|setInterval|setTimeout|localStorage|sessionStorage|innerHTML)\b|\.click\(|\/start['"]/);
  assert.match(js, /https:\/\/jimoto-llm\.org\/mirror-audit\.science\/seed\/human-slop-papers\//);
  assert.match(js, /releaseLink\('caseGuide', lang \+ '\/'\)/);
  assert.match(js, /releaseLink\('caseTorrent', 'latest\.torrent'\)/);
  for (const lang of langs) {
    const table = messages[lang];
    assert.match(table.caseRemoteHint, /jimoto-llm\.org/);
    assert.match(table.caseTorrent, /\.torrent/);
    for (const key of ['caseAdded', 'caseRemoved', 'caseChanged', 'caseUnchanged']) {
      assert.deepEqual(slots(table[key]), ['{count}']);
    }
    for (const [, key] of js.matchAll(/'(case[A-Z]\w+)'/g)) assert.ok(table[key], lang + ':' + key);
  }
});

test('既知のAPIエラーを翻訳し、利用者のデータや未知のエラーは原文を維持する', () => {
  const known = ['論文が見つかりません。', '同じTorrentがすでに登録されています。',
    'ファイルサイズが上限を超えています。', 'title を 300 文字以内で入力してください。',
    '保存したZIPが見つかりません。', 'ZIPのSHA-256が一致しません。配布を停止しました。',
    'ZIPを読み取れません。保存先を確認してください。'];
  for (const lang of langs) {
    for (const error of known) {
      const result = translateP2pError(error, lang);
      assert.ok(result);
      assert.equal(result === error, lang === 'ja', lang + ': ' + error);
      if (error.includes('300')) assert.match(result, /300/);
    }
    for (const raw of ['__proto__', 'constructor', '任意のタイトル', 'file.pdf', null]) {
      assert.equal(translateP2pError(raw, lang), raw);
    }
  }
});
