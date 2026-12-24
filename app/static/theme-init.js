/* Apply saved or system colour theme before first paint (CSP-safe external script). */
(function () {
  'use strict';
  var saved = null;
  try { saved = localStorage.getItem('biodiv-theme'); } catch (e) {}
  var pref = saved || (window.matchMedia && window.matchMedia('(prefers-color-scheme: dark)').matches ? 'dark' : 'light');
  document.documentElement.setAttribute('data-theme', pref);
})();
