/* Apply and synchronise colour theme before first paint (CSP-safe external script). */
(function () {
  'use strict';

  var KEY = 'biodiv-theme';

  function stored() {
    try { return localStorage.getItem(KEY); } catch (e) { return null; }
  }

  function save(theme) {
    try { localStorage.setItem(KEY, theme); } catch (e) {}
  }

  function systemPref() {
    return window.matchMedia && window.matchMedia('(prefers-color-scheme: dark)').matches ? 'dark' : 'light';
  }

  function current() {
    var attr = document.documentElement.getAttribute('data-theme');
    return attr === 'dark' || attr === 'light' ? attr : systemPref();
  }

  function apply(theme) {
    document.documentElement.setAttribute('data-theme', theme);
    var btn = document.getElementById('theme-btn');
    if (!btn) return;
    var icon = document.getElementById('theme-icon');
    var dark = theme === 'dark';
    if (icon) icon.setAttribute('href', dark ? '#i-sun' : '#i-moon');
    var label = dark ? 'Switch to light theme' : 'Switch to dark theme';
    btn.setAttribute('aria-label', label);
    btn.setAttribute('title', label);
    btn.setAttribute('aria-pressed', dark ? 'true' : 'false');
  }

  function toggle() {
    var next = current() === 'dark' ? 'light' : 'dark';
    apply(next);
    save(next);
    return next;
  }

  apply(stored() || systemPref());
  window.BIODIV_THEME = {
    apply: apply, toggle: toggle, current: current, save: save,
    stored: stored, systemPref: systemPref
  };
})();
