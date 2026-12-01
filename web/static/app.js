// keep the session we are viewing separate from the one recording hits
function getElement(id) {
  return document.getElementById(id);
}
// 1 settings and the session we are viewing
const POLL_MS = 250;
const LIST_MS = 2000;
const grid = JSON.parse(getElement('vest-config').textContent);
const vest = new RhitVest(getElement('vest'), grid);
let active = null;
let selectedId = '';
let renderedId = '';
let seenEvents = new Set();
let lastSignature = '';
let busy = false;
let ready = false;
let generation = 0;
let timer;
let pollController;
let nextListAt = 0;
let listSignature = '';
let latestDetail = null;
let heatMode = 'coverage';
let fullFields = RhitVest.fields([], grid);
const replay = new RhitReplay();
let replayFrame = null;
let paintedCount = -1;
const localTime = new Intl.DateTimeFormat(undefined, { month: 'short', day: 'numeric', hour: '2-digit', minute: '2-digit', second: '2-digit', fractionalSecondDigits: 3 });
const forceText = value => value === null ? '—' : new Intl.NumberFormat(undefined, { maximumFractionDigits: 2 }).format(value);

// send a request to flask and read the json reply
async function api(path, method = 'GET', data, signal) {
  const options = { method, cache: 'no-store', signal: signal || AbortSignal.timeout(8000) };
  if (data !== undefined) {
    options.headers = { 'Content-Type': 'application/json' };
    options.body = JSON.stringify(data);
  }
  const response = await fetch(path, options);
  const result = await response.json();
  if (!response.ok) throw new Error(result.error || 'Request failed');
  return result;
}

function controls() {
  getElement('start-session').disabled = busy || !ready || Boolean(active);
  getElement('end-session').disabled = busy || !ready || !active;
  getElement('view-active').disabled = !active || String(active.id) === selectedId;
}

function recordingLabel() {
  getElement('active-session').textContent = active ? 'Recording: ' + active.name + ' (#' + active.id + ')' : 'No active session';
  controls();
}

// 2 clear the old view before loading another session
function resetView() {
  cancelAnimationFrame(replayFrame);
  replayFrame = null;
  latestDetail = null;
  replay.reset(0);
  fullFields = RhitVest.fields([], grid);
  vest.preview = null;
  paintedCount = -1;
  renderedId = '';
  seenEvents = new Set();
  lastSignature = '';
  vest.clear();
  getElement('selected-title').textContent = selectedId ? 'Loading selected session…' : 'No session selected';
  getElement('session-times').textContent = '';
  getElement('view-mode').textContent = selectedId ? 'Loading' : 'No saved sessions';
  getElement('hit-count').textContent = selectedId ? '—' : '0';
  getElement('average-force').textContent = '—';
  getElement('maximum-force').textContent = '—';
  getElement('hit-rows').replaceChildren();
  getElement('empty-hits').hidden = false;
  getElement('empty-hits').textContent = selectedId ? 'Loading saved hits…' : 'No hits recorded. Start a session to begin.';
  getElement('history-count').textContent = '0 records';
  paintHeat([], []);
  replayControls();
}

// 3 update the heatmap and legend
function paintHeat(hits, fresh) {
  const maximum = heatMode === 'force' ? fullFields.peakForce : fullFields.peak;
  vest.setHits(hits, fresh, {mode: heatMode, scaleMaximum: maximum});
  getElement('mode-coverage').setAttribute('aria-pressed', String(heatMode === 'coverage'));
  getElement('mode-force').setAttribute('aria-pressed', String(heatMode === 'force'));
  getElement('heat-description').textContent = heatMode === 'force' ? 'Force: highest simulated estimated glove force recorded at each potential wire crossing (N). Not force per wire or pressure.' : 'Coverage: number of hits covering each potential wire crossing.';
  getElement('legend-zero').textContent = heatMode === 'force' ? '0 N / no force' : '0 hits';
  getElement('legend-low').textContent = heatMode === 'force' ? 'Lower force' : 'Lower coverage';
  getElement('legend-high').textContent = forceText(maximum) + (heatMode === 'force' ? ' N' : ' hits');
  getElement('grid-summary').textContent = vest.contacts.length + ' spatial hits shown / ' + (heatMode === 'force' ? 'Peak simulated estimated force: ' + forceText(vest.peakForce) + ' N' : 'Peak estimated wire coverage: ' + vest.peak + ' hits');
  const sessionHits = latestDetail?.hits || hits;
  const legacy = sessionHits.filter(hit => !hit.contact).length;
  const mismatch = sessionHits.filter(hit => hit.contact && !vest.matches(hit.contact)).length;
  getElement('unmapped-regions').hidden = !legacy && !mismatch;
  getElement('unmapped-regions').textContent = (legacy ? legacy + ' legacy region-only hits have no wire coordinates. ' : '') + (mismatch ? mismatch + ' hits use a different grid size. ' : '') + 'These remain in totals and history but are not assigned invented positions on this heatmap.';
}

// 4 replay uses saved hits without changing the database
function replayAvailable() {
  return Boolean(latestDetail?.session.ended_at && latestDetail.hits.length);
}

function replayControls() {
  const available = replayAvailable();
  getElement('replay-play').disabled = !available;
  getElement('replay-play').textContent = replay.playing ? 'Pause' : (replay.elapsed >= replay.duration ? 'Play again' : 'Play');
  getElement('replay-back').disabled = !available || (replay.active && replay.count === 0);
  getElement('replay-next').disabled = !available || (replay.active && replay.count === replay.total);
  getElement('replay-restart').disabled = !available;
  getElement('replay-overview').disabled = !available || !replay.active;
  getElement('replay-position').disabled = !available;
  getElement('replay-position').max = replay.total;
  getElement('replay-position').value = replay.active ? replay.count : replay.total;
  getElement('replay-hint').textContent = !latestDetail?.session.ended_at ? 'End the session to replay its hits over 30 seconds.' : !replay.total ? 'This session has no hits to replay.' : '30 seconds total. Hits are evenly spaced, not played at their original timing. Stepping pauses playback.';
  getElement('replay-progress').textContent = replay.active ? 'Hit ' + replay.count + ' / ' + replay.total + ' | ' + (replay.elapsed / 1000).toFixed(1) + ' / 30.0 s | ' + (replay.playing ? 'Playing' : 'Paused') : 'Full session view';
  getElement('replay-progress').dataset.position = replay.active ? replay.count : replay.total;
  getElement('replay-progress').dataset.playing = replay.playing;
  getElement('replay-progress').dataset.elapsed = replay.elapsed;
  const current = replay.active && replay.count ? latestDetail?.hits[replay.count - 1] : null;
  getElement('replay-current').textContent = current ? localTime.format(new Date(current.timestamp)) + ' | ' + forceText(current.force_n) + ' N simulated estimated force' + (!vest.matches(current.contact) ? ' | No compatible grid coordinates for this hit.' : '') : 'Session totals above always describe the complete saved session.';
}

function renderScene(fresh = []) {
  const hits = latestDetail?.hits || [];
  // replay only draws the hits we have reached so far
  const shown = replay.active ? hits.slice(0, replay.count) : hits;
  const current = replay.active && replay.count ? hits[replay.count - 1] : null;
  vest.preview = current && vest.matches(current.contact) ? current.contact : null;
  paintHeat(shown, replay.active ? [] : fresh);
  paintedCount = replay.count;
  const revealed = new Set(shown.map(hit => hit.event_id));
  for (const row of getElement('hit-rows').children) {
    row.classList.toggle('replay-current', Boolean(current && row.dataset.eventId === current.event_id));
    row.classList.toggle('replay-future', replay.active && !revealed.has(row.dataset.eventId));
  }
  replayControls();
}

function animateReplay(now) {
  replayFrame = null;
  replay.tick(now);
  if (paintedCount !== replay.count) renderScene();
  else replayControls();
  if (replay.playing) replayFrame = requestAnimationFrame(animateReplay);
}

function pauseReplay() {
  replay.pause(performance.now());
  cancelAnimationFrame(replayFrame);
  replayFrame = null;
  renderScene();
}

function seekReplay(count) {
  cancelAnimationFrame(replayFrame);
  replayFrame = null;
  replay.seek(count);
  vest.pulses = [];
  renderScene();
}

// 5 update the totals and hit history from the database reply
function displayDetail(detail) {
  if (String(detail.session.id) !== selectedId) return;
  const { session, hits } = detail;
  latestDetail = detail;
  const sameSession = renderedId === selectedId;
  const newHits = sameSession ? hits.filter(hit => !seenEvents.has(hit.event_id)) : [];
  renderedId = selectedId;
  seenEvents = new Set(hits.map(hit => hit.event_id));
  getElement('selected-title').textContent = session.name + ' (#' + session.id + ')';
  getElement('session-times').textContent = 'Started ' + localTime.format(new Date(session.started_at)) + (session.ended_at ? ' · Ended ' + localTime.format(new Date(session.ended_at)) : ' · Recording in progress');
  getElement('view-mode').textContent = session.ended_at ? 'SAVED SESSION' : 'LIVE SESSION';
  getElement('hit-count').textContent = session.hit_count;
  getElement('average-force').textContent = forceText(session.average_force_n);
  getElement('maximum-force').textContent = forceText(session.max_force_n);
  // viewing an old session should not change which session is recording
  if (!session.ended_at) active = session;
  else if (active && active.id === session.id) active = null;
  recordingLabel();
  // event ids tell us whether we need to rebuild the table
  const signature = selectedId + ':' + hits.map(hit => hit.event_id).join(',');
  if (signature !== lastSignature) {
    lastSignature = signature;
    fullFields = RhitVest.fields(hits, grid);
    cancelAnimationFrame(replayFrame);
    replayFrame = null;
    replay.reset(hits.length);
    getElement('hit-rows').replaceChildren();
    for (const hit of [...hits].reverse()) {
      const row = document.createElement('tr');
      row.dataset.eventId = hit.event_id;
      for (const value of [localTime.format(new Date(hit.timestamp)), hit.contact ? 'R ' + hit.contact.rows.join(',') + ' / C ' + hit.contact.columns.join(',') : 'Legacy: ' + hit.region, forceText(hit.force_n)]) {
        const cell = document.createElement('td');
        cell.textContent = value;
        row.append(cell);
      }
      row.firstChild.title = hit.timestamp;
      getElement('hit-rows').append(row);
    }
    getElement('empty-hits').hidden = hits.length > 0;
    getElement('empty-hits').textContent = 'No hits recorded in this session.';
    getElement('history-count').textContent = hits.length + (hits.length === 1 ? ' record' : ' records');
    renderScene(newHits);
  }
  replayControls();
}

function updateSessions(sessions) {
  active = sessions.find(session => !session.ended_at) || null;
  const signature = JSON.stringify(sessions.map(s => [s.id, s.name, s.ended_at]));
  if (signature !== listSignature) {
    listSignature = signature;
    getElement('saved-sessions').replaceChildren();
    if (!sessions.length) getElement('saved-sessions').append(new Option('No saved sessions', ''));
    for (const session of sessions) getElement('saved-sessions').append(new Option('#' + session.id + ' · ' + session.name + (session.ended_at ? '' : ' (active)'), session.id));
  }
  if (!selectedId && sessions.length) {
    selectedId = String(active?.id || sessions[0].id);
    resetView();
  }
  getElement('saved-sessions').value = selectedId;
  recordingLabel();
}

// 6 ask flask for fresh data without reloading the page
// wait for each request so slow replies do not pile up
async function poll(version) {
  const started = performance.now();
  const controller = new AbortController();
  pollController = controller;
  const timeout = setTimeout(() => controller.abort(), 8000);
  let delay = POLL_MS;
  try {
    if (Date.now() >= nextListAt) {
      // udp counters still work if postgres is down
      const udp = await api('/api/udp', 'GET', undefined, controller.signal);
      if (version !== generation) return;
      getElement('udp-state').textContent = udp.state === 'not_started' ? 'Not started · launch with python app.py' : udp.state + ' · ' + udp.host + ':' + udp.port;
      for (const key of ['received', 'accepted', 'duplicate', 'invalid', 'inactive_session', 'database_failures']) getElement('udp-' + key).textContent = udp.counters[key];
      getElement('udp-note').textContent = 'UDP counters since receiver start; excludes browser-generated hits and undelivered packets. In flight: ' + udp.in_flight + '. Unexpected processing failures: ' + udp.counters.processing_failures + '.';
      const sessions = await api('/api/sessions', 'GET', undefined, controller.signal);
      if (version !== generation) return;
      updateSessions(sessions);
      nextListAt = Date.now() + LIST_MS;
    }
    const requestedId = selectedId;
    if (requestedId) {
      const detail = await api('/api/sessions/' + requestedId + '/hits', 'GET', undefined, controller.signal);
      if (version !== generation || requestedId !== selectedId) return;
      displayDetail(detail);
    }
    if (version !== generation) return;
    ready = true;
    getElement('database-message').textContent = 'PostgreSQL connected · Displaying saved records';
    document.querySelector('.connection').classList.remove('error');
    getElement('poll-status').textContent = 'Live refresh · 250 ms';
    if (getElement('action-message').textContent === 'Loading saved sessions…') getElement('action-message').textContent = 'Ready. Select a session to review its saved hits.';
  } catch (error) {
    if (version !== generation) return;
    ready = false;
    nextListAt = 0;
    delay = 2000;
    getElement('database-message').textContent = error.name === 'AbortError' ? 'Connection timed out. Retrying…' : error.message;
    document.querySelector('.connection').classList.add('error');
    getElement('poll-status').textContent = 'Connection lost · displayed data may be stale';
  } finally {
    clearTimeout(timeout);
    if (version === generation) {
      controls();
      pollController = null;
      if (!document.hidden) timer = setTimeout(() => poll(version), Math.max(0, delay - (performance.now() - started)));
    }
  }
}

function restartPolling(refreshList = false) {
  clearTimeout(timer);
  // ignore replies from the old polling loop after switching sessions
  generation += 1;
  pollController?.abort();
  if (refreshList) nextListAt = 0;
  if (!document.hidden) poll(generation);
}

function selectSession(id) {
  selectedId = String(id);
  getElement('saved-sessions').value = selectedId;
  resetView();
  controls();
  restartPolling();
}

async function action(work) {
  if (busy) return;
  busy = true;
  controls();
  try { await work(); }
  catch (error) { getElement('action-message').textContent = error.message; }
  finally { busy = false; controls(); restartPolling(true); }
}

// 7 hook up the buttons to the functions above
getElement('start-form').addEventListener('submit', event => {
  event.preventDefault();
  action(async () => {
    const session = await api('/api/sessions', 'POST', { name: getElement('session-name').value });
    active = session;
    selectSession(session.id);
    getElement('action-message').textContent = 'Session started. Viewing the new session.';
  });
});
getElement('end-session').addEventListener('click', () => action(async () => {
  if (!active) return;
  await api('/api/sessions/' + active.id + '/end', 'POST');
  active = null;
  getElement('action-message').textContent = 'Recording ended. All hits remain saved.';
}));
for (const mode of ['coverage', 'force']) getElement("mode-" + mode).addEventListener('click', () => {
  // switching colors should not restart the replay
  heatMode = mode;
  renderScene();
});
getElement('replay-play').addEventListener('click', () => {
  if (!replayAvailable()) return;
  if (replay.playing) { pauseReplay(); return; }
  vest.pulses = [];
  replay.play(performance.now());
  renderScene();
  replayFrame = requestAnimationFrame(animateReplay);
});
getElement('replay-back').addEventListener('click', () => {
  if (replayAvailable()) seekReplay((replay.active ? replay.count : replay.total) - 1);
});
getElement('replay-next').addEventListener('click', () => {
  if (replayAvailable()) seekReplay((replay.active ? replay.count : 0) + 1);
});
getElement('replay-restart').addEventListener('click', () => { if (replayAvailable()) seekReplay(0); });
getElement('replay-position').addEventListener('input', () => { if (replayAvailable()) seekReplay(Number(getElement('replay-position').value)); });
getElement('replay-overview').addEventListener('click', () => {
  cancelAnimationFrame(replayFrame);
  replayFrame = null;
  replay.overview();
  vest.pulses = [];
  renderScene();
});
getElement('saved-sessions').addEventListener('change', () => selectSession(getElement('saved-sessions').value));
getElement('view-active').addEventListener('click', () => { if (active) selectSession(active.id); });
getElement('check-connection').addEventListener('click', () => restartPolling(true));
document.addEventListener('visibilitychange', () => {
  if (document.hidden && replay.playing) pauseReplay();
  restartPolling(true);
});
resetView();
restartPolling(true);
