import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import test from 'node:test';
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
  for (const [, key] of source('app.js').matchAll(/\bt\('([a-zA-Z]+)'/g)) {
    assert.ok(Object.hasOwn(messages.ja, key), key);
  }
});

test('既知のAPIエラーを翻訳し、利用者のデータや未知のエラーは原文を維持する', () => {
  const known = ['論文が見つかりません。', '同じTorrentがすでに登録されています。',
    'ファイルサイズが上限を超えています。', 'title を 300 文字以内で入力してください。'];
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
