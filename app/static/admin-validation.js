/* Admin Portal HITL validation queue — CSP-safe, textContent-only DOM rendering. */
(function () {
  'use strict';

  var section = document.getElementById('review-section');
  if (!section) return;
  var BASE = section.getAttribute('data-base') || '';
  var CSRF = section.getAttribute('data-csrf-token') || '';

  function get(id) { return document.getElementById(id); }
  function el(tag, text, cls) {
    var node = document.createElement(tag);
    if (text !== undefined && text !== null) node.textContent = String(text);
    if (cls) node.className = cls;
    return node;
  }
  function clear(node) { while (node.firstChild) node.removeChild(node.firstChild); }

  function status(text, kind) {
    var node = get('rev-status');
    node.textContent = text;
    node.className = kind === 'error' ? 'auth-error' : 'hint';
  }

  function api(path, options) {
    var opts = options || {};
    opts.headers = Object.assign({ 'Accept': 'application/json' }, opts.headers || {});
    return fetch(BASE + path, opts).then(function (r) {
      return r.json().then(function (data) {
        if (!r.ok) throw new Error(data.error || 'HTTP ' + r.status);
        return data;
      });
    });
  }

  function selectItem(item) {
    get('rev-entity-type').value = item.entity_type;
    get('rev-entity-id').value = String(item.entity_id);
    get('rev-selected').textContent = item.entity_type + ' #' + item.entity_id +
      ' — ' + (item.rule_name || item.name || item.message || '').slice(0, 180);
    get('rev-note').value = '';
    get('rev-note').focus();
  }

  function renderQueue(data) {
    var body = get('review-queue-body');
    clear(body);
    (data.items || []).forEach(function (item) {
      var tr = el('tr');
      tr.appendChild(el('td', item.entity_type + ' #' + item.entity_id));
      var ref = item.rule_id ? (item.rule_id + (item.severity ? ' · ' + item.severity : '')) :
        (item.clarification_ids || 'geo');
      tr.appendChild(el('td', ref));
      var label = item.message || ([item.country, item.admin1, item.name].filter(Boolean).join(' / '));
      if (item.source_sheet) label = item.source_sheet + '!' + item.source_row + ' · ' + label;
      tr.appendChild(el('td', label));
      tr.appendChild(el('td', item.status || 'open'));
      var tdAction = el('td');
      var btn = el('button', 'Review', 'btn ghost');
      btn.type = 'button';
      btn.addEventListener('click', function () { selectItem(item); });
      tdAction.appendChild(btn);
      tr.appendChild(tdAction);
      body.appendChild(tr);
    });
    if (!data.items || !data.items.length) {
      var empty = el('tr');
      var td = el('td', 'No open items for this filter.');
      td.colSpan = 5;
      empty.appendChild(td);
      body.appendChild(empty);
    }
  }

  function renderSummary(data) {
    get('rev-open-dq').textContent = data.open_dq_issues === null ? 'n/a' : data.open_dq_issues;
    get('rev-draft-geo').textContent = data.draft_geo_admin2 === null ? 'n/a' : data.draft_geo_admin2;
    get('rev-decisions').textContent = data.decisions_total;
    var body = get('review-history-body');
    clear(body);
    (data.recent_decisions || []).forEach(function (d) {
      var tr = el('tr');
      tr.appendChild(el('td', String(d.decided_at).slice(0, 19).replace('T', ' ')));
      tr.appendChild(el('td', d.reviewer));
      tr.appendChild(el('td', d.entity_type + ' #' + d.entity_id));
      tr.appendChild(el('td', d.decision));
      tr.appendChild(el('td', d.note));
      body.appendChild(tr);
    });
    if (!data.recent_decisions || !data.recent_decisions.length) {
      var empty = el('tr');
      var td = el('td', 'No decisions recorded yet.');
      td.colSpan = 5;
      empty.appendChild(td);
      body.appendChild(empty);
    }
  }

  function loadQueue() {
    var qs = '?limit=50';
    var entityType = get('rev-type').value;
    var rule = get('rev-rule').value.trim();
    if (entityType) qs += '&entity_type=' + encodeURIComponent(entityType);
    if (rule) qs += '&rule=' + encodeURIComponent(rule);
    return api('/api/validation/queue' + qs).then(function (data) {
      renderQueue(data);
      status('Loaded ' + data.count + ' review item(s).');
    }).catch(function (err) { status('Queue load failed: ' + err.message, 'error'); });
  }

  function loadSummary() {
    return api('/api/validation/summary').then(renderSummary)
      .catch(function (err) { status('Summary load failed: ' + err.message, 'error'); });
  }

  var form = get('review-decision-form');
  var pendingDecision = 'confirmed';
  Array.prototype.forEach.call(form.querySelectorAll('.review-buttons button'), function (btn) {
    btn.addEventListener('click', function () {
      pendingDecision = btn.getAttribute('data-decision') || 'confirmed';
    });
  });
  form.addEventListener('submit', function (ev) {
    ev.preventDefault();
    var active = ev.submitter;
    if (active && active.getAttribute('data-decision')) {
      pendingDecision = active.getAttribute('data-decision');
    }
    if (!get('rev-entity-type').value || !get('rev-entity-id').value) {
      status('Select a queue item first.', 'error');
      return;
    }
    status('Recording decision...');
    api('/api/validation/decision', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', 'X-CSRF-Token': CSRF },
      body: JSON.stringify({
        entity_type: get('rev-entity-type').value,
        entity_id: Number(get('rev-entity-id').value),
        decision: pendingDecision,
        note: get('rev-note').value
      })
    }).then(function (result) {
      status('Recorded ' + result.decision.decision + ' for ' +
             result.decision.entity_type + ' #' + result.decision.entity_id + '.');
      get('rev-entity-type').value = '';
      get('rev-entity-id').value = '';
      get('rev-selected').textContent = 'Select an item from the queue above.';
      get('rev-note').value = '';
      return Promise.all([loadQueue(), loadSummary()]);
    }).catch(function (err) { status('Decision failed: ' + err.message, 'error'); });
  });

  get('rev-load').addEventListener('click', loadQueue);
  Promise.all([loadQueue(), loadSummary()]);
})();
