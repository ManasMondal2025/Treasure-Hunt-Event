/* P27 Mission Control integration: server-authoritative operations.
 * View-model sync ONLY (screens, IDs, styling, renderers unchanged).
 * Secrets: custom/shared QR placeholders stand in for server tokens; raw
 * tokens are never stored client-side (rotate response is shown once, then
 * discarded). localStorage remains an OFFLINE CACHE, bannered as such.
 */
(function () {
  'use strict';
  if (!window.P27) { console.error('P27 client missing'); return; }

  var api = new P27.Client({ sessionNamespace: 'organizer' });
  var CUSTOM_PH = function (t, s) { return 'CUSTOM:' + t + '-R' + s; };
  var SRV_PH = function (c) { return 'SRV:' + c; };
  var O = {
    role: null, online: true, lastSyncMs: 0, syncTimer: null,
    pendingToken: null, wsCtl: null, wsSince: null, booted: false
  };

  function toast(msg, color) {
    try { showToast(msg, color || 'cyan'); } catch (e) { console.log(msg); }
  }
  function esc(s) {
    return String(s == null ? '' : s).replace(/&/g, '&amp;').replace(/</g, '&lt;')
      .replace(/>/g, '&gt;').replace(/"/g, '&quot;');
  }

  function accessVisibility() {
    var allowed = O.role === 'commander';
    var button = document.getElementById('team-access-button');
    if (button) button.classList.toggle('hidden', !allowed);
    document.querySelectorAll('.mc-team-access-row').forEach(function (b) {
      b.classList.toggle('hidden', !allowed);
    });
  }

  window.MC_closeTeamAccess = function () {
    document.getElementById('team-access-modal').classList.add('hidden');
    var pin = document.getElementById('team-access-new-pin');
    pin.textContent = '';
    pin.classList.add('hidden');
    document.getElementById('team-access-reason').value = '';
  };
  window.MC_openTeamAccess = function (teamId) {
    if (O.role !== 'commander') { toast('Commander access required.', 'rose'); return; }
    var sel = document.getElementById('team-access-select');
    sel.innerHTML = MC.TEAM_IDS.map(function (id) {
      return '<option value="' + esc(id) + '">' + esc(id + ' — ' + MC.state.teams[id].name) + '</option>';
    }).join('');
    sel.value = teamId || MC.selectedTeam;
    document.getElementById('team-access-modal').classList.remove('hidden');
    MC_refreshTeamAccess();
  };
  window.MC_refreshTeamAccess = function () {
    var id = document.getElementById('team-access-select').value;
    var status = document.getElementById('team-access-status');
    var list = document.getElementById('team-access-sessions');
    var pin = document.getElementById('team-access-new-pin');
    pin.textContent = '';
    pin.classList.add('hidden');
    status.textContent = 'Loading active devices…';
    list.innerHTML = '';
    return api.req('GET', '/api/v1/organizer/teams/' + encodeURIComponent(id) + '/sessions').then(function (res) {
      if (document.getElementById('team-access-select').value !== id) return;
      status.textContent = res.active_count + ' / ' + res.limit + ' active devices';
      if (!res.items.length) { list.textContent = 'No device is signed in.'; return; }
      res.items.forEach(function (s) {
        var row = document.createElement('div');
        row.className = 'border border-hud-borderCyan bg-hud-deep p-3 space-y-1';
        row.innerHTML = '<div class="text-hud-brightCyan font-bold">' + esc(s.slot) + ' device · Session #' + s.id + '</div>' +
          '<div class="text-hud-muted">Signed in: ' + esc(new Date(s.created_at).toLocaleString()) + '</div>' +
          '<div class="text-hud-muted break-all">IP: ' + esc(s.login_ip || 'Unknown (signed in before update)') + '</div>' +
          '<div class="text-hud-muted break-all">Browser: ' + esc(s.user_agent || 'Unknown (signed in before update)') + '</div>' +
          '<button type="button" class="border border-hud-danger text-hud-danger px-3 py-1 mt-2">Remove this device</button>';
        row.querySelector('button').addEventListener('click', function () { MC_revokeTeamSession(id, s.id); });
        list.appendChild(row);
      });
    }).catch(function (e) { status.textContent = (e && e.message) || 'Could not load devices.'; });
  };
  window.MC_revokeTeamSession = function (id, sessionId) {
    var reason = document.getElementById('team-access-reason').value.trim();
    if (reason.length < 3) { toast('Enter a reason of at least 3 characters.', 'rose'); return; }
    if (!window.confirm('Remove session #' + sessionId + ' for ' + id + '? This device will lose access immediately.')) return;
    api.req('POST', '/api/v1/organizer/teams/' + encodeURIComponent(id) + '/sessions/' + sessionId + '/revoke',
      { body: { reason: reason }, idem: false }).then(function () {
      toast('Device removed. One login slot is now free.', 'cyan');
      MC_refreshTeamAccess();
    }).catch(function (e) { toast((e && e.message) || 'Could not remove device.', 'rose'); });
  };
  window.MC_rotateTeamPin = function () {
    var id = document.getElementById('team-access-select').value;
    var reason = document.getElementById('team-access-reason').value.trim();
    if (reason.length < 3) { toast('Enter a reason of at least 3 characters.', 'rose'); return; }
    if (!window.confirm('Generate a new PIN for ' + id + '? All its devices will be signed out.')) return;
    api.req('POST', '/api/v1/organizer/teams/' + encodeURIComponent(id) + '/pin/rotate',
      { body: { reason: reason }, idem: false }).then(function (res) {
      var pin = document.getElementById('team-access-new-pin');
      pin.textContent = 'New PIN for ' + id + ': ' + res.new_pin + ' — copy it now; it will not be shown again.';
      pin.classList.remove('hidden');
      document.getElementById('team-access-status').textContent = '0 / 2 active devices';
      document.getElementById('team-access-sessions').textContent = 'All previous devices were signed out.';
      toast('PIN changed on server. Share it privately.', 'amber');
    }).catch(function (e) { toast((e && e.message) || 'Could not change PIN.', 'rose'); });
  };

  function updateGps(id, report) {
    var team = MC.state.teams[id];
    if (!team || !report) return false;
    var at = Date.parse(report.reported_at);
    if (!Number.isFinite(at) || !Number.isFinite(report.lat) || !Number.isFinite(report.lng)) return false;
    if (team.gps && !team.gps.simulated && team.gps.atMs >= at) return false;
    team.gps = { lat: report.lat, lng: report.lng, atMs: at, accuracyM: report.accuracy_m };
    return true;
  }

  /* ---------- sync label + offline banner ---------- */
  function syncLabel(txt, amber) {
    var el = document.getElementById('mc-sync-label');
    if (!el) {
      try {
        var badges = document.querySelectorAll('span');
        for (var i = 0; i < badges.length; i++) {
          if ((badges[i].textContent || '').indexOf('EVENT LIVE') >= 0 && badges[i].parentNode) {
            el = document.createElement('span');
            el.id = 'mc-sync-label';
            el.className = 'text-[9px] font-mono text-hud-muted ml-2';
            badges[i].parentNode.appendChild(el);
            break;
          }
        }
      } catch (e) {}
    }
    if (el) {
      el.textContent = txt;
      el.className = 'text-[9px] font-mono ml-2 ' + (amber ? 'text-hud-amber' : 'text-hud-muted');
    }
  }
  function offlineBanner(show) {
    var b = document.getElementById('mc-offline-banner');
    if (!b) {
      b = document.createElement('div');
      b.id = 'mc-offline-banner';
      b.className = 'hidden px-4 py-1.5 bg-hud-danger/15 border-b border-hud-danger/50 text-[11px] font-mono text-hud-danger tracking-wider';
      b.textContent = 'OFFLINE — local cache shown, NOT authoritative. Mutations disabled until reconnect.';
      var main = document.querySelector('main') || document.body;
      main.insertBefore(b, main.firstChild);
    }
    b.classList.toggle('hidden', !show);
  }

  /* ---------- view-model sync (server → MC.state) ---------- */
  function syncAll() {
    return api.req('GET', '/api/v1/organizer/dashboard').then(function (dash) {
      (dash.teams || []).forEach(function (row) {
        var team = MC.state.teams[row.team_id];
        if (!team) return;
        updateGps(row.team_id, row.gps);
        team.lastVerified = row.last_verified
          ? { cpId: row.last_verified.checkpoint_id, atMs: Date.parse(row.last_verified.at) }
          : null;
      });
      MC.renderTeamLocations();
      var ev = dash.event || {};
      MC.state.event.status = ev.status || MC.state.event.status;
      if (ev.status === 'paused') {
        MC.state.event.pausedRemainingMs = (ev.remaining_seconds || 0) * 1000;
      } else {
        MC.state.event.deadlineMs = Date.now() + (ev.remaining_seconds || 0) * 1000;
        MC.state.event.pausedRemainingMs = null;
      }
      if (ev.duration_seconds) MC.state.config.durationSec = ev.duration_seconds;
      var btnToggle = document.getElementById('timerToggleBtn');
      if (btnToggle) btnToggle.textContent = { scheduled: 'START HUNT', ready: 'START HUNT',
        running: 'PAUSE', paused: 'RESUME', ended: 'ENDED', expired: 'EXPIRED' }[ev.status] || 'START HUNT';
      return api.req('GET', '/api/v1/organizer/checkpoints').then(function (cps) {
        (cps.items || []).forEach(function (c) {
          var local = null;
          MC.state.checkpoints.forEach(function (x) { if (x.id === c.id) local = x; });
          if (!local) {
            local = { id: c.id, code: c.code, riddleId: null };
            MC.state.checkpoints.push(local);
          }
          local.code = c.code; local.name = c.name;
          local.xPct = c.x_pct; local.yPct = c.y_pct;
          local.enabled = c.enabled; local.scope = c.scope || null;
          local.qrToken = SRV_PH(c.id); // placeholder: real tokens server-side only
        });
        MC.renderMap();
        return O.role === 'commander'
          ? api.req('GET', '/api/v1/organizer/export')
          : api.req('GET', '/api/v1/organizer/audit').then(function (audit) {
              return { audit: audit.items || [] };
            });
      }).then(function (exp) {
        // Rebuild scoring/history view-model from authoritative records.
        if (exp.completions) MC.state.verifyEvents = exp.completions.map(function (c) {
          return {
            id: 'EV-' + c.team_id + '-' + c.checkpoint_id, teamId: c.team_id,
            teamPuzzleId: c.team_id + '-R' + c.seq, seq: c.seq,
            cpId: c.checkpoint_id, cpCode: (MC.cpById(c.checkpoint_id) || {}).code || c.checkpoint_id,
            cpName: (MC.cpById(c.checkpoint_id) || {}).name || '',
            via: c.via, actor: '', reason: null, override: c.via === 'manual',
            atMs: Date.parse(c.at), delta: c.delta,
            clueSnapshot: { penalties: 0, reveals: [] }
          };
        }).reverse();
        var adj = {};
        (exp.ledger || []).forEach(function (e) {
          if (e.kind === 'adjust') adj[e.team_id] = (adj[e.team_id] || 0) + e.amount;
        });
        if (exp.ledger) MC.TEAM_IDS.forEach(function (id) {
          if (MC.state.teams[id]) MC.state.teams[id].manualScore = adj[id] || 0;
        });
        MC.state.audit = (exp.audit || []).map(function (a) {
          var who = String(a.actor || '');
          var ci = who.indexOf(':');
          return {
            atMs: Date.parse(a.at), actor: ci >= 0 ? who.slice(ci + 1) : who,
            action: a.action, detail: a.detail
          };
        });
        var chain = Promise.resolve();
        MC.TEAM_IDS.forEach(function (id) {
          chain = chain.then(function () {
            return api.req('GET', '/api/v1/organizer/teams/' + id);
          }).then(function (d) {
            var t = MC.state.teams[id];
            if (!t) return;
            t.name = d.name; t.status = (d.status || 'ACTIVE').toUpperCase();
            t.verified = d.verified_checkpoint_ids || [];
            t.r5CompletedAt = d.r5_completed_at ? Date.parse(d.r5_completed_at) : null;
            t.clues = {};
            (d.puzzles || []).forEach(function (p) {
              t.clues[p.seq] = p.clues_revealed || [];
              if (!MC.state.teamPuzzles[id]) MC.state.teamPuzzles[id] = {};
              MC.state.teamPuzzles[id][p.seq] = {
                question: p.riddle_text, notes: p.organizer_notes || '',
                enabled: p.enabled !== false, checkpointId: p.checkpoint ? p.checkpoint.id : '',
                qrTokenCustom: p.qr && p.qr.mode === 'team-specific' ? CUSTOM_PH(id, p.seq) : null,
                clues: (p.clues || []).map(function (c) { return { text: c.text }; }),
                updatedAt: Date.now()
              };
            });
            updateGps(id, d.gps);
          });
        });
        return chain.then(function () {
          return api.req('GET', '/api/v1/organizer/announcements?limit=20');
        }).then(function (an) {
          MC.state.broadcasts = (an.items || []).map(function (a) {
            return { text: a.text, priority: a.priority, atMs: Date.parse(a.at) };
          });
          try { MC.persist(); } catch (e) {}
          O.lastSyncMs = Date.now();
          O.online = true;
          offlineBanner(false);
          syncLabel('SYNCED ' + new Date().toTimeString().split(' ')[0], false);
          try { MC.renderAll(); MC.renderTeamLocations(); accessVisibility(); } catch (e) {}
        });
      });
    }).catch(function (e) {
      if (e && e.code === 'auth') { showLogin(); throw e; }
      O.online = false;
      offlineBanner(true);
      syncLabel('OFFLINE — CACHE', true);
      toast('OFFLINE — showing local cache, not authoritative', 'rose');
      throw e;
    });
  }
  function scheduleSync() {
    if (O.syncTimer) clearTimeout(O.syncTimer);
    O.syncTimer = setTimeout(function () { syncAll().catch(function () {}); }, 800);
  }

  /* ---------- login gate ---------- */
  function showLogin() {
    O.role = null;
    accessVisibility();
    var accessModal = document.getElementById('team-access-modal');
    if (accessModal) MC_closeTeamAccess();
    MC.TEAM_IDS.forEach(function (id) {
      MC.state.teams[id].gps = null;
    });
    MC.renderTeamLocations();
    if (O.wsCtl) { O.wsCtl.close(); O.wsCtl = null; }
    var ov = document.getElementById('mc-login-overlay');
    if (!ov) {
      ov = document.createElement('div');
      ov.id = 'mc-login-overlay';
      ov.className = 'fixed inset-0 z-[60] flex items-center justify-center bg-black/85 backdrop-blur-sm p-4';
      ov.innerHTML =
        '<div class="hud-box bg-hud-surface border border-hud-cyan p-6 max-w-sm w-full space-y-4">' +
        '<div class="font-display font-bold text-hud-brightCyan">MISSION CONTROL // ORGANISER LOGIN</div>' +
        '<div class="space-y-2 font-mono text-xs">' +
        '<div><label class="block text-hud-muted mb-1">Organiser ID</label>' +
        '<input id="mc-org-id" class="w-full bg-hud-deep border border-hud-borderCyan text-white p-2 rounded" autocomplete="username"/></div>' +
        '<div><label class="block text-hud-muted mb-1">Password</label>' +
        '<input id="mc-org-pw" type="password" class="w-full bg-hud-deep border border-hud-borderCyan text-white p-2 rounded" autocomplete="current-password"/></div>' +
        '<div id="mc-login-err" class="hidden text-hud-danger text-[11px]">Invalid credentials.</div>' +
        '</div>' +
        '<button id="mc-login-btn" class="w-full py-2 bg-hud-cyan text-black font-mono text-xs font-bold">AUTHENTICATE</button>' +
        '<button id="mc-offline-btn" class="w-full py-1.5 border border-hud-borderCyan text-hud-muted font-mono text-[11px]">Continue offline (cache only)</button>' +
        '</div>';
      document.body.appendChild(ov);
      document.getElementById('mc-login-btn').addEventListener('click', doLogin);
      document.getElementById('mc-org-pw').addEventListener('keydown', function (e) {
        if (e.key === 'Enter') doLogin();
      });
      document.getElementById('mc-offline-btn').addEventListener('click', function () {
        ov.classList.add('hidden');
        offlineBanner(true);
        syncLabel('OFFLINE — CACHE', true);
      });
      var badge = document.querySelector('.font-display.font-bold.text-xs');
      if (badge && badge.textContent.trim() === 'MC') {
        badge.style.cursor = 'pointer';
        badge.title = 'Organiser session (click to log out)';
        badge.addEventListener('click', doLogout);
      }
    }
    ov.classList.remove('hidden');
  }
  function doLogin() {
    var id = (document.getElementById('mc-org-id').value || '').trim();
    var pw = document.getElementById('mc-org-pw').value || '';
    var err = document.getElementById('mc-login-err');
    api.req('POST', '/api/v1/auth/organizer/login', {
      body: { organizer_id: id, password: pw }, idem: false
    }).then(function (res) {
      api.setSession(res.session_token, res.csrf_token);
      O.role = res.role;
      accessVisibility();
      document.getElementById('mc-org-pw').value = '';
      document.getElementById('mc-login-overlay').classList.add('hidden');
      toast('AUTHENTICATED // ' + res.role.toUpperCase(), 'cyan');
      connectWs();
      return syncAll();
    }).catch(function () {
      if (err) err.classList.remove('hidden');
    });
  }
  function doLogout() {
    api.req('POST', '/api/v1/auth/organizer/logout', { idem: false }).catch(function () {});
    api.clearSession();
    O.role = null;
    if (O.wsCtl) { try { O.wsCtl.close(); } catch (e) {} O.wsCtl = null; }
    showLogin();
  }

  function connectWs() {
    if (O.wsCtl) { try { O.wsCtl.close(); } catch (e) {} }
    syncLabel('CONNECTING…', true);
    O.wsCtl = api.wsDashboard({
      sinceId: O.wsSince,
      onOpen: function () { syncLabel('CONNECTED — SYNCING', true); },
      onSnapshot: function () { scheduleSync(); },
      onEvent: function (m) {
        O.wsSince = m.id || O.wsSince;
        if (m.kind === 'gps.updated') {
          if (updateGps(m.payload.team_id, m.payload)) MC.renderTeamLocations();
        } else {
          scheduleSync();
        }
      },
      onClose: function () { syncLabel('RECONNECTING…', true); }
    });
  }

  /* ---------- operation overrides (same modals, real API) ---------- */

  window.MC_openManualVerify = function (teamId) {
    var tOpts = MC.TEAM_IDS.map(function (id) {
      return '<option value="' + id + '"' + (id === (teamId || MC.selectedTeam) ? ' selected' : '') + '>' + id + ' — ' + esc(MC.state.teams[id].name) + '</option>';
    }).join('');
    function puzzleOpts(tid) {
      var out = '';
      for (var s = 1; s <= 5; s++) {
        var tp = (MC.state.teamPuzzles[tid] || {})[s];
        if (!tp) continue;
        var cp = null;
        MC.state.checkpoints.forEach(function (c) { if (c.id === tp.checkpointId) cp = c; });
        out += '<option value="' + s + '">R' + s + ' — ' + esc(cp ? cp.name : 'unlinked') + '</option>';
      }
      return out;
    }
    var cur = teamId || MC.selectedTeam;
    MC.openEditor('MANUAL CHECKPOINT VERIFICATION',
      'Server-enforced progression + scoring. Requires confirmation + reason. Audited with organiser identity. No duplicate scoring.',
      '<div><label class="block text-hud-muted mb-1">Team</label>' +
      '<select id="ed-team" class="w-full bg-hud-deep border border-hud-borderCyan text-white p-2 rounded" onchange="document.getElementById(\'ed-seq\').innerHTML=P27O._puzzleOpts(this.value)">' + tOpts + '</select></div>' +
      '<div><label class="block text-hud-muted mb-1">Puzzle (team sequence)</label>' +
      '<select id="ed-seq" class="w-full bg-hud-deep border border-hud-borderCyan text-white p-2 rounded">' + puzzleOpts(cur) + '</select></div>' +
      '<div><label class="block text-hud-muted mb-1">Reason (required)</label>' +
      '<textarea id="ed-reason" rows="2" class="w-full bg-hud-deep border border-hud-borderCyan text-white p-2 rounded"></textarea></div>' +
      '<label class="flex items-center gap-2 text-hud-amber"><input type="checkbox" id="ed-override"/> Authorised override (R5 requires R1–R4)</label>' +
      '<label class="flex items-center gap-2"><input type="checkbox" id="ed-confirm"/> Confirm verification</label>',
      function () {
        if (!document.getElementById('ed-confirm').checked) { toast('Confirmation required.'); return; }
        var tid = document.getElementById('ed-team').value;
        var seq = parseInt(document.getElementById('ed-seq').value, 10);
        var reason = document.getElementById('ed-reason').value.trim();
        if (!reason) { toast('A reason is required.'); return; }
        api.req('POST', '/api/v1/organizer/teams/' + tid + '/verify', {
          body: { team_id: tid, seq: seq, reason: reason, override: document.getElementById('ed-override').checked, confirm: true }
        }).then(function (res) {
          toast(tid + ' verified R' + seq + ' (+' + res.delta + ' pts) [MANUAL]', 'cyan');
          MC_closeEditor();
          scheduleSync();
        }).catch(function (e) { toast((e && e.message) || 'MANUAL VERIFY FAILED', 'rose'); });
      });
  };

  window.MC_openScoreAdjust = function (teamId) {
    var id = teamId || MC.selectedTeam;
    MC.openEditor('MANUAL SCORE ADJUSTMENT — ' + esc(id),
      'Audited. Clamped to 0–100 total. Never changes the original R5 completion timestamp.',
      '<div><label class="block text-hud-muted mb-1">Delta (−100…+100)</label>' +
      '<input id="ed-delta" type="number" min="-100" max="100" value="10" class="w-full bg-hud-deep border border-hud-borderCyan text-white p-2 rounded"/></div>' +
      '<div><label class="block text-hud-muted mb-1">Reason (required)</label>' +
      '<textarea id="ed-reason" rows="2" class="w-full bg-hud-deep border border-hud-borderCyan text-white p-2 rounded"></textarea></div>' +
      '<label class="flex items-center gap-2"><input type="checkbox" id="ed-confirm"/> Confirm adjustment</label>',
      function () {
        var d = parseInt(document.getElementById('ed-delta').value, 10);
        var reason = document.getElementById('ed-reason').value.trim();
        if (!document.getElementById('ed-confirm').checked) { toast('Confirmation required.'); return; }
        if (!reason) { toast('A reason is required.'); return; }
        api.req('POST', '/api/v1/organizer/teams/' + id + '/score-adjustments', {
          body: { delta: d, reason: reason, confirm: true }
        }).then(function (res) {
          toast('Score adjusted → ' + res.score + ' (R5 timestamp untouched)', 'cyan');
          MC_closeEditor();
          scheduleSync();
        }).catch(function (e) { toast((e && e.message) || 'ADJUST FAILED', 'rose'); });
      });
  };

  /* Token field discipline: placeholders or fresh rotations only. */
  var _saveEditor = null;
  function tokenFieldValue() {
    var n = document.getElementById('ed-token');
    return n ? n.value : null;
  }
  function sanitizeTokenField() {
    // Returns 'blocked' when the organiser typed an arbitrary token.
    var n = document.getElementById('ed-token');
    if (!n) return 'ok';
    var v = (n.value || '').trim();
    if (!v) return 'ok';
    if (O.pendingToken && v === O.pendingToken) { n.value = ''; O.pendingToken = null; return 'ok'; }
    if (/^(CUSTOM:|SRV:)/.test(v)) { n.value = ''; return 'ok'; }
    return 'blocked';
  }
  window.MC_rotateToken = function () {
    var title = (document.getElementById('editor-title') || {}).textContent || '';
    var m = title.match(/EDIT (TH-\d+)-R(\d)/);
    if (!m) { toast('Open a team puzzle first.'); return; }
    api.req('POST', '/api/v1/organizer/teams/' + m[1] + '/puzzles/' + m[2] + '/qr-token/rotate', { idem: false }).then(function (res) {
      O.pendingToken = res.qr_token;
      var n = document.getElementById('ed-token');
      if (n) { n.type = 'text'; n.value = res.qr_token; }
      toast('ROTATED — active now. COPY/print immediately, then Save.', 'amber');
    }).catch(function (e) { toast((e && e.message) || 'ROTATE FAILED', 'rose'); });
  };
  window.MC_copyToken = function () {
    var n = document.getElementById('ed-token');
    var v = n ? n.value : '';
    if (!v || /^(CUSTOM:|SRV:)/.test(v)) { toast('Nothing copyable — ROTATE first, then copy.'); return; }
    function done() { toast('Token copied (handle as a secret).'); }
    try {
      if (navigator.clipboard && navigator.clipboard.writeText) navigator.clipboard.writeText(v).then(done, function () { toast('Copy blocked — token visible in field.'); });
      else toast('Clipboard unavailable — token visible in field.');
    } catch (e) { toast('Clipboard unavailable — token visible in field.'); }
  };

  function pushTeamPuzzle(teamId, seq) {
    var tp = (MC.state.teamPuzzles[teamId] || {})[seq];
    if (!tp) return Promise.resolve();
    var chain = api.req('PUT', '/api/v1/organizer/teams/' + teamId + '/puzzles/' + seq, {
      body: {
        riddle_text: tp.question, organizer_notes: tp.notes || '',
        enabled: tp.enabled !== false, checkpoint_id: tp.checkpointId || undefined
      }
    });
    (tp.clues || []).forEach(function (c, i) {
      chain = chain.then(function () {
        return api.req('PUT', '/api/v1/organizer/teams/' + teamId + '/puzzles/' + seq + '/clues/' + (i + 1), { body: { text: c.text } });
      });
    });
    return chain;
  }
  function pushCheckpoint(cpId) {
    var cp = null;
    MC.state.checkpoints.forEach(function (c) { if (c.id === cpId) cp = c; });
    if (!cp) return Promise.resolve();
    return api.req('PUT', '/api/v1/organizer/checkpoints/' + cpId, {
      body: { name: cp.name, x_pct: cp.xPct, y_pct: cp.yPct, enabled: cp.enabled }
    });
  }

  function wrapSaveEditor() {
    if (_saveEditor) return;
    _saveEditor = MC_saveEditor;
    MC_saveEditor = function () {
      var title = ((document.getElementById('editor-title') || {}).textContent) || '';
      var teamPuzzle = title.match(/EDIT (TH-\d+)-R(\d)/);
      var checkpoint = title.match(/CHECKPOINT ([A-Za-z0-9_-]+)/);
      var template = title.match(/RIDDLE (R\d)/);
      if (teamPuzzle && sanitizeTokenField() === 'blocked') {
        toast('Tokens are server-issued — use ROTATE, then Save.', 'rose');
        return;
      }
      if (title.indexOf('CHECKPOINT') >= 0) {
        var n = document.getElementById('ed-token');
        if (n && /^(CUSTOM:|SRV:)/.test(n.value || '')) n.value = '';
      }
      _saveEditor();
      // Push authoritative copies; reconcile display from server after.
      var jobs = [];
      if (teamPuzzle) {
        jobs.push({ kind: 'tp', team: teamPuzzle[1], seq: parseInt(teamPuzzle[2], 10) });
      } else if (checkpoint && title.indexOf('EDIT CHECKPOINT') === 0) {
        jobs.push({ kind: 'cp', id: checkpoint[1] });
      } else if (template && (title.indexOf('ADD RIDDLE') === 0 || title.indexOf('EDIT RIDDLE') === 0)) {
        jobs.push({ kind: 'tpl', id: template[1] });
      }
      if (!jobs.length) return;
      var chain = Promise.resolve();
      jobs.forEach(function (j) {
        chain = chain.then(function () {
          if (j.kind === 'tp') return pushTeamPuzzle(j.team, j.seq).catch(function (e) {
            toast('SERVER REJECTED PUZZLE SAVE: ' + (e.message || ''), 'rose');
          });
          if (j.kind === 'cp') return pushCheckpoint(j.id).catch(function (e) {
            toast('SERVER REJECTED CHECKPOINT SAVE: ' + (e.message || ''), 'rose');
          });
          var r = null;
          MC.state.riddles.forEach(function (x) { if (x.id === j.id) r = x; });
          if (!r) return null;
          return api.req('PUT', '/api/v1/organizer/riddles/' + j.id, {
            body: {
              title: r.title, enabled: r.enabled, question: r.question,
              clues: (r.clues || []).map(function (c) { return { text: c.text, deduction: c.deduction }; }),
              checkpoint_id: r.checkpointId
            }
          }).catch(function (e) { toast('SERVER REJECTED TEMPLATE SAVE: ' + (e.message || ''), 'rose'); });
        });
      });
      chain.then(function () { scheduleSync(); });
    };
  }

  window.MC_saveConfig = function () {
    function num(id) { var n = document.getElementById(id); return n ? parseInt(n.value, 10) : NaN; }
    var d = [num('set-ded0'), num('set-ded1'), num('set-ded2')];
    var durMin = num('set-dur');
    if (!d.every(function (x) { return Number.isInteger(x) && x >= 0 && x <= 20; })) { toast('Penalties must be integers 0–20.'); return; }
    var body = { clue_penalties: d };
    if (Number.isInteger(durMin) && durMin >= 10 && durMin <= 360) body.duration_seconds = durMin * 60;
    api.req('PUT', '/api/v1/organizer/config', { body: body }).then(function (res) {
      toast('Configuration saved (' + ((res.notes || []).join('; ') || 'no-op') + '). Past reveals untouched.', 'cyan');
      scheduleSync();
    }).catch(function (e) { toast((e && e.message) || 'CONFIG SAVE FAILED', 'rose'); });
  };

  window.MC_eventCtl = function (action) {
    var reason = ((document.getElementById('event-reason') || {}).value) || '';
    var map = { start: 'start', pause: 'pause', resume: 'resume', end: 'end', restart: 'restart' };
    if (!map[action]) { toast('Unknown event action.'); return; }
    if ((action === 'end' || action === 'restart') && !window.confirm('Confirm event ' + action + '?')) return;
    return api.req('POST', '/api/v1/organizer/event/' + map[action], { body: { reason: reason, confirm: true } }).then(function (res) {
      toast('Event ' + res.status.toUpperCase(), 'cyan');
      MC.state.event.status = res.status;
      try {
        localStorage.setItem('PERCEPTRON27_EVENT_STATUS', res.status);
        if (typeof BroadcastChannel !== 'undefined') {
          var bc = new BroadcastChannel('p27_event_bus');
          bc.postMessage({ type: 'EVENT_STATUS', status: res.status, at: Date.now() });
          bc.close();
        }
      } catch (x) {}
      if (res.status === 'paused') {
        MC.state.event.pausedRemainingMs = (res.remaining_seconds || 0) * 1000;
      } else {
        MC.state.event.deadlineMs = Date.now() + (res.remaining_seconds || 0) * 1000;
        MC.state.event.pausedRemainingMs = null;
      }
      var b = document.getElementById('timerToggleBtn');
      if (b) b.textContent = res.status === 'paused' ? 'RESUME' : 'PAUSE';
      try { MC.renderAll(); } catch (x) {}
      scheduleSync();
      return res;
    }).catch(function (e) { toast((e && e.message) || 'EVENT CONTROL FAILED', 'rose'); throw e; });
  };

  window.MC_export = function () {
    api.req('GET', '/api/v1/organizer/export', { idem: false }).then(function (data) {
      var blob = new Blob([JSON.stringify(data, null, 2)], { type: 'application/json' });
      var a = document.createElement('a');
      a.href = URL.createObjectURL(blob);
      a.download = 'perceptron27-export.json';
      a.click();
      toast('Export downloaded (secrets excluded).');
    }).catch(function (e) { toast((e && e.message) || 'EXPORT FAILED', 'rose'); });
  };
  window.exportAuditLog = window.MC_export;

  function announce(text, priority) {
    api.req('POST', '/api/v1/organizer/announcements', {
      body: { text: text, priority: priority || 'INFO' }
    }).then(function () { toast('Announcement transmitted.', 'cyan'); scheduleSync(); })
      .catch(function (e) { toast((e && e.message) || 'BROADCAST FAILED', 'rose'); });
  }
  window.submitBroadcast = function () {
    var msg = (document.getElementById('broadcastContent') || {}).value || '';
    if (!msg.trim()) { toast('Broadcast message required.'); return; }
    announce(msg.trim(), (document.getElementById('broadcastPriority') || {}).value || 'INFO');
    var m = document.getElementById('modal-broadcast');
    if (m) m.classList.add('hidden');
    var bc = document.getElementById('broadcastContent');
    if (bc) bc.value = '';
  };
  window.sendQuickBroadcast = function () {
    var input = document.getElementById('quickBroadcastMsg');
    if (input && input.value.trim() !== '') {
      announce(input.value.trim(), 'INFO');
      input.value = '';
    }
  };

  window.MC_reset = function () {
    MC.openEditor('RESET — SERVER CLOCK ONLY',
      'Destructive local wipe is disabled. This restarts the event clock (progress preserved) and is audited. Full data reset requires backend-shell restore.',
      '<div><label class="block text-hud-muted mb-1">Reason (required)</label>' +
      '<textarea id="ed-reason" rows="2" class="w-full bg-hud-deep border border-hud-borderCyan text-white p-2 rounded"></textarea></div>' +
      '<label class="flex items-center gap-2"><input type="checkbox" id="ed-confirm"/> Confirm clock restart</label>',
      function () {
        if (!document.getElementById('ed-confirm').checked) { toast('Confirmation required.'); return; }
        var reason = document.getElementById('ed-reason').value.trim();
        if (!reason) { toast('A reason is required.'); return; }
        api.req('POST', '/api/v1/organizer/event/restart', { body: { reason: reason, confirm: true } }).then(function () {
          MC_closeEditor();
          scheduleSync();
        }).catch(function (e) { toast((e && e.message) || 'RESTART FAILED', 'rose'); });
      });
  };

  window.MC_sync = function () {
    syncAll().then(function () { toast('Synced from server (authoritative).'); }).catch(function () {});
  };

  /* ---------- boot: login gate, then authoritative render ---------- */
  document.addEventListener('DOMContentLoaded', function () {
    wrapSaveEditor();
    showLogin();
    syncLabel('LOGIN REQUIRED', true);
    window.addEventListener('online', function () { syncAll().catch(function () {}); });
  });

  window.P27O = {
    api: api, sync: syncAll, scheduleSync: scheduleSync,
    lastSyncMs: function () { return O.lastSyncMs; },
    _puzzleOpts: function (tid) {
      var out = '';
      for (var s = 1; s <= 5; s++) {
        var tp = (MC.state.teamPuzzles[tid] || {})[s];
        if (!tp) continue;
        var cp = null;
        MC.state.checkpoints.forEach(function (c) { if (c.id === tp.checkpointId) cp = c; });
        out += '<option value="' + s + '">R' + s + ' — ' + esc(cp ? cp.name : 'unlinked') + '</option>';
      }
      return out;
    }
  };
})();
