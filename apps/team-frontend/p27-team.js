/* P27 Team App integration: server-authoritative gameplay.
 * Overrides the mock data layer ONLY (login, state, clue, verify, clock).
 * All screens, IDs, styling, renderers, and navigation stay exactly as-is.
 * localStorage remains as an offline CACHE (validated); the backend is truth.
 * QR tokens: raw scan content is POSTed to the server; the client NEVER
 * compares tokens locally and holds no valid token list.
 */
(function () {
  'use strict';
  if (!window.P27) { console.error('P27 client missing'); return; }

  var api = new P27.Client({ sessionNamespace: 'team' });
  var T = {
    teamId: null, lastSyncMs: 0, lastAnnId: 0,
    clockTimer: null, pollTimer: null, annTimer: null,
    gpsTimer: null, gpsEnabled: false, gpsGeneration: 0,
    pendingScan: null
  };

  function toast(msg, color) {
    try { showToast(msg, color || 'cyan'); } catch (e) { console.log(msg); }
  }

  /* Map GET /team/state onto the existing gameState shape. */
  function applyState(s) {
    if (T.teamId !== s.team_id) {
      T.pendingScan = null;
      pauseGps();
      T.gpsEnabled = false;
      try { T.gpsEnabled = sessionStorage.getItem('p27_location_' + s.team_id) === 'on'; } catch (e) {}
    }
    gameState.teamId = s.team_id;
    T.teamId = s.team_id;
    gameState.authenticated = true;
    gameState.missionStarted = s.event.status !== 'scheduled';
    var durMs = s.event.duration_seconds * 1000;
    var elapsedMs = Math.max(0, durMs - (s.event.remaining_seconds * 1000));
    gameState.missionStartTime = Date.now() - elapsedMs;
    gameState.missionComplete = !!s.finished;
    gameState.timeExpired = !s.finished &&
      (s.event.status === 'ended' || s.event.status === 'expired');
    setServerClock(s.event.remaining_seconds, s.event.status);
    gameState.currentRiddleIndex = Math.max(0, Math.min(4, (s.finished ? 5 : s.current_seq) - 1));
    for (var i = 0; i < 5; i++) {
      var p = s.puzzles.find(function (puzzle) { return puzzle.seq === i + 1; });
      var rs = gameState.riddleStates[i + 1];
      if (!p || !rs) continue;
      var solved = !!p.solved;
      rs.solved = solved;
      rs.verifiedQR = solved;
      rs.scoreEarned = solved ? (p.earned || 0) : 0;
      var used = [];
      var ded = 0;
      (p.clues || []).forEach(function (c) {
        if (c.revealed) { used.push(c.n); ded += (c.penalty || 0); }
      });
      rs.cluesUsed = used;
      rs.clueDeduction = ded;
      rs.solvedTimestamp = null; // history times live server-side (except just-verified, set below)
      // Authoritative display content for unlocked/current puzzles.
      var rd = RIDDLES_DATA[i];
      if (rd && p.riddle_text) rd.riddleText = p.riddle_text;
      // Clear old display names as well when switching teams or resetting progress.
      if (rd) rd.checkpoint = solved && p.checkpoint && p.checkpoint.name
        ? p.checkpoint.name : 'Location undisclosed';
      if (rd && rd.clues) {
        (p.clues || []).forEach(function (c, k) {
          if (rd.clues[k] && c.text) rd.clues[k].text = c.text;
          if (rd.clues[k]) rd.clues[k].deduction = (c.penalty != null ? c.penalty : rd.clues[k].deduction);
        });
      }
    }
    gameState.verifiedCheckpoints = [];
    for (var j = 0; j < 5; j++) {
      if (gameState.riddleStates[j + 1].solved) gameState.verifiedCheckpoints.push('R' + (j + 1));
    }
    gameState.serverScore = s.score;
    recalculateTotalScore();
    if (s.finished && s.r5_completed_at) {
      gameState.completionTimestamp = Date.parse(s.r5_completed_at);
      gameState.completionTime = getElapsedTimeFormatted(gameState.completionTimestamp);
    } else {
      gameState.completionTimestamp = null;
      gameState.completionTime = null;
    }
    try { localStorage.setItem('PERCEPTRON27_ACTIVE_TEAM', s.team_id); } catch (e) {}
    saveGameState();
    updateGpsStatus();
    T.lastSyncMs = Date.now();
  }

  // Keep the server's ledger total even when the legacy view recalculates.
  var _recalc = recalculateTotalScore;
  recalculateTotalScore = function () {
    gameState.totalScore = Number.isInteger(gameState.serverScore) ? gameState.serverScore : _recalc();
    var el = document.getElementById('dash-total-score');
    if (el) el.textContent = 'SCORE: ' + gameState.totalScore;
    return gameState.totalScore;
  };

  function sync() {
    var session = api.token;
    return api.req('GET', '/api/v1/team/state').then(function (s) {
      if (session !== api.token) throw { code: 'stale', message: 'session changed' };
      applyState(s);
      try { updateHUDTeamTag(); } catch (e) {}
      return s;
    }).catch(function (e) {
      if (e && e.code === 'auth') {
        api.clearSession();
        T.pendingScan = null;
        pauseGps();
        T.gpsEnabled = false;
        updateGpsStatus();
        try { localStorage.removeItem('PERCEPTRON27_ACTIVE_TEAM'); } catch (x) {}
        gameState = freshDefaultState();
        try { goToScreen(1, false); } catch (x) {}
        toast('SESSION EXPIRED // PLEASE LOG IN AGAIN', 'amber');
      } else if (!e || e.code !== 'stale') {
        toast('OFFLINE — showing last synced state. ' + (e.message || ''), 'amber');
      }
      throw e;
    });
  }

  /* ---- login ---- */
  window.handleLoginSubmit = function () {
    var idEl = document.getElementById('input-team-id');
    var pinEl = document.getElementById('input-team-pin');
    var box = document.getElementById('login-feedback-box');
    var txt = document.getElementById('login-feedback-text');
    var btn = document.getElementById('login-btn-label');
    function fb(msg, ok) {
      if (!box || !txt) return;
      box.classList.remove('hidden');
      txt.textContent = msg;
    }
    var teamId = (idEl && idEl.value || '').trim().toUpperCase();
    var pin = (pinEl && pinEl.value || '').trim();
    if (!teamId || !pin) { fb('ERROR: TEAM ID & PIN REQUIRED'); return; }
    if (btn) btn.textContent = 'AUTHENTICATING...';
    api.req('POST', '/api/v1/auth/team/login', {
      body: { team_id: teamId, pin: pin }, idem: false
    }).then(function (res) {
      api.setSession(res.session_token, res.csrf_token);
      if (pinEl) pinEl.value = '';
      fb('ACCESS GRANTED // SYNCING NEURAL LINK...');
      return sync();
    }).then(function () {
      if (btn) btn.textContent = 'INITIATE ACCESS';
      initMissionClock();
      startGps();
      startPolling();
      goToScreen(gameState.missionComplete ? 6 : T.serverRemaining.status === 'scheduled' ? 'lobby' : 2);
    }).catch(function (e) {
      if (btn) btn.textContent = 'INITIATE ACCESS';
      if (e && e.code !== 'auth') toast(e.message || 'LOGIN FAILED', 'rose');
      else fb('ACCESS DENIED // INVALID CREDENTIALS');
    });
  };

  /* ---- authoritative clock (server remaining; local tick between polls) ---- */
  function setServerClock(sec, status) {
    T.serverRemaining = { sec: sec, at: Date.now(), monoAt: performance.now(), status: status };
    paintMissionClock();
  }
  function paintMissionClock() {
    var base = T.serverRemaining, el = document.getElementById('mission-clock');
    if (!base || !el) return;
    var elapsed = Math.floor(Math.max(0, performance.now() - base.monoAt) / 1000);
    var rem = Math.max(0, base.status === 'running' ? base.sec - elapsed : base.sec);
    function p(n) { return String(n).padStart(2, '0'); }
    var formatted = p(Math.floor(rem / 3600)) + ':' + p(Math.floor(rem % 3600 / 60)) + ':' + p(rem % 60);
    el.textContent = (base.status === 'paused' ? 'PAUSED ' : '') + formatted;
    if (base.status === 'running' && rem <= 0 && !gameState.missionComplete && !gameState.timeExpired) {
      gameState.timeExpired = true;
      saveGameState();
      lockMissionExpired();
    }
  }
  window.initMissionClock = function () {
    if (T.clockTimer) { clearInterval(T.clockTimer); T.clockTimer = null; }
    if (T.pollTimer) { clearInterval(T.pollTimer); T.pollTimer = null; }
    function poll() {
      // A commander can remove a lost/unwanted device or rotate its team PIN.
      // Check the session while this screen is open so access disappears promptly.
      api.req('GET', '/api/v1/auth/team/me').catch(function (e) {
        if (e && e.code === 'auth') sync().catch(function () {});
      });
      api.req('GET', '/api/v1/event/state').then(function (st) {
        var rem = st.remaining_seconds;
        setServerClock(rem, st.status);
        if ((st.status === 'ended' || st.status === 'expired') && !gameState.missionComplete) {
          gameState.timeExpired = true;
          saveGameState();
          lockMissionExpired();
        } else if (st.status === 'running' && rem > 0) {
          if (gameState.timeExpired && !gameState.missionComplete) {
            gameState.timeExpired = false;
            saveGameState();
            var tm = document.getElementById('timeout-modal');
            if (tm) { tm.classList.add('hidden'); tm.classList.remove('flex'); }
          }
          var lobbyEl = document.getElementById('screen-lobby');
          if (gameState.activeScreen === 'lobby' || (lobbyEl && !lobbyEl.classList.contains('hidden'))) {
            if (window._onCommanderLaunch) window._onCommanderLaunch();
            else if (typeof goToScreen === 'function') goToScreen(2);
          }
        }
      }).catch(function () { /* keep local tick; offline toast throttled by sync */ });
    }
    paintMissionClock();
    T.clockTimer = setInterval(paintMissionClock, 1000);
    poll();
    T.pollTimer = setInterval(poll, T.serverRemaining.status === 'scheduled' ? 5000 : 15000);
    T._pollFn = poll; // stored for visibility-resume re-sync below
  };

  function startPolling() {
    if (T.annTimer) clearInterval(T.annTimer);
    T.annTimer = setInterval(function () {
      if (!gameState.authenticated) return;
      api.req('GET', '/api/v1/team/announcements?since_id=' + T.lastAnnId).then(function (r) {
        (r.items || []).forEach(function (a) {
          if (a.id > T.lastAnnId) T.lastAnnId = a.id;
          toast('ANNOUNCEMENT: ' + a.text, 'amber');
        });
      }).catch(function () {});
    }, 60000);
  }

  function recoverTeamView() {
    var previousIndex = gameState.currentRiddleIndex;
    return sync().then(function () {
      if (isScanProcessing) return;
      if (gameState.missionComplete) { goToScreen(6); return; }
      if (gameState.timeExpired) { lockMissionExpired(); return; }
      if (gameState.activeScreen === 2) renderMissionDashboard();
      else if (gameState.activeScreen >= 3 && gameState.activeScreen <= 5) {
        if (previousIndex !== gameState.currentRiddleIndex || gameState.activeScreen === 5) goToScreen(3);
        else if (gameState.activeScreen === 3) renderActiveRiddle();
        else if (gameState.activeScreen === 4 && !cameraStream && document.visibilityState !== 'hidden') initCameraStream();
      }
    });
  }

  /* ---- Page Visibility: pause timers when backgrounded, resume on foreground ----
   * Eliminates radio wakeups while the phone screen is locked or user switches apps.
   * On foregrounding we immediately re-poll (to resync any missed state) then restart
   * the interval timers. The local clock keeps ticking via Date.now() math so the
   * displayed countdown never freezes from the user's perspective.
   */
  document.addEventListener('visibilitychange', function () {
    if (document.visibilityState === 'hidden') {
      pauseGps();
      stopCameraStream();
      // Pause all network polls to save battery while backgrounded.
      if (T.clockTimer)  { clearInterval(T.clockTimer);  T.clockTimer  = null; }
      if (T.pollTimer)   { clearInterval(T.pollTimer);   T.pollTimer   = null; }
      if (T.annTimer)    { clearInterval(T.annTimer);    T.annTimer    = null; }
    } else {
      // Resumed — immediately re-sync server time then restart all intervals.
      if (gameState.authenticated) {
        startGps();
        recoverTeamView().catch(function () {});
        if (T._pollFn) T._pollFn();
        // Restart clock ticker (visual only; no network).
        if (!T.clockTimer) {
          T.clockTimer = setInterval(paintMissionClock, 1000);
        }
        // Restart network poll timers.
        if (!T.pollTimer && T._pollFn) T.pollTimer = setInterval(T._pollFn, 15000);
        startPolling();
      }
    }
  });

  /* ---- clue reveal via server ---- */
  window.executeCluePurchase = function () {
    var pending = pendingCluePurchase;
    pendingCluePurchase = null;
    try { closeModal('clue-confirm-modal'); } catch (e) {}
    if (!pending) return;
    api.req('POST', '/api/v1/team/clues/reveal', {
      body: { seq: pending.riddleId, n: pending.clueId }
    }).then(function (res) {
      toast(res.deduplicated ? 'CLUE ALREADY REVEALED' : ('CLUE 0' + pending.clueId + ' UNLOCKED // -' + res.penalty + ' PTS'), 'amber');
      return sync();
    }).then(function () { renderActiveRiddle(); }).catch(function (e) {
      toast((e && e.message) || 'CLUE REQUEST FAILED', 'rose');
    });
  };

  /* ---- QR verification via server (camera + manual share this path) ---- */
  window.validateScannedCode = function (code) {
    if (isScanProcessing) return;
    if (gameState.timeExpired && !gameState.missionComplete) { lockMissionExpired(); return; }
    var raw = (code == null ? '' : String(code)).trim();
    if (!raw) { toast('EMPTY SCAN // ALIGN QR OR TYPE TOKEN', 'amber'); return; }
    if (!T.pendingScan || T.pendingScan.token !== raw) {
      T.pendingScan = { token: raw, key: P27.newKey() };
    }
    var scan = T.pendingScan;
    isScanProcessing = true;
    var box = document.getElementById('scanner-feedback-box');
    if (box) box.classList.remove('hidden');
    api.req('POST', '/api/v1/team/checkpoints/verify', {
      body: { token: raw }, idemKey: scan.key
    }).then(function (res) {
      setScanFeedback(true, res.deduplicated ? 'ALREADY PROCESSED // NO DUPLICATE MARKS'
        : 'CHECKPOINT VERIFIED // LOCATION SIGNAL ACQUIRED');
      return sync().then(function () {
        T.pendingScan = null;
        var rs = gameState.riddleStates[res.seq];
        if (rs) rs.solvedTimestamp = Date.now(); // local display of just-verified moment
        // Stay on the just-verified riddle for the verify screen (server
        // current_seq already points at the NEXT unsolved riddle).
        gameState.currentRiddleIndex = Math.max(0, Math.min(4, (res.seq || 1) - 1));
        saveGameState();
        try { stopCameraStream(); } catch (e) {}
        setTimeout(function () { isScanProcessing = false; goToScreen(5); }, 700);
      }, function () {
        stopCameraStream();
        showManualFallback();
        setScanFeedback(true, 'CHECKPOINT RECORDED // REFRESH OR RETRY TO SYNC PROGRESS');
        isScanProcessing = false;
      });
    }, function (e) {
      if (e && (e.code === 'network' || e.status >= 500)) {
        stopCameraStream();
        showManualFallback();
        setScanFeedback(false, 'SCAN STATUS UNKNOWN // RECONNECT AND RETRY THE SAME QR');
        toast('OFFLINE — scan status unknown. Retry the same QR after reconnecting.', 'rose');
      } else {
        if (T.pendingScan === scan) T.pendingScan = null;
        setScanFeedback(false, ((e && e.message) || 'SCAN FAILED').toUpperCase());
      }
      setTimeout(function () { isScanProcessing = false; }, 200);
    });
  };

  /* ---- progression + completion from server truth ---- */
  window.handleVerifyNextStep = function () {
    if (gameState.timeExpired && !gameState.missionComplete) { lockMissionExpired(); return; }
    sync().then(function () {
      // Server is truth: index already points at the next unsolved riddle.
      // Advance to results only when R5 is actually solved.
      if (gameState.missionComplete) {
        finalizeVictory();
        goToScreen(6);
        return;
      }
      var nx = RIDDLES_DATA[gameState.currentRiddleIndex];
      if (!nx) { goToScreen(2); return; }
      goToScreen(3);
    }).catch(function () { toast('OFFLINE — cannot advance without server confirmation', 'amber'); });
  };

  window.finalizeVictory = function () {
    function recordCompletion() {
      if (!gameState.missionComplete) return;
      if (!gameState.completionCode) {
        var chars = 'ABCDEFGHJKLMNPQRSTUVWXYZ23456789', code = 'TH27-';
        for (var i = 0; i < 4; i++) code += chars.charAt(Math.floor(Math.random() * chars.length));
        gameState.completionCode = code; // display reference only; official record is server R5 time
      }
      saveGameState();
    }
    // Results render immediately, so prepare already-verified display data now.
    if (gameState.missionComplete) {
      recordCompletion();
      return Promise.resolve();
    }
    return sync().then(recordCompletion).catch(function () {});
  };

  function updateGpsStatus(message) {
    var button = document.getElementById('team-location-toggle');
    var status = document.getElementById('team-location-status');
    button.textContent = T.gpsEnabled ? 'Stop sharing' : 'Share location';
    button.setAttribute('aria-pressed', String(T.gpsEnabled));
    if (message || !T.gpsEnabled) {
      status.textContent = message || 'Share your phone’s location with Mission Control during the hunt.';
    }
  }

  function pauseGps() {
    clearInterval(T.gpsTimer);
    T.gpsTimer = null;
    T.gpsGeneration += 1;
  }

  function setGpsEnabled(enabled) {
    pauseGps();
    T.gpsEnabled = enabled;
    try {
      var key = 'p27_location_' + T.teamId;
      if (enabled) sessionStorage.setItem(key, 'on');
      else sessionStorage.removeItem(key);
    } catch (e) {}
    updateGpsStatus();
    if (enabled) startGps();
  }

  function startGps() {
    if (!T.gpsEnabled || T.gpsTimer !== null || !gameState.authenticated ||
        document.visibilityState === 'hidden') return;
    if (!navigator.geolocation || !window.isSecureContext) {
      setGpsEnabled(false);
      updateGpsStatus('Location sharing requires a secure connection');
      return;
    }
    var generation = T.gpsGeneration;
    function shareFix() {
      if (generation !== T.gpsGeneration || document.visibilityState === 'hidden' ||
          !gameState.authenticated || !navigator.onLine) return;
      navigator.geolocation.getCurrentPosition(function (pos) {
        if (generation !== T.gpsGeneration || document.visibilityState === 'hidden') return;
        var c = pos.coords;
        api.req('POST', '/api/v1/team/location', {
          body: {
            lat: c.latitude, lng: c.longitude,
            accuracy_m: c.accuracy,
            reported_at: new Date(pos.timestamp).toISOString()
          }, idem: false
        }).then(function () {
          if (generation === T.gpsGeneration) updateGpsStatus('Sharing location with Mission Control');
        }).catch(function () {
          if (generation === T.gpsGeneration) updateGpsStatus('Location update failed. Retrying…');
        });
      }, function (err) {
        if (generation !== T.gpsGeneration) return;
        if (err.code === 1) {
          setGpsEnabled(false);
          updateGpsStatus('Location permission denied');
        } else {
          updateGpsStatus('Waiting for a GPS fix…');
        }
      }, { enableHighAccuracy: true, timeout: 15000, maximumAge: 0 });
    }
    updateGpsStatus('Sharing location with Mission Control…');
    T.gpsTimer = setInterval(shareFix, 20000);
    shareFix();
  }

  /* ---- boot: upgrade cache to server truth when a session exists ---- */
  document.addEventListener('DOMContentLoaded', function () {
    document.getElementById('team-location-toggle').addEventListener('click', function () {
      if (gameState.authenticated) setGpsEnabled(!T.gpsEnabled);
    });
    window.addEventListener('offline', function () {
      if (T.gpsEnabled) {
        pauseGps();
        updateGpsStatus('Offline. Location sharing will resume when connected.');
      }
    });
    window.addEventListener('online', startGps);
    window.addEventListener('online', function () {
      if (!gameState.authenticated) return;
      toast('BACK ONLINE — syncing', 'cyan');
      recoverTeamView().catch(function () {});
    });
    window.addEventListener('offline', function () {
      if (gameState.authenticated) toast('OFFLINE — changes paused until reconnect', 'rose');
    });
    var hint = null;
    try { hint = localStorage.getItem('PERCEPTRON27_ACTIVE_TEAM'); } catch (e) {}
    if (!hint) return; // never logged in here: stay on login screen
    api.req('GET', '/api/v1/team/state').then(function (s) {
      applyState(s);
      try { updateHUDTeamTag(); } catch (e) {}
      initMissionClock();
      startGps();
      startPolling();
      if (gameState.missionComplete) { try { renderScreen6Stats(); } catch (e) {} goToScreen(6, false); }
      else if (T.serverRemaining.status === 'scheduled') goToScreen('lobby', false);
      else goToScreen(gameState.activeScreen >= 2 ? gameState.activeScreen : 2, false);
    }).catch(function (e) {
      if (e && e.code === 'auth') {
        try { localStorage.removeItem('PERCEPTRON27_ACTIVE_TEAM'); } catch (x) {}
        gameState = freshDefaultState();
        goToScreen(1, false);
      } else {
        toast('OFFLINE — showing last synced state', 'amber');
      }
    });
  });

  window.P27T = { api: api, sync: sync, state: function () { return T; } };
})();
