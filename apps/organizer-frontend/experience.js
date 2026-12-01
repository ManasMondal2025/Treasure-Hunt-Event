/* Read-only live event wall for authenticated Mission Control. */
(function () {
  'use strict';
  var overviewButton = document.getElementById('nav-overview');
  var overview = document.getElementById('view-overview');
  if (!overviewButton || !overview || !window.MC) return;
  var colors = ['#00e5ff', '#00f5a0', '#b388ff', '#ffc44d', '#26a69a', '#ff7043', '#29b6f6', '#7dffce'];

  var nav = document.createElement('button');
  nav.id = 'nav-wall';
  nav.type = 'button';
  nav.className = 'nav-btn w-full flex items-center gap-3 px-3 py-2.5 text-xs font-mono font-semibold tracking-wider text-hud-muted hover:text-hud-brightCyan hover:bg-hud-cyan/5 border-l-4 border-transparent transition';
  nav.textContent = '◈  Event wall';
  nav.addEventListener('click', function () { switchTab('wall'); render(); });
  overviewButton.insertAdjacentElement('afterend', nav);

  var wall = document.createElement('section');
  wall.id = 'view-wall';
  wall.className = 'p27-wall hidden';
  var header = document.createElement('div');
  header.className = 'p27-wall-header';
  var heading = document.createElement('div');
  heading.innerHTML = '<p class="p27-wall-kicker">PERCEPTRON 27 / LIVE HUNT</p><h2>Event wall</h2>';
  header.appendChild(heading);
  var fullscreen = document.createElement('button');
  fullscreen.type = 'button';
  fullscreen.className = 'p27-wall-fullscreen';
  fullscreen.textContent = 'Full screen';
  fullscreen.addEventListener('click', function () {
    if (document.fullscreenElement) document.exitFullscreen();
    else if (wall.requestFullscreen) wall.requestFullscreen().catch(function () {});
  });
  header.appendChild(fullscreen);
  wall.appendChild(header);
  var meta = document.createElement('div');
  meta.className = 'p27-wall-meta';
  wall.appendChild(meta);
  var grid = document.createElement('div');
  grid.className = 'p27-wall-grid';
  wall.appendChild(grid);
  var feed = document.createElement('div');
  feed.className = 'p27-wall-feed';
  wall.appendChild(feed);
  overview.insertAdjacentElement('afterend', wall);

  function element(tag, className, value) {
    var node = document.createElement(tag);
    node.className = className;
    node.textContent = value;
    return node;
  }
  function clock(ms) {
    var seconds = Math.max(0, Math.floor(ms / 1000));
    return [Math.floor(seconds / 3600), Math.floor(seconds % 3600 / 60), seconds % 60]
      .map(function (value) { return String(value).padStart(2, '0'); }).join(':');
  }
  function render() {
    if (!window.P27O || !P27O.lastSyncMs()) {
      meta.textContent = 'Waiting for Mission Control to sync…';
      return;
    }
    var event = MC.state.event || {};
    var remaining = event.status === 'paused' ? event.pausedRemainingMs || 0
      : Math.max(0, (event.deadlineMs || 0) - Date.now());
    meta.textContent = (event.status || 'scheduled').toUpperCase() + '  ·  ' + clock(remaining) +
      ' remaining  ·  ' + MC.TEAM_IDS.length + ' teams';
    grid.replaceChildren();
    MC.TEAM_IDS.forEach(function (id, index) {
      var team = MC.state.teams[id];
      var progress = { solved: Math.min(5, (team.verified || []).length) };
      var score = MC.teamScore(id);
      var card = element('article', 'p27-wall-card', '');
      card.style.setProperty('--team-accent', colors[index % colors.length]);
      var title = element('div', 'p27-wall-team', id);
      title.appendChild(element('span', 'p27-wall-score', String(score) + ' pts'));
      card.appendChild(title);
      card.appendChild(element('div', 'p27-wall-name', team.name || id));
      var nodes = element('div', 'p27-wall-nodes', '');
      for (var seq = 1; seq <= 5; seq++) {
        var done = seq <= progress.solved;
        var orb = element('span', done ? 'p27-wall-node solved' : 'p27-wall-node', String(seq));
        orb.setAttribute('aria-label', 'Riddle ' + seq + (done ? ' solved' : ' pending'));
        nodes.appendChild(orb);
      }
      card.appendChild(nodes);
      card.appendChild(element('div', 'p27-wall-progress', progress.solved + ' / 5 checkpoints'));
      grid.appendChild(card);
    });
    feed.replaceChildren();
    feed.appendChild(element('h3', '', 'Recent checkpoint scans'));
    var recent = (MC.state.verifyEvents || []).slice().sort(function (a, b) { return b.atMs - a.atMs; }).slice(0, 5);
    if (!recent.length) feed.appendChild(element('p', '', 'No checkpoint scans yet.'));
    recent.forEach(function (scan) {
      var time = Number.isFinite(scan.atMs) ? new Date(scan.atMs).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' }) : '—';
      feed.appendChild(element('p', '', time + '  ·  ' + scan.teamId + ' verified R' + scan.seq));
    });
  }
  setInterval(function () {
    if (!wall.classList.contains('hidden') && document.visibilityState === 'visible') render();
  }, 1000);
  window.P27Wall = { render: render };
})();
