(function () {
  var KEY = 'tracker-theme';
  function get() { try { return localStorage.getItem(KEY) || 'dark'; } catch (_) { return 'dark'; } }
  function apply(t) { document.documentElement.setAttribute('data-theme', t); }
  apply(get());
  window.toggleTheme = function () {
    var next = get() === 'dark' ? 'light' : 'dark';
    try { localStorage.setItem(KEY, next); } catch (_) {}
    apply(next);
  };
})();
