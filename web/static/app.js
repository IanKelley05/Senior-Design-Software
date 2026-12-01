// this file handles sessions and polling while SessionView draws the page
const POLL_MS = 250;
const LIST_MS = 2000;
const view = new SessionView(JSON.parse(getElement('vest-config').textContent));
let active = null;
let selectedId = '';
let busy = false;
let ready = false;
let generation = 0;
let timer;
let pollController;
let nextListAt = 0;
let listSignature = '';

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
    view.clear(Boolean(selectedId));
  }
  getElement('saved-sessions').value = selectedId;
  recordingLabel();
}

// ask flask for fresh data without reloading the page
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
      const sessions = await api('/api/sessions', 'GET', undefined, controller.signal);
      if (version !== generation) return;
      updateSessions(sessions);
      nextListAt = Date.now() + LIST_MS;
    }
    const requestedId = selectedId;
    if (requestedId) {
      const detail = await api('/api/sessions/' + requestedId + '/hits', 'GET', undefined, controller.signal);
      if (version !== generation || requestedId !== selectedId) return;
      // an old session view must never become the recording target
      if (!detail.session.ended_at) active = detail.session;
      else if (active?.id === detail.session.id) active = null;
      recordingLabel();
      view.show(detail);
    }
    if (version !== generation) return;
    ready = true;
    getElement('database-message').textContent = '';
    getElement('database-message').removeAttribute('title');
    document.querySelector('.connection').classList.remove('error');
  } catch (error) {
    if (version !== generation) return;
    ready = false;
    nextListAt = 0;
    delay = 2000;
    getElement('database-message').textContent = 'Connection unavailable';
    document.querySelector('.connection').classList.add('error');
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
  view.clear(Boolean(selectedId));
  controls();
  restartPolling();
}

async function action(work) {
  if (busy) return;
  busy = true;
  getElement('action-message').textContent = '';
  controls();
  try { await work(); }
  catch (error) { getElement('action-message').textContent = error instanceof TypeError ? 'Could not connect' : error.message; }
  finally { busy = false; controls(); restartPolling(true); }
}

// hook up the buttons to the functions above
getElement('start-form').addEventListener('submit', event => {
  event.preventDefault();
  action(async () => {
    const session = await api('/api/sessions', 'POST', { name: getElement('session-name').value });
    active = session;
    selectSession(session.id);
  });
});
getElement('end-session').addEventListener('click', () => action(async () => {
  if (!active) return;
  await api('/api/sessions/' + active.id + '/end', 'POST');
  active = null;
}));
getElement('saved-sessions').addEventListener('change', () => selectSession(getElement('saved-sessions').value));
getElement('view-active').addEventListener('click', () => { if (active) selectSession(active.id); });
getElement('check-connection').addEventListener('click', () => restartPolling(true));
document.addEventListener('visibilitychange', () => {
  if (document.hidden && view.replay.playing) view.pause();
  restartPolling(true);
});
restartPolling(true);
