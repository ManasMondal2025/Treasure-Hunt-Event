/* Optional presentation effects. Gameplay and score remain server-authoritative. */
(function () {
  'use strict';
  var soundOn = false;
  var audio = null;
  var unlockPending = null;
  try { soundOn = localStorage.getItem('p27_effects_enabled') === 'yes'; } catch (e) {}

  function initAudio() {
    if (!soundOn || audio) return;
    var Context = window.AudioContext || window.webkitAudioContext;
    if (Context) {
      try { audio = new Context(); } catch (e) {}
    }
  }
  document.addEventListener('pointerdown', initAudio);

  function journey(hostId, after) {
    var host = document.getElementById(hostId);
    if (host) return host;
    host = document.createElement('section');
    host.id = hostId;
    host.className = 'p27-journey hud-panel-sm';
    host.setAttribute('aria-label', 'Five-riddle journey');
    var heading = document.createElement('div');
    heading.className = 'p27-journey-heading';
    heading.textContent = 'Mission path';
    host.appendChild(heading);
    var path = document.createElement('ol');
    path.className = 'p27-journey-path';
    for (var i = 1; i <= 5; i++) {
      var node = document.createElement('li');
      node.dataset.seq = String(i);
      var orb = document.createElement('span');
      orb.className = 'p27-journey-orb';
      orb.textContent = String(i).padStart(2, '0');
      node.appendChild(orb);
      path.appendChild(node);
    }
    host.appendChild(path);
    after.insertAdjacentElement('afterend', host);
    return host;
  }

  function renderJourney() {
    if (typeof gameState === 'undefined' || !gameState.authenticated) return;
    var dashboard = document.getElementById('screen-2');
    var riddle = document.getElementById('screen-3');
    if (!dashboard || !riddle) return;
    journey('dashboard-journey', dashboard.children[1]);
    journey('riddle-journey', riddle.children[0]);
    document.querySelectorAll('.p27-journey li').forEach(function (node) {
      var seq = Number(node.dataset.seq);
      var solved = !!(gameState.riddleStates[seq] && gameState.riddleStates[seq].solved);
      var current = !gameState.missionComplete && seq === gameState.currentRiddleIndex + 1;
      var state = solved ? 'solved' : current ? 'current' : 'locked';
      node.dataset.state = state;
      node.setAttribute('aria-label', 'Riddle ' + seq + ': ' + state);
      if (current) node.setAttribute('aria-current', 'step');
      else node.removeAttribute('aria-current');
    });
  }

  function playSuccess() {
    if (!soundOn) return;
    if (navigator.vibrate) navigator.vibrate([45, 35, 85]);
    if (!audio) return;
    audio.resume().then(function () {
      var now = audio.currentTime;
      [523, 784].forEach(function (frequency, index) {
        var oscillator = audio.createOscillator();
        var gain = audio.createGain();
        oscillator.type = 'sine';
        oscillator.frequency.value = frequency;
        gain.gain.setValueAtTime(0.0001, now + index * 0.12);
        gain.gain.exponentialRampToValueAtTime(0.07, now + index * 0.12 + 0.02);
        gain.gain.exponentialRampToValueAtTime(0.0001, now + index * 0.12 + 0.25);
        oscillator.connect(gain).connect(audio.destination);
        oscillator.start(now + index * 0.12);
        oscillator.stop(now + index * 0.12 + 0.26);
      });
    }).catch(function () {});
  }

  var nav = document.getElementById('hud-top-nav');
  if (nav) {
    var toggle = document.createElement('button');
    toggle.id = 'mission-effects-toggle';
    toggle.type = 'button';
    toggle.className = 'p27-effects-toggle';
    toggle.setAttribute('aria-label', 'Sound and vibration');
    function updateToggle() {
      toggle.textContent = soundOn ? 'FX on' : 'FX off';
      toggle.setAttribute('aria-pressed', String(soundOn));
    }
    updateToggle();
    toggle.addEventListener('click', function () {
      soundOn = !soundOn;
      try { localStorage.setItem('p27_effects_enabled', soundOn ? 'yes' : 'no'); } catch (e) {}
      initAudio();
      if (audio && soundOn) audio.resume().catch(function () {});
      updateToggle();
    });
    toggle.title = 'Optional sound and vibration';
    nav.lastElementChild.appendChild(toggle);
  }

  var proceed = document.getElementById('verify-proceed-btn');
  if (proceed) proceed.addEventListener('click', function () {
    unlockPending = gameState.currentRiddleIndex;
    setTimeout(function () { unlockPending = null; }, 10000);
  }, true);

  var riddleScreen = document.getElementById('screen-3');
  if (riddleScreen) new MutationObserver(function () {
    if (riddleScreen.classList.contains('hidden')) return;
    renderJourney();
    if (unlockPending === null || gameState.currentRiddleIndex <= unlockPending) return;
    unlockPending = null;
    var art = document.getElementById('riddle-artwork');
    if (!art) return;
    art.classList.remove('p27-unlocking');
    void art.offsetWidth;
    art.classList.add('p27-unlocking');
    setTimeout(function () { art.classList.remove('p27-unlocking'); }, 1100);
  }).observe(riddleScreen, { attributes: true, attributeFilter: ['class'] });

  var verifiedScreen = document.getElementById('screen-5');
  if (verifiedScreen) new MutationObserver(function () {
    if (verifiedScreen.classList.contains('hidden')) return;
    var seq = gameState.currentRiddleIndex + 1;
    if (gameState.riddleStates[seq] && gameState.riddleStates[seq].solved) playSuccess();
  }).observe(verifiedScreen, { attributes: true, attributeFilter: ['class'] });

  setInterval(function () {
    if (document.visibilityState === 'visible') renderJourney();
  }, 1500);
  renderJourney();
  window.P27Experience = { renderJourney: renderJourney };
})();
