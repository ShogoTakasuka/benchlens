// Shows a readable message when the app's JavaScript fails to start.
//
// Kept outside index.html so the page's Content-Security-Policy can forbid
// inline scripts, and written with textContent rather than innerHTML so an
// error message can never be rendered as markup.
(function () {
  function show(title, lines) {
    var fallback = document.getElementById('loading-fallback');
    var details = document.getElementById('error-details');
    if (fallback) fallback.className = 'error';
    if (!details) return;
    details.textContent = '';
    var strong = document.createElement('strong');
    strong.textContent = title;
    details.appendChild(strong);
    for (var i = 0; i < lines.length; i++) {
      details.appendChild(document.createElement('br'));
      details.appendChild(document.createTextNode(lines[i]));
    }
  }

  // Global error handler to catch any JS errors
  window.onerror = function (msg, url, line, col) {
    show('Error: ' + msg, ['File: ' + url, 'Line: ' + line + ':' + col]);
    return false;
  };

  // Catch unhandled promise rejections
  window.onunhandledrejection = function (event) {
    var reason = event && event.reason;
    var text = reason && reason.message ? reason.message : (reason || 'Unknown');
    show('Promise Error: ' + text, []);
  };
})();
