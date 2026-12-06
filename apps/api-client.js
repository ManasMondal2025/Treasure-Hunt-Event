/* P27 shared API client (Team App + Mission Control).
 * Same-origin by default: served from /team and /organizer by the backend,
 * so no hardcoded URLs. Override ONLY for dev via
 *   <meta name="p27-api-base" content="http://127.0.0.1:8127">
 * Auth: Bearer token in memory (+ httpOnly cookie set by server for reload
 * recovery). Mutations always carry X-CSRF-Token and an Idempotency-Key so
 * safe retry never double-applies. Network failures surface as honest
 * {code:'network'} errors — callers must NOT treat them as success.
 * Tested in node: pure helpers (base resolution, key gen, error normalize).
 */
(function (global) {
  'use strict';

  function apiBase() {
    try {
      var m = document.querySelector('meta[name="p27-api-base"]');
      if (m && m.content) return m.content.replace(/\/$/, '');
    } catch (e) { /* non-DOM (node tests) falls through */ }
    return '';
  }

  function newKey() {
    if (global.crypto && crypto.getRandomValues) {
      var b = new Uint8Array(16);
      crypto.getRandomValues(b);
      return Array.prototype.map.call(b, function (x) {
        return ('0' + x.toString(16)).slice(-2);
      }).join('');
    }
    return 'k-' + Date.now() + '-' + Math.floor(Math.random() * 1e9);
  }

  function normError(status, body) {
    if (body && body.detail && body.detail.code) {
      return { code: body.detail.code, message: body.detail.message || 'request failed', status: status };
    }
    if (body && body.code) return { code: body.code, message: body.message || 'request failed', status: status };
    if (status === 0) return { code: 'network', message: 'no response from server', status: 0 };
    return { code: 'server', message: 'request failed (' + status + ')', status: status };
  }

  function Client(opts) {
    this.base = (opts && opts.base) || apiBase();
    this.token = null;
    this.csrf = null;
    this.online = true;
    this.sessionPrefix = 'p27_' + ((opts && opts.sessionNamespace) ? opts.sessionNamespace + '_' : '');
    try {
      if (typeof window !== 'undefined' && window.sessionStorage) {
        this.token = window.sessionStorage.getItem(this.sessionPrefix + 'token') || null;
        this.csrf = window.sessionStorage.getItem(this.sessionPrefix + 'csrf') || null;
      }
    } catch (e) {}
  }
  Client.prototype.setSession = function (token, csrf) {
    this.token = token || null;
    this.csrf = csrf || null;
    try {
      if (typeof window !== 'undefined' && window.sessionStorage) {
        if (token) window.sessionStorage.setItem(this.sessionPrefix + 'token', token);
        else window.sessionStorage.removeItem(this.sessionPrefix + 'token');
        if (csrf) window.sessionStorage.setItem(this.sessionPrefix + 'csrf', csrf);
        else window.sessionStorage.removeItem(this.sessionPrefix + 'csrf');
      }
    } catch (e) {}
  };
  Client.prototype.clearSession = function () {
    this.setSession(null, null);
    try {
      if (typeof window !== 'undefined' && window.sessionStorage) {
        window.sessionStorage.removeItem(this.sessionPrefix + 'token');
        window.sessionStorage.removeItem(this.sessionPrefix + 'csrf');
      }
    } catch (e) {}
  };

  Client.prototype.req = function (method, path, opts) {
    var self = this;
    opts = opts || {};
    // A restored login may have only its httpOnly cookie: sessionStorage and
    // its CSRF token disappear when the browser tab is closed. Recover the
    // token through an authenticated, same-origin GET before a cookie write.
    var cookieWrite = !self.token && method !== 'GET' && method !== 'HEAD' &&
      method !== 'OPTIONS' && !/\/auth\/(team|organizer)\/login$/.test(path);
    var role = self.sessionPrefix === 'p27_team_' ? 'team' :
      self.sessionPrefix === 'p27_organizer_' ? 'organizer' : null;
    if (cookieWrite && role && !opts._csrfReady) {
      return self.req('GET', '/api/v1/auth/' + role + '/csrf').then(function (res) {
        self.csrf = res.csrf_token;
        var next = Object.assign({}, opts, { _csrfReady: true });
        return self.req(method, path, next);
      });
    }
    var headers = { 'Content-Type': 'application/json' };
    if (self.token) headers['Authorization'] = 'Bearer ' + self.token;
    if (self.csrf && method !== 'GET' && method !== 'HEAD') headers['X-CSRF-Token'] = self.csrf;
    if (opts.idemKey) headers['Idempotency-Key'] = opts.idemKey;
    else if ((method === 'POST' || method === 'PUT') && opts.idem !== false) {
      headers['Idempotency-Key'] = newKey(); // safe retry by default
    }
    var timeoutMs = opts.timeoutMs || 15000;
    var ctrl = null, timer = null;
    try {
      if (global.AbortController) {
        ctrl = new AbortController();
        timer = setTimeout(function () { ctrl.abort(); }, timeoutMs);
      }
    } catch (e) { ctrl = null; }
    var p = fetch(self.base + path, {
      method: method,
      headers: headers,
      credentials: 'same-origin',
      body: opts.body !== undefined ? JSON.stringify(opts.body) : undefined,
      signal: ctrl ? ctrl.signal : undefined
    }).then(function (res) {
      return res.text().then(function (txt) {
        var body = null;
        try { body = txt ? JSON.parse(txt) : null; } catch (e) { body = { raw: txt }; }
        if (!res.ok) throw normError(res.status, body);
        return body;
      });
    }).catch(function (err) {
      if (err && err.code) throw err;
      throw normError(0, null);
    });
    return p.then(function (v) { self.online = true; return v; },
      function (e) {
        if (e && e.code === 'network') self.online = false;
        throw e;
      }).finally(function () { if (timer) clearTimeout(timer); });
  };

  // Authenticated WS with snapshot-first + since_id replay + backoff.
  Client.prototype.wsDashboard = function (handlers) {
    handlers = handlers || {};
    var ws, backoff = 1000, closed = false;
    function connect() {
      if (closed) return;
      var url = (location.protocol === 'https:' ? 'wss://' : 'ws://') + location.host +
        '/api/v1/ws/dashboard';
      if (handlers.sinceId != null) url += '?since_id=' + encodeURIComponent(handlers.sinceId);
      try { ws = new WebSocket(url); } catch (e) { schedule(); return; }
      ws.onopen = function () { if (handlers.onOpen) handlers.onOpen(); };
      ws.onmessage = function (ev) {
        var msg = null;
        try { msg = JSON.parse(ev.data); } catch (e) { return; }
        if ((msg.type === 'snapshot' || msg.type === 'refresh') && handlers.onSnapshot) handlers.onSnapshot(msg);
        if (msg.type === 'event' || msg.type === 'ping') backoff = 1000;
        if (msg.type === 'event') {
          handlers.sinceId = msg.id;
          if (handlers.onEvent) handlers.onEvent(msg);
        }
      };
      ws.onclose = function () {
        if (closed) return;
        if (handlers.onClose) handlers.onClose();
        schedule();
      };
      ws.onerror = function () { try { ws.close(); } catch (e) {} };
    }
    function schedule() {
      if (closed) return;
      setTimeout(connect, Math.min(backoff, 15000));
      backoff *= 2;
    }
    connect();
    return { close: function () { closed = true; try { ws.close(); } catch (e) {} } };
  };

  var api = { Client: Client, newKey: newKey, normError: normError, apiBase: apiBase };
  if (typeof module !== 'undefined' && module.exports) module.exports = api;
  else global.P27 = api;
})(typeof globalThis !== 'undefined' ? globalThis : this);
