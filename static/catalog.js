'use strict';

// app.js の初期化後にだけ DOM と共通の翻訳・通信関数にアクセスする。
window.createCatalog = function () {
  const root = $('catalogView');
  const intro = $('catalogIntro');
  let info = null;
  let statusVersion = 0;
  let syncTimer;
  let saving = false;
  let librarySignature = '';
  let libraryNetwork;
  const labels = new Map([
    ['local', 'localNetwork'], ['queued', 'catalogPending'], ['syncing', 'catalogSyncing'],
    ['ready', 'catalogReady'], ['error', 'error'], ['stopped', 'catalogStopped'],
    ['retry', 'catalogRetry'], ['announced', 'catalogPublishing'],
  ]);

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

  function sourceName(key) {
    if (key === 'local') return t('catalogRegistered');
    const label = info?.subscriptions.find(entry => entry.pubkey === key)?.label;
    const shortKey = key.slice(0, 8) + '…' + key.slice(-6);
    return label ? label + ' · ' + shortKey : shortKey;
  }

  function statusText(item) {
    const version = item.seq == null ? '' : t('catalogVersion', {seq: item.seq});
    const label = labels.get(item.state);
    return [label ? t(label) : item.state, version].filter(Boolean).join(' · ');
  }

  // 発行と複製の確認後に、API と端末の両方が確認時と同じ配布範囲かを調べる。
  function networkMatches(network) {
    return info?.network === network && (!state.info || state.info.network === network);
  }

  const common = {create, button, translated, t, post};
  const subscriptions = catalogParts.createSubscriptions({
    ...common, input, serverError, sourceName, statusText, showError, networkMatches,
  });
  const results = catalogParts.createResults({
    ...common, input, icon, numeric, fieldLabel, bytes, sourceName, root, intro, library: state,
    request, ApiError, messageText, reloadCatalog, refresh,
  });
  const publication = catalogParts.createPublisher({
    ...common, bytes, statusText, serverError, root, library: state, getInfo: () => info,
    networkMatches, request, ApiError, showError,
  });
  const {element: publisher, toggle: publishToggle} = publication;
  const top = create('div', 'catalogTop');
  const scope = create('p');
  top.append(scope, publishToggle);
  const alert = create('div', 'catalogAlert');
  alert.setAttribute('role', 'alert');
  const activity = create('p', 'hint');
  activity.setAttribute('role', 'status');

  const layout = create('div', 'catalogLayout');
  layout.append(subscriptions.element, results.element);
  root.append(top, alert, activity, publisher, layout);

  function showError(error) {
    alert.replaceChildren();
    if (!error) return;
    alert.append(messageText(error), button(t('reload'), 'btn', '', reloadCatalog));
    alert.scrollIntoView({block: 'nearest'});
  }

  function renderStatus() {
    publishToggle.disabled = !info;
    scope.textContent = info ? t(info.network === 'public' ? 'catalogPublic' : 'catalogLocal') : t('networkUnavailable');
    subscriptions.render(info);
  }

  function setInfo(data, background = false) {
    if (!['local', 'public'].includes(data.network) || !Array.isArray(data.subscriptions) ||
        !Array.isArray(data.recommendations) ||
        (data.starters !== undefined && !Array.isArray(data.starters))) throw new ApiError('responseError');
    if (background && JSON.stringify(info) === JSON.stringify(data)) return;
    const resetReview = !background || catalogParts.publicationChanged(info, data);
    info = data;
    renderStatus();
    publication.updateInfo(info, resetReview);
    if (background) results.search();
    else if (results.hasPage) results.render();
  }

  // 購読・更新処理の完了は端末内の状態だけで確認する。同期を再要求しない。
  function pollSync() {
    clearTimeout(syncTimer);
    if (!info || root.hidden || saving) return;
    const delay = catalogParts.syncDelay(info);
    if (delay) syncTimer = setTimeout(() => document.hidden ? pollSync() : loadInfo(true), delay);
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
      renderStatus();
      publication.render();
      showError(error instanceof ApiError ? error : 'connectionError');
    }
  }

  function reloadCatalog() {
    if (saving) return;
    showError(null);
    loadInfo();
    results.search();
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
        if (action === 'sync') subscriptions.clearPointer(data.pubkey);
        setInfo(result);
      }
      layout.inert = publisher.inert = false;
      onSuccess?.();
      if (action === 'publish' || action === 'stop') publication.render(!root.hidden);
      else if (!root.hidden) results.search(action === 'acquire' ? undefined : 0);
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
    const signature = catalogParts.librarySignature(state);
    const network = state.info?.network;
    if (signature === librarySignature && network === libraryNetwork) return;
    const changedNetwork = network !== libraryNetwork;
    const changedItems = librarySignature && signature !== librarySignature;
    librarySignature = signature;
    libraryNetwork = network;
    publication.updateLibrary();
    if (!reload || saving) return;
    if (changedNetwork && info && info.network !== network) loadInfo();
    if (changedItems) results.search();
  }

  function route(visible) {
    const entering = visible && root.hidden;
    root.hidden = intro.hidden = !visible;
    if (!visible) {
      clearTimeout(syncTimer);
      results.cancel();
      ++statusVersion;
      publication.cancelReview();
      return;
    }
    updateLibrary(false);
    renderStatus();
    publication.render();
    results.render();
    if (entering) reloadCatalog();
  }
  return {route, updateLibrary};
};
