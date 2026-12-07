// Prefixes the upstream UI's absolute same-origin URLs with the Home Assistant ingress path.
(function () {
  'use strict';
  var me = document.currentScript;
  var base = ((me && me.getAttribute('data-base')) || '').replace(/\/+$/, '');
  if (!base) return;
  function fixPath(p) {
    return (p.charAt(0) === '/' && p.charAt(1) !== '/' && p.indexOf(base + '/') !== 0 && p !== base) ? base + p : p;
  }
  function fixUrl(u) {
    if (typeof u !== 'string') return u;
    if (u.charAt(0) === '/') return fixPath(u);
    try {
      var x = new URL(u, location.href);
      if (x.host === location.host && x.pathname.indexOf(base + '/') !== 0) {
        x.pathname = fixPath(x.pathname);
        return x.toString();
      }
    } catch (e) { /* not a URL: leave it */ }
    return u;
  }
  var origFetch = window.fetch;
  window.fetch = function (input, init) {
    if (typeof input === 'string') input = fixUrl(input);
    else if (input && input.url && typeof Request !== 'undefined' && input instanceof Request) {
      var fixed = fixUrl(input.url);
      if (fixed !== input.url) input = new Request(fixed, input);
    }
    return origFetch.call(this, input, init);
  };
  var origOpen = XMLHttpRequest.prototype.open;
  XMLHttpRequest.prototype.open = function (method, url) {
    var args = Array.prototype.slice.call(arguments);
    args[1] = fixUrl(url);
    return origOpen.apply(this, args);
  };
  var OrigWS = window.WebSocket;
  function KeepWS(url, protocols) {
    var u = url;
    try {
      var x = new URL(url, location.href);
      if (x.host === location.host) {
        x.protocol = location.protocol === 'https:' ? 'wss:' : 'ws:';
        x.pathname = fixPath(x.pathname);
        u = x.toString();
      }
    } catch (e) { /* leave it */ }
    return protocols === undefined ? new OrigWS(u) : new OrigWS(u, protocols);
  }
  KeepWS.prototype = OrigWS.prototype;
  ['CONNECTING', 'OPEN', 'CLOSING', 'CLOSED'].forEach(function (k) { KeepWS[k] = OrigWS[k]; });
  window.WebSocket = KeepWS;
  if (window.EventSource) {
    var OrigES = window.EventSource;
    var KeepES = function (url, conf) { return new OrigES(fixUrl(url), conf); };
    KeepES.prototype = OrigES.prototype;
    window.EventSource = KeepES;
  }
  // A service worker can't live under a rotating ingress path; the panel works without it.
  if (navigator.serviceWorker && navigator.serviceWorker.register) {
    navigator.serviceWorker.register = function () { return Promise.reject(new Error('service worker disabled under ingress')); };
  }
})();
