/* Progressive-disclosure discovery layer: featured species, gallery, context ribbon,
   glossary and explicit provenance segregation (provided vs public web vs AI-generated).
   CSP-safe: textContent-only DOM rendering, no inline scripts or styles. */
(function () {
  'use strict';

  var app = window.BIODIV_APP;
  if (!app) return;
  var el = app.el, clear = app.clear, get = app.get, BASE = app.BASE;
  window.BIODIV_MEDIA = {};
  var gallery = { limit: 24, offset: 0, total: 0 };
  var featured = null;

  function mediaFor(speciesId) { return window.BIODIV_MEDIA[speciesId] || null; }

  function speciesCard(s, compact) {
    var m = mediaFor(s.species_id);
    var card = el('article', null, compact ? 'species-card compact' : 'species-card');
    var btn = el('button', null, 'species-card-btn');
    btn.type = 'button';
    btn.setAttribute('aria-label', 'Open species passport for ' + s.display_name);
    var media = el('div', null, m ? 'species-media web-photo' : 'species-media placeholder');
    if (m && m.local_file) {
      var img = document.createElement('img');
      img.src = BASE + '/static/' + m.local_file;
      img.alt = 'Illustrative photograph of ' + m.dataset_name + ' (' + m.license + ')';
      img.loading = 'lazy';
      media.appendChild(img);
      media.appendChild(el('span', 'Public web · ' + m.license, 'media-tag web'));
    } else {
      media.appendChild(app.illustrationFor(s.taxon_group, 'sp-illustration'));
      media.appendChild(el('span', 'Provided dataset · group illustration', 'media-tag provided'));
    }
    btn.appendChild(media);
    var info = el('div', null, 'species-info');
    var head = el('div', null, 'species-card-head');
    head.appendChild(el('span', s.taxon_group, 'badge group-badge'));
    if (s.conservation_code) head.appendChild(el('span', s.conservation_code, 'badge status-badge'));
    info.appendChild(head);
    info.appendChild(el('h3', s.display_name, 'species-name'));
    if (s.common_name_en) info.appendChild(el('div', s.common_name_en, 'species-common'));
    var meta = [s.family, s.countries && s.countries.join(', '),
      s.occurrence_count + ' record' + (s.occurrence_count === 1 ? '' : 's')].filter(Boolean).join(' · ');
    info.appendChild(el('div', meta, 'species-meta'));
    btn.appendChild(info);
    btn.addEventListener('click', function () { app.openSpecies(s.species_id); });
    card.appendChild(btn);
    return card;
  }

  function loadFeatured() {
    if (featured) { renderFeatured(featured); return Promise.resolve(featured); }
    return app.api('/api/species/gallery?limit=100&sort=records').then(function (d) {
      featured = d.items || [];
      renderFeatured(featured);
      return featured;
    }).catch(function (err) { console.error('featured species error', err); });
  }

  function renderFeatured(items) {
    var grid = get('feature-grid');
    clear(grid);
    var withPhotos = items.filter(function (s) { return mediaFor(s.species_id); });
    var pool = withPhotos.length >= 4 ? withPhotos : items;
    pool.slice(0, 4).forEach(function (s) { grid.appendChild(speciesCard(s, true)); });
    get('feature-footnote').textContent =
      withPhotos.length + ' of ' + items.length + ' species carry attributed public-web photographs; ' +
      'all names, geography and status come only from the provided source dataset.';
  }

  function loadGallery() {
    var qs = '?limit=' + gallery.limit + '&offset=' + gallery.offset +
      '&sort=' + encodeURIComponent(get('gallery-sort').value);
    var q = get('gallery-q').value.trim();
    if (q) qs += '&q=' + encodeURIComponent(q);
    var f = app.state.filters;
    ['q', 'group', 'country', 'status'].forEach(function (k) {
      if (f[k]) qs += '&' + k + '=' + encodeURIComponent(f[k]);
    });
    return app.api('/api/species/gallery' + qs).then(function (d) {
      var grid = get('species-grid'); clear(grid);
      get('gallery-count').textContent = '(' + d.total + ' species)';
      (d.items || []).forEach(function (s) { grid.appendChild(speciesCard(s, false)); });
      if (!d.items || !d.items.length) grid.appendChild(el('p', 'No species match the current filters.', 'hint'));
      gallery.total = d.total;
      get('gallery-page-label').textContent =
        'Page ' + Math.floor(d.offset / d.limit + 1) + ' of ' + Math.max(1, Math.ceil(d.total / d.limit));
      get('gallery-prev').disabled = d.offset <= 0;
      get('gallery-next').disabled = d.offset + d.limit >= d.total;
    }).catch(function (err) { console.error('gallery error', err); });
  }

  var LABELS = {
    q: 'Search', country: 'Country', admin1: 'State', admin2: 'District',
    group: 'Group', family: 'Family', status: 'Status', year: 'Year',
    min_elev: 'Min elev', max_elev: 'Max elev', reference: 'Reference',
    in_scope: 'In scope only'
  };

  function renderRibbon() {
    var box = get('ribbon-chips'); clear(box);
    var f = app.state.filters;
    Object.keys(f).forEach(function (k) {
      var chip = el('span', null, 'ribbon-chip');
      chip.appendChild(el('span', (LABELS[k] || k) + ': ' + f[k]));
      var x = el('button', '×', 'chip-remove');
      x.type = 'button';
      x.setAttribute('aria-label', 'Remove ' + (LABELS[k] || k) + ' filter');
      x.addEventListener('click', function () {
        delete app.state.filters[k];
        app.syncForm();
        app.applyFilters();
      });
      chip.appendChild(x);
      box.appendChild(chip);
    });
  }

  function loadMediaProvenance() {
    return app.api('/api/media/sources').then(function (m) {
      window.BIODIV_MEDIA = {};
      (m.entries || []).forEach(function (e) {
        if (e.provenance === 'public_web') window.BIODIV_MEDIA[e.species_id] = e;
      });
      var list = get('prov-web-list'); clear(list);
      (m.entries || []).forEach(function (e) {
        var row = el('div', null, 'prov-source-row');
        row.appendChild(el('span', e.dataset_name + ' — ' + e.author + ' (' + e.license + ')'));
        var link = el('a', 'Commons ↗', 'sp-credit-link');
        link.href = e.file_page; link.target = '_blank'; link.rel = 'noopener noreferrer';
        row.appendChild(link);
        list.appendChild(row);
      });
      get('prov-web-count').textContent =
        (m.entries || []).length + ' attributed public-web photographs, self-hosted from Wikimedia Commons. ' +
        'Used only as visual context — never as occurrence, identification or validation evidence.';
    }).catch(function (err) { console.error('media sources error', err); });
  }

  function loadGlossary() {
    return app.api('/api/glossary').then(function (g) {
      get('glossary-version').textContent = g.definitions_version || '—';
      var box = get('glossary-status'); clear(box);
      (g.conservation_status || []).forEach(function (c) {
        var row = el('div', null, 'glossary-row');
        row.appendChild(el('span', c.code, 'badge'));
        row.appendChild(el('span', c.label));
        box.appendChild(row);
      });
    }).catch(function (err) { console.error('glossary error', err); });
  }

  function init() {
    get('gallery-apply').addEventListener('click', function () {
      gallery.offset = 0; loadGallery();
    });
    get('gallery-q').addEventListener('keydown', function (e) {
      if (e.key === 'Enter') { gallery.offset = 0; loadGallery(); }
    });
    get('gallery-sort').addEventListener('change', function () {
      gallery.offset = 0; loadGallery();
    });
    get('gallery-prev').addEventListener('click', function () {
      gallery.offset = Math.max(0, gallery.offset - gallery.limit); loadGallery();
    });
    get('gallery-next').addEventListener('click', function () {
      gallery.offset += gallery.limit; loadGallery();
    });
    Promise.all([loadMediaProvenance(), loadGlossary()]).then(function () {
      if (app.state.tab === 'map') loadFeatured();
      if (app.state.tab === 'gallery') loadGallery();
    });
  }

  app.registerDiscovery({
    loadFeatured: loadFeatured,
    loadGallery: loadGallery,
    renderRibbon: renderRibbon
  });
  document.addEventListener('DOMContentLoaded', init);
})();
