'use strict';

// 確認ダイアログを含めた購読欄と、同期が成功するまで残す入力内容を管理する。
catalogParts.createSubscriptions = function ({
  create, button, translated, input, t, serverError, sourceName, statusText, post, showError, networkMatches,
}) {
  let pointerInputs = new Map();
  const sidebar = create('section', 'catalogSubscriptions');
  const subscriptionTitle = translated('h2', 'catalogSubscriptions');
  subscriptionTitle.tabIndex = -1;
  const starters = create('div');
  const subscriptions = create('div');
  const focusTitle = () => subscriptionTitle.focus({preventScroll: true});

  function createForm() {
    const subscribeForm = create('form', 'catalogSubscribe');
    const keyInput = input('text', 'catalogKey', 'catalogKey');
    keyInput.required = true;
    keyInput.maxLength = 4096;
    keyInput.spellcheck = false;
    keyInput.autocapitalize = 'off';
    keyInput.placeholder = 'magnet:?xs=urn:btpk:…';
    keyInput.setAttribute('aria-describedby', 'catalogKeyHint');
    const keyHint = translated('p', 'catalogKeyHint', 'hint');
    keyHint.id = 'catalogKeyHint';
    const invitation = create('div', 'catalogInvitation');
    invitation.setAttribute('role', 'status');
    let preview = null;
    function previewInvitation() {
      preview = catalogParts.invitation(keyInput.value);
      invitation.replaceChildren();
      if (!preview) return;
      if (preview.label) invitation.append(create('bdi', 'catalogName', preview.label));
      invitation.append(create('code', '', preview.pubkey), create('p', 'hint', t('catalogCompareKey')));
    }
    keyInput.addEventListener('input', previewInvitation);
    const labelInput = input('text', 'catalogLabel', 'catalogLabel');
    labelInput.maxLength = 120;
    const subscribe = translated('button', 'catalogSubscribe', 'btn');
    subscribe.type = 'submit';
    subscribe.disabled = true;
    for (const field of [keyInput, labelInput]) {
      const label = translated('label', field.dataset.label);
      label.htmlFor = field.id;
      subscribeForm.append(label, field);
      if (field === keyInput) subscribeForm.append(keyHint, invitation);
    }
    subscribeForm.append(subscribe);
    subscribeForm.addEventListener('submit', event => {
      event.preventDefault();
      const invite = catalogParts.invitation(keyInput.value);
      if (invite && (invite.pubkey !== preview?.pubkey || invite.label !== preview?.label)) {
        previewInvitation();
        return;
      }
      const pubkey = invite?.pubkey || catalogParts.subscriptionKey(keyInput.value);
      if (!pubkey) {
        showError('catalogBadKey');
        keyInput.focus();
        return;
      }
      post('subscribe', {pubkey, label: labelInput.value.trim() || invite?.label || ''}, 'catalogSubscribed', () => {
        subscribeForm.reset();
        previewInvitation();
        keyInput.focus({preventScroll: true});
      });
    });
    return {element: subscribeForm, subscribe, previewInvitation};
  }

  const form = createForm();
  sidebar.append(starters, subscriptionTitle, form.element, subscriptions);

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
        const result = catalogParts.parsePointer(field.value, sub.pubkey);
        if (result.data) return result.data;
        details.open = true;
        field.setAttribute('aria-invalid', 'true');
        error.textContent = t(result.error);
        field.focus();
        return null;
      },
    };
  }

  function candidate(rec, from) {
    const entry = create('div', 'catalogEntry');
    if (rec.label) entry.append(create('bdi', 'catalogName', rec.label));
    entry.append(create('code', '', rec.pubkey));
    if (from) entry.append(create('p', 'hint', t('catalogFrom', {source: sourceName(from)})));
    const action = button(t('catalogSubscribe'), 'btn', '', () => {
      post('subscribe', {pubkey: rec.pubkey, label: rec.label || ''}, 'catalogSubscribed', focusTitle);
    });
    action.setAttribute('aria-label', t('catalogSubscribe') + ' · ' + sourceName(rec.pubkey));
    entry.append(action);
    return entry;
  }

  function replicaControls(sub, network) {
    const box = create('div', 'catalogReplica');
    const enabled = !sub.replicate;
    const title = t(enabled ? 'catalogReplicaEnable' : 'catalogReplicaDisable');
    if (sub.replicate || sub.seeding || sub.replica_error) {
      const progress = sub.replica_state === 'announced' ? t('catalogReplicaAnnounced') :
        statusText({state: sub.replica_state});
      const sharing = t(sub.seeding ? 'catalogPublishing' : 'catalogStopped');
      box.append(create('p', 'hint', t('catalogReplicaStatus', {
        state: [sharing, progress === sharing ? '' : progress].filter(Boolean).join(' · '),
      })));
    }
    if (sub.replica_error) box.append(create('p', 'failure', serverError(sub.replica_error)));
    if (network === 'local' && sub.seq == null && sub.replica_state === 'queued') {
      box.append(create('p', 'hint', t('catalogLocalSync')));
    }
    const panel = create('div', 'catalogReplicaReview');
    panel.hidden = true;
    panel.tabIndex = -1;
    const toggle = button(title, 'btn', '', () => {
      toggle.hidden = true;
      panel.hidden = false;
      panel.focus();
    });
    toggle.setAttribute('aria-label', title + ' · ' + sourceName(sub.pubkey));
    const cancel = button(t('cancel'), 'btn', '', () => {
      panel.hidden = true;
      toggle.hidden = false;
      toggle.focus();
    });
    const confirm = button(t(enabled ? 'catalogReplicaStart' : 'catalogReplicaStop'), 'btn primary', '', () => {
      if (panel.hidden || !subscriptions.contains(panel)) return;
      if (!networkMatches(network)) {
        panel.hidden = true;
        toggle.hidden = false;
        showError('catalogReplicaScope');
        return;
      }
      post('replicate', {pubkey: sub.pubkey, enabled, network},
        enabled ? 'catalogReplicaEnabled' : 'catalogReplicaDisabled',
        focusTitle);
    });
    const controls = create('div', 'catalogActions');
    controls.append(cancel, confirm);
    panel.append(create('p', 'catalogName', title), create('code', '', sub.pubkey));
    if (enabled) {
      panel.append(create('p', '', t('catalogReplicaHint')),
        create('p', 'catalogScope', t(network === 'public' ? 'catalogReplicaPublic' : 'catalogLocal')));
    } else panel.append(create('p', '', t('catalogCopies')));
    panel.append(controls);
    box.append(toggle, panel);
    return box;
  }

  function subscriptionEntry(sub, network, previous) {
    const entry = create('div', 'catalogEntry');
    if (sub.label) entry.append(create('bdi', 'catalogName', sub.label));
    entry.append(create('code', '', sub.pubkey), create('p', 'hint', statusText(sub)));
    if (sub.error) entry.append(create('p', 'failure', serverError(sub.error)));
    const pointer = network === 'local' && pointerInput(sub, previous);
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
        post(action, data, success, focusTitle);
      });
      btn.setAttribute('aria-label', t(label) + ' · ' + sourceName(sub.pubkey));
      if (action === 'sync' && pointer) btn.disabled = ['queued', 'syncing'].includes(sub.state);
      actions.append(btn);
    }
    entry.append(actions, replicaControls(sub, network));
    return entry;
  }

  function render(info) {
    const previous = pointerInputs;
    pointerInputs = new Map();
    subscriptions.replaceChildren();
    starters.replaceChildren();
    form.previewInvitation();
    form.subscribe.disabled = !info;
    if (!info) return;
    const active = new Set(info.subscriptions.map(sub => sub.pubkey));
    const suggestions = (info.starters || []).filter(rec => !active.has(rec.pubkey));
    if (suggestions.length) {
      starters.append(create('h2', '', t('catalogStarters')), create('p', 'hint', t('catalogCompareKey')));
      for (const rec of suggestions) starters.append(candidate(rec));
    }
    if (!info.subscriptions.length) subscriptions.append(create('p', 'hint', t('catalogNoSubscriptions')));
    for (const sub of info.subscriptions) {
      subscriptions.append(subscriptionEntry(sub, info.network, previous.get(sub.pubkey)));
    }
    if (!info.recommendations.length) return;
    subscriptions.append(create('h2', '', t('catalogCandidates')), create('p', 'hint', t('catalogCandidatesHint')));
    for (const rec of info.recommendations) subscriptions.append(candidate(rec, rec.source));
  }

  return {element: sidebar, render, clearPointer(pubkey) { pointerInputs.delete(pubkey); }};
};
