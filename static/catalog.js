'use strict';

function catalogPaperEligible(paper) {
  return !paper.sample && !paper.archive && paper.has_torrent === true &&
    /^(?:[0-9a-f]{40}|[0-9a-f]{64})$/i.test(paper.id) &&
    Array.isArray(paper.files) && paper.files.some(file => /\.pdf$/i.test(file.name));
}

function catalogSubscriptionKey(text) {
  const key = text.trim();
  if (/^[a-f0-9]{64}$/i.test(key)) return key.toLowerCase();
  if (!key.startsWith('magnet:?') || key.includes('#') || key.length > 512) return '';
  const params = new URLSearchParams(key.slice(8));
  if (params.size !== 1 || !/^urn:btpk:[a-fA-F0-9]{64}$/.test(params.get('xs'))) return '';
  return key;
}

// コピーや送信の対象は、既存APIの公開フィールドのみ。署名の検証は同期APIで行う。
function validCatalogPointer(value) {
  const hex = (text, size) => typeof text === 'string' && text.length === size && /^[0-9a-f]+$/i.test(text);
  return value && typeof value === 'object' && !Array.isArray(value) &&
    Object.keys(value).every(k => ['publisher', 'salt', 'seq', 'infohash', 'signature'].includes(k)) &&
    hex(value.publisher, 64) && (value.salt === undefined || value.salt === '') &&
    Number.isSafeInteger(value.seq) && value.seq >= 0 && hex(value.infohash, 40) && hex(value.signature, 128);
}

// app.js の初期化後にだけ DOM と共通の翻訳・通信関数にアクセスする。
window.createCatalog = function () {
  const root = $('catalogView');
  const intro = $('catalogIntro');
  const limit = 20;
  let info = null;
  let page = null;
  let query = '';
  let offset = 0;
  let searchVersion = 0;
  let statusVersion = 0;
  let syncTimer;
  let saving = false;
  let librarySignature = '';
  let libraryNetwork;
  let review = null;
  let pointerInputs = new Map();
  const selected = new Set();
  const recommended = new Set();

  function translated(tag, key, style) {
    const node = create(tag, style);
    node.dataset.i18n = key;
    return node;
  }

  function input(type, name, key) {
    const node = create('input');
    node.type = type;
    node.id = node.name = name;
    node.autocomplete = 'off';
    node.dataset.label = key;
    return node;
  }

  const searchForm = create('form', 'catalogSearch');
  searchForm.setAttribute('role', 'search');
  const searchInput = input('search', 'catalogQuery', 'catalogHeadline');
  searchInput.maxLength = 500;
  searchInput.dataset.placeholder = 'searchHint';
  const submitSearch = translated('button', 'search', 'btn primary');
  submitSearch.type = 'submit';
  icon(searchForm, 'search');
  searchForm.append(searchInput, submitSearch);
  intro.append(searchForm, translated('p', 'catalogSearchHint', 'hint'));
  searchForm.addEventListener('submit', event => {
    event.preventDefault();
    query = searchInput.value.trim();
    search(0, true);
  });

  const top = create('div', 'catalogTop');
  const scope = create('p');
  const publishToggle = translated('button', 'catalogPublishTab', 'btn');
  publishToggle.type = 'button';
  publishToggle.setAttribute('aria-expanded', 'false');
  publishToggle.setAttribute('aria-controls', 'catalogPublisher');
  publishToggle.disabled = true;
  const publisher = create('section', 'catalogPublisher');
  publisher.id = 'catalogPublisher';
  publisher.hidden = true;
  publishToggle.addEventListener('click', () => {
    publisher.hidden = !publisher.hidden;
    publishToggle.setAttribute('aria-expanded', String(!publisher.hidden));
    review = null;
    if (!publisher.hidden) renderPublisher();
  });
  top.append(scope, publishToggle);
  const alert = create('div', 'catalogAlert');
  alert.setAttribute('role', 'alert');
  const activity = create('p', 'hint');
  activity.setAttribute('role', 'status');

  const layout = create('div', 'catalogLayout');
  const sidebar = create('section', 'catalogSubscriptions');
  const subscriptionTitle = translated('h2', 'catalogSubscriptions');
  subscriptionTitle.tabIndex = -1;
  const subscribeForm = create('form', 'catalogSubscribe');
  const keyInput = input('text', 'catalogKey', 'catalogKey');
  keyInput.required = true;
  keyInput.maxLength = 512;
  keyInput.spellcheck = false;
  keyInput.autocapitalize = 'off';
  keyInput.placeholder = 'magnet:?xs=urn:btpk:…';
  keyInput.setAttribute('aria-describedby', 'catalogKeyHint');
  const keyHint = translated('p', 'catalogKeyHint', 'hint');
  keyHint.id = 'catalogKeyHint';
  const labelInput = input('text', 'catalogLabel', 'catalogLabel');
  labelInput.maxLength = 120;
  const subscribe = translated('button', 'catalogSubscribe', 'btn');
  subscribe.type = 'submit';
  subscribe.disabled = true;
  for (const field of [keyInput, labelInput]) {
    const label = translated('label', field.dataset.label);
    label.htmlFor = field.id;
    subscribeForm.append(label, field);
    if (field === keyInput) subscribeForm.append(keyHint);
  }
  subscribeForm.append(subscribe);
  subscribeForm.addEventListener('submit', event => {
    event.preventDefault();
    const pubkey = catalogSubscriptionKey(keyInput.value);
    if (!pubkey) {
      showError('catalogBadKey');
      keyInput.focus();
      return;
    }
    post('subscribe', {pubkey, label: labelInput.value.trim()}, 'catalogSubscribed', () => {
      subscribeForm.reset();
      keyInput.focus({preventScroll: true});
    });
  });
  const subscriptions = create('div');
  sidebar.append(subscriptionTitle, subscribeForm, subscriptions);

  const results = create('section', 'catalogResults');
  const toolbar = create('div', 'toolbar');
  const resultsTitle = translated('h2', 'searchResults');
  resultsTitle.tabIndex = -1;
  const range = create('output', 'hint');
  const reload = translated('button', 'reload', 'btn');
  reload.type = 'button';
  reload.addEventListener('click', () => reloadCatalog());
  toolbar.append(resultsTitle, range, reload);
  const rows = create('div');
  const pager = create('div', 'catalogPager');
  const problem = create('p', 'failure');
  problem.setAttribute('role', 'alert');
  results.append(toolbar, translated('p', 'catalogTrust', 'hint'), problem, rows, pager);
  layout.append(sidebar, results);
  root.append(top, alert, activity, publisher, layout);

  function showError(error) {
    alert.replaceChildren();
    if (!error) return;
    alert.append(messageText(error), button(t('reload'), 'btn', '', reloadCatalog));
    alert.scrollIntoView({block: 'nearest'});
  }

  function sourceName(key) {
    if (key === 'local') return t('catalogRegistered');
    const label = info?.subscriptions.find(entry => entry.pubkey === key)?.label;
    const shortKey = key.slice(0, 8) + '…' + key.slice(-6);
    return label ? label + ' · ' + shortKey : shortKey;
  }

  function statusText(item) {
    const version = item.seq == null ? '' : t('catalogVersion', {seq: item.seq});
    const labels = new Map([
      ['local', 'localNetwork'], ['queued', 'catalogPending'], ['syncing', 'catalogSyncing'],
      ['ready', 'catalogReady'], ['error', 'error'], ['stopped', 'catalogStopped'],
      ['retry', 'catalogRetry'], ['announced', 'catalogPublishing'],
    ]);
    const label = labels.get(item.state);
    return [label ? t(label) : item.state, version].filter(Boolean).join(' · ');
  }

  function pointerInput(sub, previous) {
    const details = create('details', 'catalogSources catalogReference');
    const field = create('textarea', 'catalogPointer');
    field.setAttribute('aria-label', t('catalogPointer') + ' · ' + sourceName(sub.pubkey));
    field.maxLength = 4096;
    field.spellcheck = false;
    field.autocomplete = 'off';
    field.autocapitalize = 'off';
    field.value = previous?.field.value || '';
    details.open = previous?.details.open || false;
    const hint = create('p', 'hint', t('catalogPointerPaste'));
    const error = create('p', 'failure');
    hint.id = 'catalogPointerHint-' + sub.pubkey;
    error.id = 'catalogPointerError-' + sub.pubkey;
    error.setAttribute('role', 'alert');
    field.setAttribute('aria-describedby', hint.id + ' ' + error.id);
    field.addEventListener('input', () => {
      field.removeAttribute('aria-invalid');
      error.textContent = '';
    });
    details.append(create('summary', '', t('catalogPointer')), hint, field, error);
    pointerInputs.set(sub.pubkey, {details, field});
    return {
      details,
      read() {
        let data;
        try { data = JSON.parse(field.value); } catch { /* 入力欄の下で形式を案内する。 */ }
        const valid = validCatalogPointer(data);
        if (valid && data.publisher.toLowerCase() === sub.pubkey) return data;
        details.open = true;
        field.setAttribute('aria-invalid', 'true');
        error.textContent = t(valid ? 'catalogPointerMismatch' : 'catalogPointerInvalid');
        field.focus();
        return null;
      },
    };
  }

  function renderSubscriptions() {
    const previous = pointerInputs;
    pointerInputs = new Map();
    subscriptions.replaceChildren();
    subscribe.disabled = publishToggle.disabled = !info;
    scope.textContent = info ? t(info.network === 'public' ? 'catalogPublic' : 'catalogLocal') : t('networkUnavailable');
    if (!info) return;
    if (!info.subscriptions.length) subscriptions.append(create('p', 'hint', t('catalogNoSubscriptions')));
    for (const sub of info.subscriptions) {
      const entry = create('div', 'catalogEntry');
      if (sub.label) entry.append(create('bdi', 'catalogName', sub.label));
      entry.append(create('code', '', sub.pubkey), create('p', 'hint', statusText(sub)));
      if (sub.error) entry.append(create('p', 'failure', serverError(sub.error)));
      const pointer = info.network === 'local' && pointerInput(sub, previous.get(sub.pubkey));
      if (pointer) entry.append(pointer.details);
      const actions = create('div', 'catalogActions');
      for (const [action, label, success] of [
        ['sync', 'catalogSync', 'catalogSyncNotice'], ['unsubscribe', 'catalogUnsubscribe', 'catalogUnsubscribed'],
      ]) {
        const btn = button(t(label), 'btn', '', () => {
          const data = {pubkey: sub.pubkey};
          if (action === 'sync' && pointer) {
            data.pointer = pointer.read();
            if (!data.pointer) return;
          }
          post(action, data, success, () => subscriptionTitle.focus({preventScroll: true}));
        });
        btn.setAttribute('aria-label', t(label) + ' · ' + sourceName(sub.pubkey));
        if (action === 'sync' && pointer) btn.disabled = ['queued', 'syncing'].includes(sub.state);
        actions.append(btn);
      }
      entry.append(actions);
      subscriptions.append(entry);
    }
    if (!info.recommendations.length) return;
    subscriptions.append(create('h2', '', t('catalogCandidates')), create('p', 'hint', t('catalogCandidatesHint')));
    for (const rec of info.recommendations) {
      const entry = create('div', 'catalogEntry');
      if (rec.label) entry.append(create('bdi', 'catalogName', rec.label));
      const action = button(t('catalogSubscribe'), 'btn', '', () => {
        post('subscribe', {pubkey: rec.pubkey, label: rec.label || ''}, 'catalogSubscribed',
          () => subscriptionTitle.focus({preventScroll: true}));
      });
      action.setAttribute('aria-label', t('catalogSubscribe') + ' · ' + sourceName(rec.pubkey));
      entry.append(create('code', '', rec.pubkey), create('p', 'hint', t('catalogFrom', {source: sourceName(rec.source)})), action);
      subscriptions.append(entry);
    }
  }

  function acquireAction(item, localIds) {
    if (item.pubkey === 'local' || localIds.has(item.id)) return create('span', 'badge', t('catalogRegistered'));
    const add = button(t('catalogAcquire'), 'btn', 'plus', () =>
      post('acquire', {pubkey: item.pubkey, id: item.id}, 'catalogAcquired', () => {
        resultsTitle.focus({preventScroll: true});
        refresh();
      }));
    add.setAttribute('aria-label', t('catalogAcquire') + ' · ' + item.title + ' · ' + sourceName(item.pubkey));
    return add;
  }

  function renderResult(item, localIds) {
    const row = create('article', 'catalogResult');
    const byline = create('div', 'byline');
    if (item.category) byline.append(create('bdi', 'field', fieldLabel(item.category)));
    if (item.license) byline.append(create('bdi', '', item.license));
    if (item.size) byline.append(create('span', '', bytes(item.size)));
    const title = create('h3', '', item.title);
    title.dir = 'auto';
    row.append(byline, title);
    if (item.authors) row.append(create('p', 'authors', item.authors));
    if (item.abstract) row.append(create('p', 'abstract', item.abstract));
    const sources = create('details', 'catalogSources');
    const summary = create('summary', 'hint', t('catalogSources') + ' · ');
    item.sources.forEach((key, index) => {
      if (index) summary.append(' / ');
      summary.append(create('bdi', '', sourceName(key)));
    });
    sources.append(summary);
    for (const variant of item.variants.length ? item.variants : [item]) {
      const source = create('div', 'catalogSource');
      source.append(create('bdi', 'catalogName', variant.title || item.title),
        create('code', '', variant.pubkey === 'local' ? t('catalogRegistered') : variant.pubkey),
        create('code', '', 'ID · ' + variant.id));
      if (variant.doi) source.append(create('bdi', '', 'DOI · ' + variant.doi));
      if (variant.sha256) source.append(create('code', '', 'SHA-256 · ' + variant.sha256));
      if (variant.pubkey !== item.pubkey || variant.id !== item.id) source.append(acquireAction(variant, localIds));
      sources.append(source);
    }
    row.append(sources, acquireAction(item, localIds));
    return row;
  }

  function renderResults() {
    pager.replaceChildren();
    rows.replaceChildren();
    range.textContent = '';
    if (!page) return;
    const localIds = new Set(state.items.map(item => item.id));
    for (const item of page.items) {
      for (const v of item.variants) if (v.pubkey === 'local') localIds.add(v.id);
      rows.append(renderResult(item, localIds));
    }
    if (!page.total) {
      rows.append(create('p', 'empty', t('noResults')));
      return;
    }
    range.textContent = t('catalogRange', {
      start: numeric(page.offset + 1), end: numeric(page.offset + page.items.length), total: numeric(page.total),
    });
    if (page.total <= page.limit) return;
    const previous = button(t('catalogPrevious'), 'btn', '', () => search(Math.max(0, page.offset - page.limit), true));
    const next = button(t('catalogNext'), 'btn', '', () => search(page.offset + page.limit, true));
    previous.disabled = !page.offset;
    next.disabled = page.offset + page.limit >= page.total;
    pager.append(previous, next);
  }

  async function search(start, focus = false) {
    const version = ++searchVersion;
    offset = start;
    problem.textContent = '';
    rows.setAttribute('aria-busy', 'true');
    range.textContent = t('busy');
    try {
      const params = new URLSearchParams({q: query, limit, offset: start});
      const result = await request('/api/catalog/search?' + params);
      if (version !== searchVersion) return;
      if (!Array.isArray(result.items) || !Number.isSafeInteger(result.total) || result.total < 0 ||
          result.limit !== limit || result.offset !== start) throw new ApiError('responseError');
      if (start && start >= result.total) return search(0, focus);
      page = result;
      renderResults();
      if (focus && !root.hidden) resultsTitle.focus();
    } catch (error) {
      if (version !== searchVersion) return;
      page = null;
      renderResults();
      problem.textContent = messageText(error instanceof ApiError ? error : 'connectionError');
    } finally {
      if (version === searchVersion) rows.setAttribute('aria-busy', 'false');
    }
  }

  function choices(title, entries, selection) {
    const group = create('fieldset', 'catalogChoices');
    group.append(create('legend', '', title));
    for (const [id, name] of entries) {
      const label = create('label', 'check');
      const box = create('input');
      box.type = 'checkbox';
      box.value = id;
      box.checked = selection.has(id);
      box.addEventListener('change', () => {
        if (box.checked) selection.add(id);
        else selection.delete(id);
      });
      const text = create('span');
      if (name) text.append(create('bdi', '', name));
      text.append(create('code', '', id));
      label.append(box, text);
      group.append(label);
    }
    return group;
  }

  function publisherPointer() {
    const actions = create('div', 'catalogActions');
    const output = create('textarea', 'catalogPointer');
    output.setAttribute('aria-label', t('catalogPointer'));
    output.hidden = output.readOnly = true;
    output.spellcheck = false;
    const message = create('p', 'hint');
    message.setAttribute('role', 'status');
    const show = button(t('catalogPointer'), 'btn', '', () => load(false));
    const copy = button(t('copy'), 'btn', 'copy', () => load(true));
    copy.setAttribute('aria-label', t('copyLabel', {label: t('catalogPointer')}));
    actions.append(show, copy);
    publisher.append(create('p', 'hint', t('catalogPointerShare')), actions, output, message);

    async function load(copyText) {
      show.disabled = copy.disabled = true;
      output.hidden = true;
      output.value = '';
      message.textContent = t('busy');
      try {
        const pointer = await request('/api/catalog/pointer');
        if (root.hidden || publisher.hidden || !publisher.contains(output)) return;
        if (!validCatalogPointer(pointer) || pointer.publisher !== info?.publisher ||
            pointer.seq !== info.seq || pointer.infohash !== info.infohash) throw new ApiError('responseError');
        output.value = JSON.stringify(pointer);
        output.hidden = false;
        message.textContent = '';
        if (copyText) {
          try {
            await navigator.clipboard.writeText(output.value);
            message.textContent = t('copied', {label: t('catalogPointer')});
            return;
          } catch {
            message.textContent = t('copyError');
          }
        }
        output.focus();
        output.select();
      } catch (error) {
        message.textContent = '';
        showError(error instanceof ApiError ? error : 'connectionError');
      } finally {
        show.disabled = copy.disabled = false;
      }
    }
  }

  function renderPublisher(focus = false) {
    publisher.replaceChildren();
    if (publisher.hidden || !info) return;
    const heading = create('h2', '', t(review ? 'catalogReview' : 'catalogPublishTab'));
    heading.tabIndex = -1;
    publisher.append(heading);
    const papers = state.items.filter(catalogPaperEligible);
    const keys = info.subscriptions.filter(sub => sub.pubkey !== info.publisher);
    const included = papers.filter(p => selected.has(p.id));
    const referrals = keys.filter(sub => recommended.has(sub.pubkey));
    if (review) {
      const empty = !review.ids.length && !review.recommendations.length;
      publisher.append(create('p', 'catalogScope', t(review.network === 'public' ? 'catalogPublic' : 'catalogLocal')),
        create('p', '', t(empty ? 'catalogEmptyWarning' : 'catalogPublishHint')),
        create('p', 'hint', t('catalogCopies')));
      if (included.length) {
        publisher.append(create('strong', '', t('catalogPapers')));
        for (const p of included) {
          const entry = create('div', 'catalogSource');
          entry.append(create('bdi', 'catalogName', p.title), create('code', '', p.id));
          if (p.authors) entry.append(create('bdi', '', p.authors));
          if (p.abstract) entry.append(create('p', '', p.abstract));
          entry.append(create('bdi', 'hint', [p.category, p.license, p.doi, bytes(p.size)].filter(Boolean).join(' · ')));
          if (p.sha256) entry.append(create('code', '', 'SHA-256 · ' + p.sha256));
          publisher.append(entry);
        }
      }
      if (referrals.length) {
        publisher.append(create('strong', '', t('catalogRecommend')));
        for (const entry of referrals) publisher.append(create('code', '', entry.pubkey));
      }
      const actions = create('div', 'catalogActions');
      const cancel = button(t('cancel'), 'btn', '', () => {
        review = null;
        renderPublisher(true);
      });
      const confirm = button(t(empty ? 'catalogPublishEmpty' : 'catalogPublish'), 'btn primary', '', () => {
        if (!review || review.network !== info.network || (state.info && state.info.network !== review.network)) {
          showError('networkError');
          return;
        }
        post('publish', review, 'catalogPublished', () => {
          selected.clear();
          recommended.clear();
          review = null;
        });
      });
      actions.append(cancel, confirm);
      publisher.append(actions);
    } else {
      if (info.publisher) {
        const stateText = statusText({state: info.publication_state === 'local' && info.publishing
          ? 'announced' : info.publication_state, seq: info.seq});
        publisher.append(create('span', info.publishing ? 'badge' : 'hint', stateText),
          create('strong', '', t('catalogMyKey')), create('code', '', info.publisher));
        if (info.publication_error) publisher.append(create('p', 'failure', serverError(info.publication_error)));
        if (info.network === 'local' && info.publishing) publisherPointer();
        if (info.magnet) {
          const link = create('input');
          link.readOnly = true;
          link.value = info.magnet;
          link.setAttribute('aria-label', t('magnetLink'));
          link.addEventListener('focus', () => link.select());
          publisher.append(link);
        }
        if (info.infohash) publisher.append(create('code', '', 'Info hash · ' + info.infohash));
        if (info.publishing) {
          publisher.append(create('p', 'hint', t('catalogCopies')),
            button(t('catalogStop'), 'btn', '', () => post('stop', {}, 'catalogStopped')));
        }
      }
      publisher.append(create('p', '', t('catalogPublishHint')));
      if (papers.length) publisher.append(choices(t('catalogPapers'), papers.map(p => [p.id, p.title]), selected));
      else publisher.append(create('p', 'hint', t(state.loaded ? 'catalogNoPapers' : 'loading')));
      if (keys.length) publisher.append(choices(t('catalogRecommend'), keys.map(s => [s.pubkey, s.label]), recommended));
      const check = button(t('catalogReview'), 'btn primary', '', () => {
        review = {
          ids: papers.filter(p => selected.has(p.id)).map(p => p.id),
          recommendations: keys.filter(s => recommended.has(s.pubkey)).map(s => s.pubkey),
          network: info.network,
        };
        renderPublisher(true);
      });
      check.disabled = !state.loaded || (state.info && state.info.network !== info.network);
      publisher.append(check);
    }
    if (focus) heading.focus();
  }

  function setInfo(data, background = false) {
    if (!['local', 'public'].includes(data.network) || !Array.isArray(data.subscriptions) ||
        !Array.isArray(data.recommendations)) throw new ApiError('responseError');
    if (background && JSON.stringify(info) === JSON.stringify(data)) return;
    const changed = data.network !== info?.network || data.publisher !== info?.publisher ||
      JSON.stringify(data.subscriptions.map(s => s.pubkey)) !== JSON.stringify(info?.subscriptions.map(s => s.pubkey));
    info = data;
    if (changed || !background) review = null;
    for (const key of recommended) if (!info.subscriptions.some(s => s.pubkey === key)) recommended.delete(key);
    renderSubscriptions();
    if (!review) renderPublisher();
    if (background) search(offset);
    else if (page) renderResults();
  }

  // 購読・更新処理の完了は端末内の状態だけで確認する。同期を再要求しない。
  function pollSync() {
    clearTimeout(syncTimer);
    if (!info || root.hidden || saving) return;
    const states = [info.publication_state, ...info.subscriptions.map(s => s.state)];
    const pending = states.some(s => s === 'queued' || s === 'syncing');
    if (pending || (info.network === 'public' && states.includes('retry'))) {
      syncTimer = setTimeout(() => document.hidden ? pollSync() : loadInfo(true), pending ? 3000 : 15000);
    }
  }

  async function loadInfo(background = false) {
    clearTimeout(syncTimer);
    const version = ++statusVersion;
    try {
      const data = await request('/api/catalog');
      if (version === statusVersion) {
        setInfo(data, background);
        pollSync();
      }
    } catch (error) {
      if (version !== statusVersion) return;
      info = null;
      renderSubscriptions();
      renderPublisher();
      showError(error instanceof ApiError ? error : 'connectionError');
    }
  }

  function reloadCatalog() {
    if (saving) return;
    showError(null);
    loadInfo();
    search(offset);
  }

  async function post(action, data, success, onSuccess) {
    if (saving || !info) return;
    saving = true;
    clearTimeout(syncTimer);
    ++statusVersion;
    showError(null);
    activity.textContent = t('busy');
    layout.inert = publisher.inert = publishToggle.disabled = true;
    try {
      const result = await request('/api/catalog/' + action, 'POST', JSON.stringify(data));
      if (action === 'acquire') {
        if (!validPaper(result) || result.status !== 'paused' || result.id !== data.id) throw new ApiError('resultError');
      } else {
        if (action === 'sync') pointerInputs.delete(data.pubkey);
        setInfo(result);
      }
      layout.inert = publisher.inert = false;
      onSuccess?.();
      if (action === 'publish' || action === 'stop') renderPublisher(!root.hidden);
      else if (!root.hidden) search(action === 'acquire' ? offset : 0);
      if (!root.hidden) notify(success);
    } catch (error) {
      showError(error instanceof ApiError ? error : 'submitError');
    } finally {
      saving = false;
      layout.inert = publisher.inert = false;
      publishToggle.disabled = !info;
      activity.textContent = '';
      pollSync();
    }
  }

  // 転送速度などが変わるたびに選択欄を作り直さない。書誌・配布範囲の変更時は再確認する。
  function updateLibrary(reload = true) {
    const signature = JSON.stringify([state.loaded, state.items.map(p => [
      p.id, p.title, p.authors, p.abstract, p.category, p.license, p.doi, p.size, p.sha256, catalogPaperEligible(p),
    ])]);
    const network = state.info?.network;
    if (signature === librarySignature && network === libraryNetwork) return;
    const changedNetwork = network !== libraryNetwork;
    const changedItems = librarySignature && signature !== librarySignature;
    librarySignature = signature;
    libraryNetwork = network;
    review = null;
    const eligible = new Set(state.items.filter(catalogPaperEligible).map(p => p.id));
    for (const id of selected) if (!eligible.has(id)) selected.delete(id);
    renderPublisher();
    if (!reload || saving) return;
    if (changedNetwork && info && info.network !== network) loadInfo();
    if (changedItems) search(offset);
  }

  function route(visible) {
    const entering = visible && root.hidden;
    root.hidden = intro.hidden = !visible;
    if (!visible) {
      clearTimeout(syncTimer);
      ++searchVersion;
      ++statusVersion;
      review = null;
      return;
    }
    updateLibrary(false);
    renderSubscriptions();
    renderPublisher();
    renderResults();
    if (entering) reloadCatalog();
  }
  return {route, updateLibrary};
};
