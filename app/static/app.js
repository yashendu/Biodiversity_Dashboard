/* Biodiversity Dashboard — vanilla JS, safe DOM rendering (textContent only). */
(function () {
  'use strict';

  var BASE = document.documentElement.getAttribute('data-base') || '';

  var GROUP_COLORS = {
    'Birds': '#c0392b', 'Fishes': '#2471a3', 'Reptiles': '#7d3c98',
    'Amphibians': '#16a085', 'Mammals': '#d35400', 'Insects': '#b7950b',
    'Annelids': '#a04000', 'Mollusca': '#8e44ad', 'Nematodes': '#2e86c1',
    'Algae': '#148f77', 'Pteridophytes': '#2e7d32', 'Fungi': '#a93226',
    'Lichens': '#5d6d7e', 'Virus': '#6c757d'
  };
  var FALLBACK_COLORS = ['#1f6f54', '#2874a6', '#b9770e', '#7d3c98', '#c0392b', '#148f77'];
  var GROUP_SYMBOLS = {
    'Birds': 'sp-birds', 'Fishes': 'sp-fishes', 'Reptiles': 'sp-reptiles',
    'Amphibians': 'sp-amphibians', 'Mammals': 'sp-default', 'Insects': 'sp-insects',
    'Annelids': 'sp-annelids', 'Mollusca': 'sp-mollusca', 'Nematodes': 'sp-nematodes',
    'Algae': 'sp-algae', 'Pteridophytes': 'sp-pteridophytes', 'Fungi': 'sp-fungi',
    'Lichens': 'sp-lichens', 'Virus': 'sp-virus'
  };
  var state = {
    overview: null, page: 1, pageSize: 50, filters: {}, tab: 'map',
    map: null, mapLayers: null, mapPoints: null, mapMarkers: {}, mapLoaded: false,
    lastFocus: null
  };
  var hooks = { discovery: null };

  function el(tag, text, cls) {
    var node = document.createElement(tag);
    if (text !== undefined && text !== null) node.textContent = String(text);
    if (cls) node.className = cls;
    return node;
  }

  function svgIcon(symbol, cls) {
    var svg = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
    if (cls) svg.setAttribute('class', cls);
    var use = document.createElementNS('http://www.w3.org/2000/svg', 'use');
    use.setAttribute('href', '#' + symbol);
    svg.appendChild(use);
    return svg;
  }

  function clear(node) { while (node.firstChild) node.removeChild(node.firstChild); }

  function setStatus(kind, text) {
    var dot = document.getElementById('status-dot');
    dot.className = 'status-dot ' + kind;
    document.getElementById('status-text').textContent = text;
  }

  function get(id) { return document.getElementById(id); }

  function api(path) {
    return fetch(BASE + path, { headers: { 'Accept': 'application/json' } }).then(function (r) {
      if (!r.ok) throw new Error('HTTP ' + r.status);
      return r.json();
    });
  }

  function autoPageSize() {
    var w = window.innerWidth || 1024;
    if (w < 600) return 12;
    if (w < 1000) return 25;
    return 50;
  }

  function colorFor(group) {
    if (GROUP_COLORS[group]) return GROUP_COLORS[group];
    var key = String(group || '');
    var hash = 0;
    for (var i = 0; i < key.length; i++) hash = (hash * 31 + key.charCodeAt(i)) >>> 0;
    return FALLBACK_COLORS[hash % FALLBACK_COLORS.length];
  }

  function illustrationFor(group, cls) {
    return svgIcon(GROUP_SYMBOLS[group] || 'sp-default', cls || 'sp-illustration');
  }

  function filtersFromForm() {
    var f = {};
    var map = {
      'f-q': 'q', 'f-country': 'country', 'f-admin1': 'admin1', 'f-admin2': 'admin2',
      'f-group': 'group', 'f-family': 'family', 'f-status': 'status', 'f-year': 'year',
      'f-min-elev': 'min_elev', 'f-max-elev': 'max_elev', 'f-reference': 'reference'
    };
    Object.keys(map).forEach(function (id) {
      var v = get(id).value.trim();
      if (v) f[map[id]] = v;
    });
    if (get('f-in-scope').checked) f.in_scope = 'true';
    var ps = get('f-page-size').value;
    state.pageSize = ps === 'auto' ? autoPageSize() : parseInt(ps, 10) || autoPageSize();
    return f;
  }

  function filterQuery() {
    return Object.keys(state.filters).map(function (k) {
      return encodeURIComponent(k) + '=' + encodeURIComponent(state.filters[k]);
    }).join('&');
  }

  function renderStats(o) {
    var s = o.stats || {};
    var items = [
      ['Records', s.records, 'provided dataset'],
      ['Species', state.overview.species_count, (s.groups || 0) + ' taxonomic groups'],
      ['Publications', s.publications, 'cited sources'],
      ['Countries', s.countries, s.admin1_count + ' states · ' + s.admin2_count + ' districts']
    ];
    var box = get('stats'); clear(box);
    items.forEach(function (pair) {
      var card = el('div', null, 'stat');
      card.appendChild(el('div', pair[1] === undefined ? '—' : String(pair[1]), 'num'));
      card.appendChild(el('div', pair[0], 'lbl'));
      card.appendChild(el('div', pair[2], 'stat-note'));
      box.appendChild(card);
    });
  }

  function renderBars(target, rows, labelKey) {
    clear(target);
    if (!rows || !rows.length) { target.appendChild(el('div', 'No data', 'loading')); return; }
    var max = Math.max.apply(null, rows.map(function (r) { return Number(r.count) || 0; })) || 1;
    rows.slice(0, 18).forEach(function (r) {
      var row = el('div', null, 'bar-row');
      row.appendChild(el('span', String(r[labelKey] || '(missing)'), 'bar-label'));
      row.appendChild(el('span', String(r.count), 'bar-count'));
      var track = el('div', null, 'bar-track');
      var fill = el('div', null, 'bar-fill');
      fill.style.width = Math.max(2, Math.round(100 * (Number(r.count) || 0) / max)) + '%';
      track.appendChild(fill); row.appendChild(track);
      target.appendChild(row);
    });
  }

  function fillSelect(id, values, current) {
    var sel = get(id); clear(sel);
    sel.appendChild(el('option', 'All', ''));
    values.forEach(function (v) {
      var opt = el('option', v);
      opt.value = v;
      if (v === current) opt.selected = true;
      sel.appendChild(opt);
    });
  }

  function loadOverview() {
    setStatus('busy', 'loading overview');
    return api('/api/overview').then(function (o) {
      state.overview = o;
      renderStats(o);
      renderBars(get('chart-group'), o.by_group, 'label');
      renderBars(get('chart-country'), o.by_country, 'label');
      renderBars(get('chart-status'), o.by_status, 'label');
      renderBars(get('chart-admin1'), (o.by_admin1 || []).slice(0, 18), 'label');
      fillSelect('f-country', (o.by_country || []).map(function (r) { return r.label; }), state.filters.country);
      fillSelect('f-group', (o.by_group || []).map(function (r) { return r.label; }), state.filters.group);
      fillSelect('f-status', (o.by_status || []).map(function (r) { return r.label; }), state.filters.status);
      setStatus('ready', 'ready');
      return o;
    }).catch(function (err) { setStatus('error', 'overview error'); console.error(err); });
  }

  function renderListColumn(parent, title, rows, key, onClick) {
    var col = el('div', null, 'geo-col');
    col.appendChild(el('h3', title + ' (' + rows.length + ')'));
    var list = el('div', null, 'list');
    rows.forEach(function (r) {
      var name = r[key];
      var btn = el('button', null, 'list-item');
      btn.type = 'button';
      btn.appendChild(el('span', name || '(missing)', 'name'));
      btn.appendChild(el('span', (r.records || 0) + ' rec · ' + (r.species || 0) + ' sp', 'count'));
      btn.addEventListener('click', function () { onClick(r); });
      list.appendChild(btn);
    });
    if (!rows.length) list.appendChild(el('div', 'No matching records', 'loading'));
    col.appendChild(list);
    parent.appendChild(col);
  }

  function loadGeography() {
    var target = get('geo-grid');
    setStatus('busy', 'loading geography');
    return api('/api/geography?' + filterQuery()).then(function (g) {
      clear(target);
      renderListColumn(target, 'Country', g.countries, 'name', function (r) {
        state.filters.country = r.name; syncForm(); applyFilters();
      });
      renderListColumn(target, 'State / Province / UT', g.admin1, 'name', function (r) {
        state.filters.country = r.country || ''; state.filters.admin1 = r.name; syncForm(); applyFilters();
      });
      renderListColumn(target, 'District', g.admin2, 'name', function (r) {
        state.filters.country = r.country || ''; state.filters.admin1 = r.admin1 || '';
        state.filters.admin2 = r.name; syncForm(); applyFilters();
      });
      setStatus('ready', 'ready');
    }).catch(function (err) { setStatus('error', 'geography error'); console.error(err); });
  }

  function loadTaxa() {
    var target = get('taxa-grid');
    setStatus('busy', 'loading taxa');
    return api('/api/taxa?' + filterQuery()).then(function (t) {
      clear(target);
      renderListColumn(target, 'Taxon group', t.groups, 'name', function (r) {
        state.filters.group = r.name; syncForm(); applyFilters();
      });
      renderListColumn(target, 'Family', t.families, 'name', function (r) {
        state.filters.group = r.taxon_group || '';
        state.filters.family = r.name;
        syncForm(); applyFilters();
      });
      var speciesCol = el('div', null, 'taxa-col');
      speciesCol.appendChild(el('h3', 'Species (' + t.species.length + ' shown)'));
      var list = el('div', null, 'list');
      t.species.forEach(function (s) {
        var btn = el('button', null, 'list-item'); btn.type = 'button';
        btn.appendChild(el('span', s.accepted_name || s.reported_name, 'name'));
        btn.appendChild(el('span', s.taxon_group, 'count'));
        btn.addEventListener('click', function () { openSpecies(s.species_id); });
        list.appendChild(btn);
      });
      if (!t.species.length) list.appendChild(el('div', 'No matching species', 'loading'));
      speciesCol.appendChild(list); target.appendChild(speciesCol);
      setStatus('ready', 'ready');
    }).catch(function (err) { setStatus('error', 'taxa error'); console.error(err); });
  }

  function loadRecords() {
    var body = get('records-body');
    var q = '/api/occurrences?' + filterQuery() +
      (filterQuery() ? '&' : '') + 'page=' + state.page + '&page_size=' + state.pageSize;
    setStatus('busy', 'loading records');
    return api(q).then(function (d) {
      clear(body);
      get('records-count').textContent = '(' + d.total + ')';
      get('page-label').textContent = 'Page ' + d.page + ' of ' + Math.max(1, Math.ceil(d.total / d.page_size));
      get('prev-btn').disabled = d.page <= 1;
      get('next-btn').disabled = d.page * d.page_size >= d.total;
      d.rows.forEach(function (r) {
        var tr = el('tr');
        var td0 = el('td');
        var btn = el('button', r.accepted_name || r.reported_name, 'link');
        btn.type = 'button';
        btn.addEventListener('click', function () { openSpecies(r.species_id); });
        td0.appendChild(btn);
        if (r.reported_name && r.accepted_name && r.reported_name !== r.accepted_name) {
          td0.appendChild(el('div', 'Reported: ' + r.reported_name, 'muted'));
        }
        tr.appendChild(td0);
        tr.appendChild(el('td', r.taxon_group));
        tr.appendChild(el('td', [r.country, r.admin1, r.admin2].filter(Boolean).join(' / ') || '(missing)'));
        var tdStatus = el('td');
        if (r.conservation_code) {
          tdStatus.appendChild(el('span', r.conservation_code, 'badge' + (r.conservation_code === 'UNPARSED' ? ' warn' : '')));
        } else { tdStatus.textContent = '—'; }
        tr.appendChild(tdStatus);
        tr.appendChild(el('td', r.year === null ? '—' : String(r.year)));
        var elev = [r.lower_elevation_m, r.upper_elevation_m].filter(function (x) { return x !== null; });
        tr.appendChild(el('td', elev.length ? elev.join('–') : (r.altitude_m === null ? '—' : String(r.altitude_m))));
        tr.appendChild(el('td', r.reference_code || '—'));
        tr.appendChild(el('td', r.source_sheet + ' #' + r.source_row));
        body.appendChild(tr);
      });
      if (!d.rows.length) {
        var tr = el('tr'); var td = el('td', 'No records match the current filters.', 'loading');
        td.colSpan = 8; tr.appendChild(td); body.appendChild(tr);
      }
      setStatus('ready', 'ready');
    }).catch(function (err) { setStatus('error', 'records error'); console.error(err); });
  }

  function loadDQ() {
    setStatus('busy', 'loading data quality');
    return Promise.all([api('/api/dq/report?' + filterQuery()), api('/api/overview')]).then(function (res) {
      var dq = res[0], o = res[1], s = o.stats || {};
      renderBars(get('dq-rules'), dq.by_rule || [], 'rule_id');
      var uv = get('dq-usability'); clear(uv);
      [['Records', s.records], ['Usability: country', s.countries ? s.with_country : '—'],
       ['Usability: coordinates', s.with_coords], ['Usability: elevation', s.with_elevation],
       ['Usability: conservation status', s.with_status], ['DQ errors', dq.counts.error],
       ['DQ warnings', dq.counts.warning], ['DQ info', dq.counts.info],
       ['Unmapped columns', (dq.unmapped_columns || []).length]
      ].forEach(function (pair) {
        uv.appendChild(el('div', pair[0], 'k'));
        uv.appendChild(el('div', String(pair[1] === undefined ? '—' : pair[1]), 'v'));
      });
      var ub = get('unmapped-body'); clear(ub);
      (dq.unmapped_columns || []).forEach(function (u) {
        var tr = el('tr');
        tr.appendChild(el('td', u.sheet)); tr.appendChild(el('td', u.column));
        tr.appendChild(el('td', u.header)); ub.appendChild(tr);
      });
      var ib = get('issues-body'); clear(ib);
      (dq.issues || []).slice(0, 120).forEach(function (i) {
        var tr = el('tr');
        tr.appendChild(el('td', i.rule_id));
        var tdSev = el('td');
        tdSev.appendChild(el('span', i.severity, 'badge' +
          (i.severity === 'error' ? ' err' : i.severity === 'warning' ? ' warn' : '')));
        tr.appendChild(tdSev);
        tr.appendChild(el('td', (i.source_sheet || '—') + (i.source_row ? ' #' + i.source_row : '')));
        tr.appendChild(el('td', i.field || '—'));
        tr.appendChild(el('td', i.message));
        tr.appendChild(el('td', i.clarification_id || '—'));
        ib.appendChild(tr);
      });
      setStatus('ready', 'ready');
    }).catch(function (err) { setStatus('error', 'dq error'); console.error(err); });
  }

  /* ---------- Interactive distribution map ---------- */

  function initMap() {
    if (state.map) return;
    var cfg = {};
    try { cfg = JSON.parse(get('map').getAttribute('data-map-config') || '{}'); } catch (e) {}
    var minZoom = cfg.min_zoom || 3;
    var maxZoom = cfg.max_zoom || 16;
    var map = L.map('map', { scrollWheelZoom: false, minZoom: minZoom, maxZoom: maxZoom })
      .setView(cfg.default_center || [28, 84], cfg.default_zoom || 5);
    L.tileLayer(cfg.tile_url, {
      attribution: cfg.tile_attribution || '&copy; NIC BharatMaps, Govt. of India',
      minZoom: minZoom,
      maxZoom: maxZoom,
      noWrap: true
    }).addTo(map);
    state.mapLayers = L.markerClusterGroup({ showCoverageOnHover: false, maxClusterRadius: 42 });
    map.addLayer(state.mapLayers);
    state.map = map;
    map.whenReady(function () { map.invalidateSize(); });
  }

  function popupFor(p) {
    var box = el('div');
    box.appendChild(el('div', p.accepted_name || p.reported_name, 'pop-title'));
    box.appendChild(el('div', p.taxon_group + (p.family ? ' · ' + p.family : '') +
      (p.conservation_code ? ' · ' + p.conservation_code : ''), 'pop-meta'));
    box.appendChild(el('div', [p.country, p.admin1, p.admin2].filter(Boolean).join(' / ') || '(missing)', 'pop-meta'));
    var bits = [];
    if (p.year !== null && p.year !== undefined) bits.push('Year: ' + p.year);
    if (p.altitude_m !== null && p.altitude_m !== undefined) bits.push('Elev: ' + p.altitude_m + ' m');
    if (p.latitude !== null && p.longitude !== null) bits.push(p.latitude + ', ' + p.longitude);
    if (bits.length) box.appendChild(el('div', bits.join(' · '), 'pop-meta'));
    box.appendChild(el('div', 'Source: ' + p.source_sheet + ' #' + p.source_row +
      (p.reference_code ? ' · ' + p.reference_code : ''), 'pop-meta'));
    var btn = el('button', 'View species information card →', 'pop-link');
    btn.type = 'button';
    btn.addEventListener('click', function () { openSpecies(p.species_id); });
    box.appendChild(btn);
    return box;
  }

  function focusPoint(p) {
    if (!state.map || !state.mapMarkers[p.occurrence_id]) return;
    var marker = state.mapMarkers[p.occurrence_id];
    state.mapLayers.zoomToShowLayer(marker, function () {
      marker.openPopup();
    });
  }

  function renderMapSide(data) {
    var side = get('map-side-list'); clear(side);
    get('map-side-note').textContent = data.returned + ' georeferenced point' +
      (data.returned === 1 ? '' : 's') + (data.truncated ? ' (first ' + data.returned + ' of ' + data.total + ')' : '') +
      ' · click to locate; open species card for details.';
    var seen = {};
    (data.points || []).forEach(function (p) {
      if (seen[p.species_id]) return;
      seen[p.species_id] = true;
      var btn = el('button', null, 'list-item'); btn.type = 'button';
      btn.appendChild(illustrationFor(p.taxon_group));
      var txt = el('div', null, 'name');
      txt.appendChild(el('div', p.accepted_name || p.reported_name));
      txt.appendChild(el('div', [p.country, p.admin1].filter(Boolean).join(' / ') || '(missing)', 'muted'));
      btn.appendChild(txt);
      btn.appendChild(el('span', colorShort(p.taxon_group), 'count'));
      btn.addEventListener('click', function () { focusPoint(p); });
      side.appendChild(btn);
    });
    if (!Object.keys(seen).length) side.appendChild(el('div', 'No georeferenced records match these filters.', 'loading'));
  }

  function colorShort(group) {
    return group ? String(group).slice(0, 14) : '';
  }

  function renderMapLegend(groups) {
    var leg = get('map-legend'); clear(leg);
    (groups || []).forEach(function (g) {
      var item = el('span', null, 'legend-item');
      var dot = el('span', null, 'legend-dot');
      dot.style.background = colorFor(g.group);
      item.appendChild(dot);
      item.appendChild(el('span', g.group + ' (' + g.count + ')'));
      leg.appendChild(item);
    });
  }

  function fitMapToData() {
    if (!state.map || !state.mapPoints || !state.mapPoints.bounds) return;
    var b = state.mapPoints.bounds;
    var pad = 0.35;
    state.map.fitBounds([
      [b.south - pad, b.west - pad],
      [b.north + pad, b.east + pad]
    ], { maxZoom: 10 });
  }

  function loadMapPoints() {
    initMap();
    setStatus('busy', 'loading map');
    return api('/api/map/points?' + filterQuery()).then(function (d) {
      state.mapPoints = d;
      state.mapLayers.clearLayers();
      state.mapMarkers = {};
      (d.points || []).forEach(function (p) {
        var marker = L.circleMarker([p.latitude, p.longitude], {
          radius: 7, color: '#ffffff', weight: 1.4, opacity: .9,
          fillColor: colorFor(p.taxon_group), fillOpacity: .88
        });
        marker.bindPopup(popupFor(p), { maxWidth: 320 });
        state.mapLayers.addLayer(marker);
        if (!state.mapMarkers[p.occurrence_id]) state.mapMarkers[p.occurrence_id] = marker;
      });
      get('map-count').textContent = '(' + d.returned + ' mapped' + (d.truncated ? ' of ' + d.total : '') + ')';
      renderMapLegend(d.by_group);
      renderMapSide(d);
      fitMapToData();
      state.map.invalidateSize();
      setStatus('ready', 'ready');
      return d;
    }).catch(function (err) { setStatus('error', 'map error'); console.error(err); });
  }

  /* ---------- eBird-style species information card ---------- */

  function detailRow(k, v) {
    var frag = document.createDocumentFragment();
    frag.appendChild(el('div', k, 'k'));
    frag.appendChild(el('div', v === null || v === undefined || v === '' ? '—' : String(v)));
    return frag;
  }

  function speciesPicture(speciesId, group) {
    var m = (window.BIODIV_MEDIA || {})[speciesId];
    var pic = el('div', null, m ? 'sp-picture web-photo' : 'sp-picture placeholder');
    if (m && m.local_file) {
      var img = document.createElement('img');
      img.src = BASE + '/static/' + m.local_file;
      img.alt = 'Illustrative photograph of ' + m.dataset_name + ' from ' + m.provider + ' (' + m.license + ')';
      img.loading = 'lazy';
      pic.appendChild(img);
      var cap = el('div', null, 'sp-picture-caption');
      cap.appendChild(el('span', 'Public web image · ' + m.provider + ' · ' + m.license + ' · ' + m.author));
      var link = el('a', 'Source & license ↗', 'sp-credit-link');
      link.href = m.file_page; link.target = '_blank'; link.rel = 'noopener noreferrer';
      cap.appendChild(link);
      pic.appendChild(cap);
    } else {
      pic.appendChild(illustrationFor(group, 'sp-illustration'));
      pic.appendChild(el('span', 'Provided dataset · taxon-group illustration placeholder (not a verified photograph)', 'sp-picture-caption'));
    }
    return pic;
  }

  function openSpecies(speciesId) {
    setStatus('busy', 'loading species');
    api('/api/species/' + encodeURIComponent(speciesId)).then(function (d) {
      state.activeSpecies = speciesId;
      var sp = d.species;
      var title = sp.accepted_name || sp.reported_name;
      get('drawer-title').textContent = title;
      var body = get('drawer-body'); clear(body);
      var media = (window.BIODIV_MEDIA || {})[speciesId];

      /* Depth 1: Story — visual identity and published narrative fields only */
      var hero = el('div', null, 'sp-hero');
      hero.appendChild(speciesPicture(speciesId, sp.taxon_group));
      var heroBody = el('div', null, 'sp-hero-body');
      heroBody.appendChild(el('div', 'SPECIES PASSPORT · PROVIDED DATASET', 'sp-eyebrow'));
      heroBody.appendChild(el('h3', title, 'sp-hero-title'));
      var names = [sp.common_name_en, sp.common_name_hi, sp.vernacular_name].filter(Boolean).join(' · ');
      heroBody.appendChild(el('div', names || 'Scientific name as published in the source workbook', 'sp-hero-sub'));
      var chips = el('div', null, 'sp-hero-chips');
      ['Taxon: ' + sp.taxon_group, sp.family, (sp.occurrence_count || 0) + ' occurrence(s)',
       'Snapshot ' + (sp.report_version || d.report_version || '—')].filter(Boolean).forEach(function (text) {
        chips.appendChild(el('span', text, 'badge'));
      });
      heroBody.appendChild(chips);
      hero.appendChild(heroBody);
      body.appendChild(hero);

      var story = el('section', null, 'detail-section');
      story.appendChild(el('h3', 'About this species (as published)'));
      var storyFields = [['Common name (EN)', sp.common_name_en], ['Hindi / vernacular',
        [sp.common_name_hi, sp.vernacular_name].filter(Boolean).join(' · ')],
        ['Taxon group', sp.taxon_group], ['Family', sp.family], ['Rank', sp.rank],
        ['Conservation status', (d.occurrences || []).map(function (o) { return o.conservation_code; })
          .filter(Boolean).filter(function (v, i, a) { return a.indexOf(v) === i; }).join(', ')],
        ['Habitat', (d.occurrences || []).map(function (o) { return o.habitat; })
          .filter(Boolean).filter(function (v, i, a) { return a.indexOf(v) === i; }).join(' · ')],
        ['Life form', (d.occurrences || []).map(function (o) { return o.life_form; })
          .filter(Boolean).filter(function (v, i, a) { return a.indexOf(v) === i; }).join(' · ')],
        ['Uses', (d.occurrences || []).map(function (o) { return o.uses; })
          .filter(Boolean).filter(function (v, i, a) { return a.indexOf(v) === i; }).join(' · ')]
      ];
      var skv = el('div', null, 'detail-kv');
      storyFields.forEach(function (p) { if (p[1]) skv.appendChild(detailRow(p[0], p[1])); });
      story.appendChild(skv);
      story.appendChild(el('p', 'Unverified source-as-published values; not a scientific identification or validation.', 'hint'));
      body.appendChild(story);

      /* Depth 2: Occurrences — compact source rows, with evidence nested in each */
      var occSec = el('section', null, 'detail-section');
      occSec.appendChild(el('h3', 'Occurrences (' + (d.occurrences || []).length + ')'));
      (d.occurrences || []).forEach(function (o, idx) {
        var card = el('details', null, 'occ-card');
        card.open = idx === 0;
        var summary = el('summary', null, 'occ-summary');
        summary.appendChild(el('span', (idx + 1) + '. ' + [o.country, o.admin1, o.admin2].filter(Boolean).join(' / ') || '(missing)', 'occ-place'));
        summary.appendChild(el('span', [o.source_sheet + ' #' + o.source_row, o.year || '',
          o.conservation_code || ''].filter(Boolean).join(' · '), 'occ-ref'));
        card.appendChild(summary);
        var okv = el('div', null, 'detail-kv');
        [['Region / site', [o.region, o.protected_area, o.location].filter(Boolean).join(' · ')],
         ['Year', o.year], ['Elevation (m)',
           [o.altitude_m, o.lower_elevation_m, o.upper_elevation_m].filter(function (x) { return x !== null; }).join(' / ')],
         ['Coordinates', o.latitude !== null && o.longitude !== null ? o.latitude + ', ' + o.longitude :
           [o.latitude_raw, o.longitude_raw].filter(Boolean).join(' / ')],
         ['Conservation', o.conservation_code ? o.conservation_code + ' — ' + (o.conservation_status_raw || '') : o.conservation_status_raw],
         ['Habitat / life form', [o.habitat, o.life_form].filter(Boolean).join(' · ')],
         ['Uses', o.uses], ['Remarks', o.remarks], ['Distribution note', o.distribution_note],
         ['Reference ID', o.reference_code], ['Provenance', o.provenance_note]
        ].forEach(function (p) { okv.appendChild(detailRow(p[0], p[1])); });
        card.appendChild(okv);
        var attrs = (d.attributes || []).filter(function (a) { return a.occurrence_id === o.occurrence_id; });
        if (attrs.length) {
          var attrBox = el('details', null, 'occ-extra');
          attrBox.appendChild(el('summary', 'Unmapped source attributes (' + attrs.length + ')'));
          var akv = el('div', null, 'detail-kv');
          attrs.slice(0, 30).forEach(function (a) { akv.appendChild(detailRow(a.attribute_key, a.attribute_value)); });
          attrBox.appendChild(akv); card.appendChild(attrBox);
        }
        var flags = (d.dq_issues || []).filter(function (i) { return i.occurrence_id === o.occurrence_id; });
        if (flags.length) {
          var flagBox = el('details', null, 'occ-extra');
          flagBox.appendChild(el('summary', 'DQ flags (' + flags.length + ')'));
          flags.slice(0, 12).forEach(function (f) {
            flagBox.appendChild(el('div', f.rule_id + ' [' + f.severity + '] ' + f.message +
              (f.clarification_id ? ' (' + f.clarification_id + ')' : ''), 'hint'));
          });
          card.appendChild(flagBox);
        }
        occSec.appendChild(card);
      });
      body.appendChild(occSec);

      /* Depth 3: Evidence & provenance — raw taxonomy, citation, separated web image credit */
      var ev = el('details', null, 'detail-section evidence-box');
      ev.appendChild(el('summary', 'Evidence, taxonomy & provenance'));
      var kv = el('div', null, 'detail-kv');
      [['Reported name', sp.reported_name], ['Accepted name', sp.accepted_name],
       ['Author', sp.author], ['Synonyms', sp.synonyms], ['Genus', sp.genus],
       ['Report version', sp.report_version || d.report_version],
       ['Scientific provenance', 'Provided GBPIHED source workbook · source_as_published_unverified']
      ].forEach(function (p) { kv.appendChild(detailRow(p[0], p[1])); });
      ev.appendChild(kv);
      var cite = el('p', 'Cite the source publication/reference code and report version from each occurrence; do not cite this prototype as validated.', 'hint');
      ev.appendChild(cite);
      if (media) {
        var imgBox = el('div', null, 'media-credit-box');
        imgBox.appendChild(el('h4', 'Separate public-web image credit (not scientific evidence)'));
        var mk = el('div', null, 'detail-kv');
        [['Provider', media.provider], ['Author', media.author], ['License', media.license],
         ['Retrieved', media.retrieved_at], ['Purpose', 'Illustration only — not occurrence or identification evidence']
        ].forEach(function (p) { mk.appendChild(detailRow(p[0], p[1])); });
        imgBox.appendChild(mk);
        var ilink = el('a', 'Open Wikimedia Commons file page ↗', 'sp-credit-link');
        ilink.href = media.file_page; ilink.target = '_blank'; ilink.rel = 'noopener noreferrer';
        imgBox.appendChild(ilink);
        ev.appendChild(imgBox);
      }
      body.appendChild(ev);

      state.lastFocus = document.activeElement;
      state.prevOverflow = document.body.style.overflow;
      document.body.style.overflow = 'hidden';
      get('drawer').classList.remove('hidden');
      get('overlay').classList.remove('hidden');
      get('drawer-close').focus();
      setStatus('ready', 'ready');
      syncUrl();
    }).catch(function (err) { setStatus('error', 'species error'); console.error(err); });
  }

  function closeDrawer() {
    if (get('drawer').classList.contains('hidden')) return;
    get('drawer').classList.add('hidden');
    get('overlay').classList.add('hidden');
    document.body.style.overflow = state.prevOverflow || '';
    if (state.lastFocus && typeof state.lastFocus.focus === 'function') state.lastFocus.focus();
    state.lastFocus = null;
    state.activeSpecies = null;
    syncUrl();
  }

  function syncForm() {
    var map = {
      'f-q': 'q', 'f-country': 'country', 'f-admin1': 'admin1', 'f-admin2': 'admin2',
      'f-group': 'group', 'f-family': 'family', 'f-status': 'status', 'f-year': 'year',
      'f-min-elev': 'min_elev', 'f-max-elev': 'max_elev', 'f-reference': 'reference'
    };
    Object.keys(map).forEach(function (id) { get(id).value = state.filters[map[id]] || ''; });
    get('f-in-scope').checked = state.filters.in_scope === 'true';
  }

  function loadActiveTab() {
    var active = state.tab;
    if (active === 'map') {
      loadMapPoints();
      if (hooks.discovery) hooks.discovery.loadFeatured();
    } else if (active === 'gallery') {
      if (hooks.discovery) hooks.discovery.loadGallery();
    } else if (active === 'geography') loadGeography();
    else if (active === 'taxa') loadTaxa();
    else if (active === 'evidence') {
      loadRecords(); loadOverview(); loadDQ();
    }
  }

  function syncUrl() {
    if (!window.history || !window.history.replaceState) return;
    var params = new URLSearchParams(window.location.search);
    params.delete('species');
    if (state.tab !== 'map') params.set('tab', state.tab);
    else params.delete('tab');
    Object.keys(state.filters).forEach(function (k) { params.set(k, state.filters[k]); });
    Object.keys(state.filters).forEach(function (k) { if (!state.filters[k]) params.delete(k); });
    if (!get('drawer').classList.contains('hidden') && state.activeSpecies) {
      params.set('species', state.activeSpecies);
    }
    var qs = params.toString();
    window.history.replaceState(null, '', window.location.pathname + (qs ? '?' + qs : ''));
  }

  function applyFilters() {
    state.page = 1;
    state.filters = filtersFromForm();
    var qs = filterQuery();
    get('export-csv').href = BASE + '/api/export?format=csv' + (qs ? '&' + qs : '');
    get('export-json').href = BASE + '/api/export?format=json' + (qs ? '&' + qs : '');
    get('export-slice-csv').href = BASE + '/api/export?format=csv' + (qs ? '&' + qs : '');
    var n = Object.keys(state.filters).length;
    get('filter-active').textContent = n ? '(' + n + ' active)' : '';
    var ribbon = get('context-ribbon');
    ribbon.classList.toggle('hidden', n === 0);
    if (hooks.discovery) hooks.discovery.renderRibbon();
    syncUrl();
    loadActiveTab();
  }

  function switchTab(tab, focusTab) {
    state.tab = tab;
    document.querySelectorAll('.tab').forEach(function (b) {
      var on = b.getAttribute('data-tab') === tab;
      b.classList.toggle('active', on);
      b.setAttribute('aria-selected', on ? 'true' : 'false');
      b.setAttribute('tabindex', on ? '0' : '-1');
      if (on && focusTab) b.focus();
    });
    document.querySelectorAll('.panel').forEach(function (p) {
      p.classList.toggle('hidden', p.id !== 'panel-' + tab);
    });
    if (tab === 'map' && state.map) state.map.invalidateSize();
    syncUrl();
    loadActiveTab();
  }

  function restoreUrlState() {
    var params = new URLSearchParams(window.location.search);
    var tab = params.get('tab');
    if (tab && document.getElementById('panel-' + tab)) state.tab = tab;
    var keys = ['q', 'country', 'admin1', 'admin2', 'group', 'family', 'status',
                'year', 'min_elev', 'max_elev', 'reference'];
    keys.forEach(function (k) { if (params.get(k)) state.filters[k] = params.get(k); });
    if (params.get('in_scope') === 'true') state.filters.in_scope = 'true';
  }

  function init() {
    state.pageSize = autoPageSize();
    restoreUrlState();
    syncForm();
    var qs = filterQuery();
    get('export-csv').href = BASE + '/api/export?format=csv' + (qs ? '&' + qs : '');
    get('export-json').href = BASE + '/api/export?format=json' + (qs ? '&' + qs : '');
    get('export-slice-csv').href = BASE + '/api/export?format=csv' + (qs ? '&' + qs : '');
    var ribbon = get('context-ribbon');
    ribbon.classList.toggle('hidden', Object.keys(state.filters).length === 0);
    if (hooks.discovery) hooks.discovery.renderRibbon();
    var theme = window.BIODIV_THEME;
    if (theme) {
      theme.apply(theme.current());
      var mq = window.matchMedia && window.matchMedia('(prefers-color-scheme: dark)');
      if (mq && mq.addEventListener) {
        mq.addEventListener('change', function () {
          if (!theme.stored()) theme.apply(theme.systemPref());
        });
      }
    }
    get('theme-btn').addEventListener('click', function () {
      if (theme) theme.toggle();
      else {
        var next = document.documentElement.getAttribute('data-theme') === 'dark' ? 'light' : 'dark';
        document.documentElement.setAttribute('data-theme', next);
      }
    });
    var tabs = Array.prototype.slice.call(document.querySelectorAll('.tab'));
    tabs.forEach(function (b) {
      b.addEventListener('click', function () { switchTab(b.getAttribute('data-tab'), false); });
      b.addEventListener('keydown', function (e) {
        var i = tabs.indexOf(b), target = null;
        if (e.key === 'ArrowRight') target = tabs[(i + 1) % tabs.length];
        else if (e.key === 'ArrowLeft') target = tabs[(i - 1 + tabs.length) % tabs.length];
        else if (e.key === 'Home') target = tabs[0];
        else if (e.key === 'End') target = tabs[tabs.length - 1];
        if (target) { e.preventDefault(); switchTab(target.getAttribute('data-tab'), true); }
      });
    });
    get('hero-search-form').addEventListener('submit', function (ev) {
      ev.preventDefault();
      state.filters.q = get('hero-q').value.trim();
      if (!state.filters.q) delete state.filters.q;
      syncForm(); applyFilters();
      switchTab('gallery', false);
    });
    get('caveat-toggle').addEventListener('click', function () {
      get('howto').open = true;
      get('howto').scrollIntoView({ behavior: 'smooth', block: 'start' });
    });
    get('feature-more').addEventListener('click', function () { switchTab('gallery', false); });
    get('ribbon-clear').addEventListener('click', function () {
      state.filters = {}; syncForm(); applyFilters();
    });
    get('apply-btn').addEventListener('click', applyFilters);
    get('reset-btn').addEventListener('click', function () {
      state.filters = {}; syncForm(); applyFilters();
    });
    ['f-q', 'f-year', 'f-min-elev', 'f-max-elev', 'f-reference'].forEach(function (id) {
      get(id).addEventListener('keydown', function (e) { if (e.key === 'Enter') applyFilters(); });
    });
    ['f-country', 'f-admin1', 'f-admin2', 'f-group', 'f-status', 'f-in-scope', 'f-page-size'].forEach(function (id) {
      get(id).addEventListener('change', applyFilters);
    });
    get('prev-btn').addEventListener('click', function () {
      state.page = Math.max(1, state.page - 1); loadRecords();
    });
    get('next-btn').addEventListener('click', function () {
      state.page += 1; loadRecords();
    });
    get('map-fit').addEventListener('click', fitMapToData);
    get('drawer-close').addEventListener('click', closeDrawer);
    get('overlay').addEventListener('click', closeDrawer);
    document.addEventListener('keydown', function (e) {
      if (e.key === 'Escape') closeDrawer();
      if (e.key === 'Tab' && !get('drawer').classList.contains('hidden')) {
        var items = get('drawer').querySelectorAll('button, [href], input, select, [tabindex]:not([tabindex="-1"])');
        if (!items.length) return;
        var first = items[0], last = items[items.length - 1];
        if (e.shiftKey && document.activeElement === first) { e.preventDefault(); last.focus(); }
        else if (!e.shiftKey && document.activeElement === last) { e.preventDefault(); first.focus(); }
      }
    });
    var resizeTimer = null;
    window.addEventListener('resize', function () {
      if (state.map) state.map.invalidateSize();
      clearTimeout(resizeTimer);
      resizeTimer = setTimeout(function () {
        if (get('f-page-size').value === 'auto') {
          var next = autoPageSize();
          if (next !== state.pageSize) { state.pageSize = next; if (state.tab === 'records') loadRecords(); }
        }
      }, 250);
    });

    setStatus('busy', 'loading');
    api('/api/health').then(function (h) {
      if (h.status !== 'ok') throw new Error(h.error || 'unhealthy');
      return loadOverview();
    }).then(function () {
      switchTab(state.tab, false);
      var sp = new URLSearchParams(window.location.search).get('species');
      if (sp) openSpecies(sp);
    }).catch(function (err) { setStatus('error', 'backend unavailable'); console.error(err); });
  }

  window.BIODIV_APP = {
    BASE: BASE, api: api, state: state, el: el, clear: clear, get: get,
    syncForm: syncForm, applyFilters: applyFilters, switchTab: switchTab,
    openSpecies: openSpecies, illustrationFor: illustrationFor,
    registerDiscovery: function (d) {
      hooks.discovery = d;
      if (document.readyState !== 'loading' && state.tab === 'gallery') d.loadGallery();
    }
  };

  document.addEventListener('DOMContentLoaded', init);
})();
