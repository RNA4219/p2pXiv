'use strict';

// ライブラリと転送一覧の表示を担当する。操作の実行と画面遷移は app.js に返す。
function createLibraryView({state, render, showPaper, addPaper, control}) {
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
      const node = button(name ? fieldLabel(name) : t('all'), 'category', name ? fields.get(name) || 'pdf' : 'grid', () => {
        state.category = name;
        for (const control of $('categories').children) control.setAttribute('aria-pressed', control === node);
        render();
      });
      node.setAttribute('aria-pressed', name === state.category);
      node.dataset.key = name;
      node.append(create('span', 'amount', numeric(name ? categories.get(name) : state.items.length)));
      $('categories').append(node);
    }
    $('statuses').replaceChildren();
    for (const value of statusKeys) {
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
      row.append(box, t(value), create('span', 'amount', numeric(statuses.get(value) || 0)));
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

  function refreshFilters() {
    const selected = document.activeElement;
    const selectedFilter = $('filters').contains(selected) ? selected.dataset.key : undefined;
    const filterGroup = selected.closest('#statuses, #categories');
    filters();
    if (selectedFilter !== undefined && filterGroup) {
      [...filterGroup.querySelectorAll('[data-key]')].find(el => el.dataset.key === selectedFilter)?.focus({preventScroll: true});
    }
  }

  function renderArchives(transferPage) {
    const archives = state.items.filter(p => p.archive).sort((a, b) => Date.parse(b.created) - Date.parse(a.created));
    $('archives').hidden = transferPage || !archives.length;
    if ($('archives').hidden) return;
    $('archiveTitle').textContent = t('zipHistory', {count: numeric(archives.length)});
    const parent = $('archiveRows');
    const selected = document.activeElement.closest('#archiveRows button')?.dataset.id;
    const rows = archives.map(p => {
      const row = dialogTrigger(button('', 'archiveRow', '', () => {
        const item = state.items.find(item => item.id === p.id);
        if (item) showPaper(item, row);
      }));
      row.dataset.id = p.id;
      const summary = create('span', 'archiveName');
      summary.append(create('strong', '', p.title || p.id), create('small', '',
        archiveDate(p.created) + ' · ' + bytes(p.size) + ' · ' + p.archive.expected.slice(0, 12) + '…'));
      row.append(summary, archiveBadge(p.archive.result));
      return row;
    });
    parent.replaceChildren(...rows);
    if (selected) rows.find(row => row.dataset.id === selected)?.focus({preventScroll: true});
  }

  function renderPaper(paper, {transferPage, lang, formatDate}) {
    const article = create('article');
    article.dataset.id = paper.id;
    const main = create('div', 'details');
    const line = create('div', 'byline');
    line.append(create('span', 'field', fieldLabel(category(paper))), formatDate.format(new Date(paper.created)));
    if (paper.size) line.append(create('span', '', bytes(paper.size)));
    const heading = create('h3');
    const title = dialogTrigger(button(paper.title || paper.id, 'title', '', () => showPaper(paper, title)));
    title.title = t('showDetails');
    heading.append(title);
    main.append(line, heading);
    if (paper.authors) main.append(create('p', 'authors', paper.authors));
    if (!transferPage && paper.abstract) main.append(create('p', 'abstract', paper.abstract));
    if (transferPage || (!paper.has_pdf && paper.status !== 'error')) {
      const progress = create('progress');
      progress.max = 1;
      if (paper.status !== 'metadata') progress.value = paper.progress;
      progress.setAttribute('aria-label', t('progress'));
      const percent = paper.status === 'metadata' ? t('metadata') : paper.progress.toLocaleString(lang, {style: 'percent'});
      main.append(create('p', 'rate', percent + '　' + rates(paper)), progress);
    }
    if (paper.error) main.append(create('p', 'failure', serverError(paper.error)));
    const actions = create('div', 'controls');
    actions.append(badge(paper));
    if (transferPage) actions.append(control(paper, false));
    else if (paper.has_pdf) actions.append(downloadLink(paper, 'pdf', 'PDF'));
    else {
      const more = dialogTrigger(button(t('details'), 'btn', 'next', () => showPaper(paper, more)));
      actions.append(more);
    }
    article.append(paperArt.cover(fields.get(category(paper))), main, actions);
    return article;
  }

  function selectPapers({transferPage, lang, collator}, order) {
    const normalize = text => text.normalize('NFKC').toLocaleLowerCase(lang);
    const words = normalize(state.query).split(/\s+/).filter(Boolean);
    const results = state.items.filter(p => {
      if (transferPage) return true;
      if (state.category && category(p) !== state.category) return false;
      if (state.statuses.size && !state.statuses.has(p.status)) return false;
      const haystack = normalize([p.title, p.authors, p.abstract, category(p), fieldLabel(category(p)), p.doi, p.id,
        p.license, p.archive?.expected].join(' '));
      return words.every(word => haystack.includes(word));
    });
    return results.sort((a, b) => {
      if (order === 'title') return collator.compare(a.title, b.title);
      if (order === 'size') return b.size - a.size;
      return (Date.parse(b.created) - Date.parse(a.created)) * (order === 'oldest' ? -1 : 1);
    });
  }

  function show(options) {
    const {transferPage} = options;
    renderArchives(transferPage);
    const results = selectPapers(options, $('order').value);
    $('listTitle').textContent = transferPage ? t('transferList') : state.query ? t('searchResults') : fieldLabel(state.category) || (state.statuses.size ? t('filteredResults') : t('allPapers'));
    const count = t('count', {count: numeric(results.length)});
    if ($('count').textContent !== count) $('count').textContent = count;
    if (!results.length) {
      const empty = create('div', 'empty');
      if (state.items.length) {
        empty.append(create('p', '', t('noResults')), button(t('clearFilters'), 'btn', '', () => {
          clearFilters();
          $('query').focus();
        }));
      } else {
        const add = dialogTrigger(button(t('addPaper'), 'btn primary', 'plus', () => addPaper(add)));
        empty.append(create('p', '', t('emptyLibrary')), add);
      }
      $('papers').replaceChildren(empty);
      return;
    }
    updateRows(results, options);
  }

  function updateRows(results, options) {
    const {lang, transferPage} = options;
    const rows = new Map([...$('papers').children].map(el => [el.dataset.id, el]));
    const visible = new Set(results.map(paper => paper.id));
    for (const [id, element] of rows) if (!visible.has(id)) element.remove();
    // 変化のあった行だけを描き直し、キーボードの位置を保つ。
    results.forEach((paper, index) => {
      const signature = JSON.stringify([lang, transferPage, state.info?.network, paper]);
      let row = rows.get(paper.id);
      if (row?.signature !== signature) {
        const focused = row?.contains(document.activeElement) ? document.activeElement.className : null;
        const updated = renderPaper(paper, options);
        updated.signature = signature;
        row?.replaceWith(updated);
        row = updated;
        if (focused) [...row.querySelectorAll('button,a')].find(el => el.className === focused)?.focus({preventScroll: true});
      }
      const existing = $('papers').children[index];
      if (existing !== row) $('papers').insertBefore(row, existing || null);
    });
  }

  return {filters, refreshFilters, clearFilters, show};
}
