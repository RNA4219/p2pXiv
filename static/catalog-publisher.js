'use strict';

// 発行者だけが扱う選択と確認内容を保持し、送信時には現在の配布範囲を再照合する。
catalogParts.createPublisher = function ({
  create, button, translated, t, bytes, statusText, serverError, root, library, getInfo, networkMatches,
  post, request, ApiError, showError,
}) {
  let review = null;
  const selected = new Set();
  const recommended = new Set();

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
        const info = getInfo();
        if (!catalogParts.validPointer(pointer) || pointer.publisher !== info?.publisher ||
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

  function renderReview(info, papers, keys) {
    const included = papers.filter(p => selected.has(p.id));
    const referrals = keys.filter(sub => recommended.has(sub.pubkey));
    const empty = !review.ids.length && !review.recommendations.length;
    publisher.append(create('p', 'catalogScope', t(review.network === 'public' ? 'catalogPublic' : 'catalogLocal')),
      create('p', '', t(empty ? 'catalogEmptyWarning' : 'catalogPublishHint')),
      create('p', 'hint', t('catalogCopies')));
    if (info.has_relations) publisher.append(create('p', 'catalogScope', t('catalogRelationsWarning')));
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
      if (!review || !networkMatches(review.network)) {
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
  }

  function renderPublicationStatus(info) {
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

  function renderForm(info, papers, keys) {
    if (info.publisher) renderPublicationStatus(info);
    publisher.append(create('p', '', t('catalogPublishHint')));
    if (papers.length) publisher.append(choices(t('catalogPapers'), papers.map(p => [p.id, p.title]), selected));
    else publisher.append(create('p', 'hint', t(library.loaded ? 'catalogNoPapers' : 'loading')));
    if (keys.length) publisher.append(choices(t('catalogRecommend'), keys.map(s => [s.pubkey, s.label]), recommended));
    const check = button(t('catalogReview'), 'btn primary', '', () => {
      review = {
        ids: papers.filter(p => selected.has(p.id)).map(p => p.id),
        recommendations: keys.filter(s => recommended.has(s.pubkey)).map(s => s.pubkey),
        network: info.network,
      };
      renderPublisher(true);
    });
    check.disabled = !library.loaded || !networkMatches(info.network);
    publisher.append(check);
  }

  function renderPublisher(focus = false) {
    publisher.replaceChildren();
    const info = getInfo();
    if (publisher.hidden || !info) return;
    const heading = create('h2', '', t(review ? 'catalogReview' : 'catalogPublishTab'));
    heading.tabIndex = -1;
    publisher.append(heading);
    const papers = library.items.filter(catalogParts.paperEligible);
    const keys = info.subscriptions.filter(sub => sub.pubkey !== info.publisher);
    if (review) renderReview(info, papers, keys);
    else renderForm(info, papers, keys);
    if (focus) heading.focus();
  }

  function updateInfo(info, resetReview) {
    if (resetReview) review = null;
    const active = new Set(info.subscriptions.map(sub => sub.pubkey));
    for (const key of recommended) if (!active.has(key)) recommended.delete(key);
    if (!review) renderPublisher();
  }

  function updateLibrary() {
    review = null;
    const eligible = new Set(library.items.filter(catalogParts.paperEligible).map(p => p.id));
    for (const id of selected) if (!eligible.has(id)) selected.delete(id);
    renderPublisher();
  }

  return {
    element: publisher, toggle: publishToggle, render: renderPublisher, updateInfo, updateLibrary,
    cancelReview() { review = null; },
  };
};
