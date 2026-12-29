'use strict';

// 検索語、ページ、応答の世代はこの画面だけで保持する。
catalogParts.createResults = function ({
  create, button, translated, input, t, icon, numeric, fieldLabel, bytes, sourceName,
  root, intro, library, post, request, ApiError, messageText, reloadCatalog, refresh,
}) {
  const limit = 20;
  let page = null;
  let query = '';
  let offset = 0;
  let searchVersion = 0;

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

  function acquireAction(item, localIds) {
    if (item.pubkey === 'local' || localIds.has(item.id)) return create('span', 'badge', t('catalogRegistered'));
    const {pubkey, id, catalog_seq, catalog_infohash} = item;
    const add = button(t('catalogAcquire'), 'btn', 'plus', () =>
      post('acquire', {pubkey, id, catalog_seq, catalog_infohash}, 'catalogAcquired', () => {
        resultsTitle.focus({preventScroll: true});
        refresh();
      }));
    add.setAttribute('aria-label', t('catalogAcquire') + ' · ' + item.title + ' · ' + sourceName(item.pubkey));
    return add;
  }

  function relationEntry(name, record) {
    const entry = create('div', 'catalogRelation');
    if (name === 'reviews') {
      if (!['review', 'verification'].includes(record.kind) || typeof record.text !== 'string') {
        throw new ApiError('responseError');
      }
      entry.append(create('strong', '', t(record.kind === 'review' ? 'catalogReviewNote' : 'catalogVerification')));
      const body = create('p', 'catalogNote', record.text);
      body.dir = 'auto';
      entry.append(body);
    } else {
      if (record.version != null) entry.append(create('strong', '', t('catalogVersion', {seq: record.version})));
      if (record.previous) entry.append(create('span', '', t('catalogPreviousVersion')),
        create('code', '', record.previous));
      if (record.id) entry.append(create('code', '', record.id));
    }
    entry.append(create('bdi', 'hint', t('catalogRelationSource', {source: sourceName(record.pubkey)})));
    if (record.pubkey !== 'local') entry.append(create('code', '', record.pubkey));
    return entry;
  }

  function renderRelations(data, id) {
    const groups = [
      ['versions', 'catalogVersions'], ['next_versions', 'catalogNextVersions'],
      ['cites', 'catalogCites'], ['cited_by', 'catalogCitedBy'], ['reviews', 'catalogReviews'],
    ];
    if (data?.id !== id || typeof data.truncated !== 'boolean' ||
        !groups.every(([name]) => Array.isArray(data[name]))) throw new ApiError('responseError');
    const result = create('div', 'catalogRelations');
    let any = false;
    for (const [name, heading] of groups) {
      if (!data[name].length) continue;
      any = true;
      result.append(create('h4', '', t(heading)));
      for (const record of data[name]) result.append(relationEntry(name, record));
    }
    if (!any) result.append(create('p', 'hint', t('catalogNoRelations')));
    if (data.truncated) result.append(create('p', 'catalogScope', t('catalogRelationsLimited')));
    return result;
  }

  function relationControls(id) {
    const block = create('div', 'catalogRelationControls');
    const content = create('div');
    content.setAttribute('role', 'status');
    const toggle = button(t('catalogRelations'), 'btn', '', async () => {
      if (toggle.disabled) return;
      if (toggle.getAttribute('aria-expanded') === 'true') {
        content.replaceChildren();
        toggle.setAttribute('aria-expanded', 'false');
        return;
      }
      toggle.disabled = true;
      content.textContent = t('loading');
      try {
        if (!/^[a-f0-9]{40}(?:[a-f0-9]{24})?$/.test(id)) throw new ApiError('responseError');
        const data = await request('/api/catalog/relations/' + id);
        if (!rows.contains(block)) return;
        content.replaceChildren(renderRelations(data, id));
        toggle.setAttribute('aria-expanded', 'true');
      } catch (error) {
        content.textContent = messageText(error instanceof ApiError ? error : 'connectionError');
      } finally {
        toggle.disabled = false;
      }
    });
    toggle.setAttribute('aria-expanded', 'false');
    toggle.setAttribute('aria-label', t('catalogRelations') + ' · ' + id);
    block.append(toggle, content);
    return block;
  }

  function renderSources(item, localIds) {
    const sources = create('details', 'catalogSources');
    const summary = create('summary', 'hint', t('catalogSources') + ' · ');
    item.sources.forEach((key, index) => {
      if (index) summary.append(' / ');
      summary.append(create('bdi', '', sourceName(key)));
    });
    sources.append(summary);
    const relations = new Set();
    for (const variant of item.variants.length ? item.variants : [item]) {
      const source = create('div', 'catalogSource');
      source.append(create('bdi', 'catalogName', variant.title || item.title),
        create('code', '', variant.pubkey === 'local' ? t('catalogRegistered') : variant.pubkey),
        create('code', '', 'ID · ' + variant.id));
      if (variant.license) source.append(create('bdi', '', variant.license));
      if (variant.doi) source.append(create('bdi', '', 'DOI · ' + variant.doi));
      if (variant.sha256) source.append(create('code', '', 'SHA-256 · ' + variant.sha256));
      if (!relations.has(variant.id)) {
        source.append(relationControls(variant.id));
        relations.add(variant.id);
      }
      if (variant.pubkey !== item.pubkey || variant.id !== item.id) source.append(acquireAction(variant, localIds));
      sources.append(source);
    }
    return sources;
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
    row.append(renderSources(item, localIds), acquireAction(item, localIds));
    return row;
  }

  function renderResults() {
    pager.replaceChildren();
    rows.replaceChildren();
    range.textContent = '';
    if (!page) return;
    const localIds = new Set(library.items.map(item => item.id));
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

  async function search(start = offset, focus = false) {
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

  return {
    element: results, render: renderResults, search,
    get hasPage() { return page !== null; },
    cancel() { ++searchVersion; },
  };
};
