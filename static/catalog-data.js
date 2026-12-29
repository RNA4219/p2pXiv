'use strict';

// defer で共有する名前は catalogParts だけにまとめる。ここでは DOM や通信を使わない。
const catalogParts = {
  paperEligible(paper) {
    return !paper.sample && !paper.archive && paper.has_torrent === true &&
      /^(?:[0-9a-f]{40}|[0-9a-f]{64})$/i.test(paper.id) &&
      Array.isArray(paper.files) && paper.files.some(file => /\.pdf$/i.test(file.name));
  },

  subscriptionKey(text) {
    const key = text.trim();
    if (/^[a-f0-9]{64}$/i.test(key)) return key.toLowerCase();
    if (!key.startsWith('magnet:?') || key.includes('#') || key.length > 512) return '';
    const params = new URLSearchParams(key.slice(8));
    if (params.size !== 1 || !/^urn:btpk:[a-fA-F0-9]{64}$/.test(params.get('xs'))) return '';
    return key;
  },

  // 招待は公開鍵の入力補助。同期用の署名付き参照や追加フィールドは購読 API に渡さない。
  invitation(text) {
    if (text.length > 4096 || !text.trimStart().startsWith('{')) return null;
    let value;
    try { value = JSON.parse(text); } catch { return null; }
    if (value.schema !== 'p2pxiv-publisher-v1' || Object.keys(value).length !== 3 ||
        typeof value.pubkey !== 'string' || !/^[0-9a-f]{64}$/i.test(value.pubkey) ||
        typeof value.label !== 'string' || [...value.label].length > 120 ||
        /[\u0000-\u001f\u007f\u202a-\u202e\u2066-\u2069]/.test(value.label)) return null;
    return {pubkey: value.pubkey.toLowerCase(), label: value.label.trim()};
  },

  // コピーや送信の対象は、既存APIの公開フィールドのみ。署名の検証は同期APIで行う。
  validPointer(value) {
    const hex = (text, size) => typeof text === 'string' && text.length === size && /^[0-9a-f]+$/i.test(text);
    return value && typeof value === 'object' && !Array.isArray(value) &&
      Object.keys(value).every(k => ['publisher', 'salt', 'seq', 'infohash', 'signature'].includes(k)) &&
      hex(value.publisher, 64) && (value.salt === undefined || value.salt === '') &&
      Number.isSafeInteger(value.seq) && value.seq >= 0 && hex(value.infohash, 40) && hex(value.signature, 128);
  },

  parsePointer(text, pubkey) {
    let data;
    try { data = JSON.parse(text); } catch { return {error: 'catalogPointerInvalid'}; }
    if (!catalogParts.validPointer(data)) return {error: 'catalogPointerInvalid'};
    if (data.publisher.toLowerCase() !== pubkey) return {error: 'catalogPointerMismatch'};
    return {data};
  },

  syncDelay(info) {
    // 未取得の目録は初回同期まで複製を開始できない。購読の状態だけを監視する。
    const states = [info.publication_state, ...info.subscriptions.flatMap(s =>
      s.seq == null && s.replica_state === 'queued' ? [s.state] : [s.state, s.replica_state])];
    const pending = states.some(s => s === 'queued' || s === 'syncing');
    if (pending) return 3000;
    return info.network === 'public' && states.includes('retry') ? 15000 : 0;
  },

  librarySignature(library) {
    return JSON.stringify([library.loaded, library.items.map(p => [
      p.id, p.title, p.authors, p.abstract, p.category, p.license, p.doi, p.size, p.sha256, catalogParts.paperEligible(p),
    ])]);
  },

  publicationChanged(previous, data) {
    return data.network !== previous?.network || data.publisher !== previous?.publisher ||
      data.has_relations !== previous?.has_relations ||
      data.subscriptions.length !== previous?.subscriptions.length ||
      data.subscriptions.some((sub, i) => sub.pubkey !== previous.subscriptions[i].pubkey);
  },
};
