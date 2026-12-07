(function () {
  try {
    var stored = localStorage.getItem('nx:theme');
    var theme =
      stored === 'light' || stored === 'dark'
        ? stored
        : window.matchMedia && window.matchMedia('(prefers-color-scheme: light)').matches
          ? 'light'
          : 'dark';
    document.documentElement.dataset.theme = theme;
  } catch (_err) {
    document.documentElement.dataset.theme = 'dark';
  }
})();
