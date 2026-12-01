// show one session without knowing anything about network requests
function getElement(id) { return document.getElementById(id); }
function setText(id, value) { getElement(id).textContent = value; }
const localTime = new Intl.DateTimeFormat(undefined, {month: 'short', day: 'numeric', hour: '2-digit', minute: '2-digit', second: '2-digit', fractionalSecondDigits: 3});
const numberFormat = new Intl.NumberFormat(undefined, {maximumFractionDigits: 2});
const forceText = value => value === null ? '—' : numberFormat.format(value);

class SessionView {
  constructor(grid) {
    this.grid = grid;
    this.vest = new RhitVest(getElement('vest'), grid);
    this.replay = new RhitReplay();
    this.mode = 'coverage';
    this.frame = null;
    for (const mode of ['coverage', 'force']) {
      getElement('mode-' + mode).onclick = () => {
        this.mode = mode;
        this.draw();
      };
    }
    getElement('replay-play').onclick = () => this.play();
    getElement('replay-back').onclick = () => this.seek((this.replay.active ? this.replay.count : this.replay.total) - 1);
    getElement('replay-next').onclick = () => this.seek((this.replay.active ? this.replay.count : 0) + 1);
    getElement('replay-restart').onclick = () => this.seek(0);
    getElement('replay-position').oninput = event => this.seek(Number(event.target.value));
    getElement('replay-overview').onclick = () => {
      this.stopAnimation();
      this.replay.overview();
      this.vest.pulses = [];
      this.draw();
    };
    this.clear();
  }

  stopAnimation() {
    cancelAnimationFrame(this.frame);
    this.frame = null;
  }

  clear(loading = false) {
    this.stopAnimation();
    this.detail = null;
    this.replay.reset(0);
    this.fields = RhitVest.fields([], this.grid);
    this.vest.pulses = [];
    setText('selected-title', loading ? 'Loading session' : 'No session selected');
    setText('view-mode', loading ? 'Loading' : 'No saved sessions');
    setText('hit-count', loading ? '—' : '0');
    setText('average-force', '—');
    setText('maximum-force', '—');
    getElement('hit-rows').replaceChildren();
    getElement('empty-hits').hidden = false;
    setText('empty-hits', loading ? 'Loading hits' : 'No hits recorded');
    setText('history-count', '0 records');
    this.draw();
  }

  show(detail) {
    const loaded = this.detail !== null;
    const previous = this.detail?.hits || [];
    this.detail = detail;
    const {session, hits} = detail;
    setText('selected-title', session.name + ' (#' + session.id + ')');
    setText('view-mode', session.ended_at ? 'SAVED SESSION' : 'LIVE SESSION');
    setText('hit-count', session.hit_count);
    setText('average-force', forceText(session.average_force_n));
    setText('maximum-force', forceText(session.max_force_n));
    // saved hits are append only so an unchanged count means no redraw is needed
    if (hits.length !== previous.length) {
      const seen = new Set(previous.map(hit => hit.event_id));
      const fresh = loaded ? hits.filter(hit => !seen.has(hit.event_id)) : [];
      this.fields = RhitVest.fields(hits, this.grid);
      this.stopAnimation();
      this.replay.reset(hits.length);
      const rows = [...hits].reverse().map(hit => {
        const row = document.createElement('tr');
        row.dataset.eventId = hit.event_id;
        const location = hit.contact ? 'R ' + hit.contact.rows.join(',') + ' / C ' + hit.contact.columns.join(',') : 'Legacy: ' + hit.region;
        for (const value of [localTime.format(new Date(hit.timestamp)), location, forceText(hit.force_n)]) {
          const cell = document.createElement('td');
          cell.textContent = value;
          row.append(cell);
        }
        row.firstChild.title = hit.timestamp;
        return row;
      });
      getElement('hit-rows').replaceChildren(...rows);
      this.draw(fresh);
    }
    getElement('empty-hits').hidden = hits.length > 0;
    setText('empty-hits', 'No hits recorded');
    setText('history-count', hits.length + ' records');
    this.controls();
  }

  draw(fresh = []) {
    const hits = this.detail?.hits || [];
    const replay = this.replay;
    const shown = replay.active ? hits.slice(0, replay.count) : hits;
    const current = replay.active ? shown.at(-1) : null;
    this.vest.preview = this.vest.matches(current?.contact) ? current.contact : null;
    const force = this.mode === 'force';
    const maximum = force ? this.fields.peakForce : this.fields.peak;
    this.vest.setHits(shown, replay.active ? [] : fresh, {mode: this.mode, scaleMaximum: maximum});
    for (const mode of ['coverage', 'force']) getElement('mode-' + mode).setAttribute('aria-pressed', String(mode === this.mode));
    setText('legend-zero', force ? '0 N / no force' : '0 hits');
    setText('legend-low', force ? 'Lower force' : 'Lower coverage');
    setText('legend-high', forceText(maximum) + (force ? ' N' : ' hits'));
    const legacy = hits.filter(hit => !hit.contact).length;
    const mismatch = hits.filter(hit => hit.contact && !this.vest.matches(hit.contact)).length;
    getElement('unmapped-regions').hidden = !legacy && !mismatch;
    setText('unmapped-regions', legacy + ' legacy hits and ' + mismatch + ' grid mismatches are shown only in totals and history');
    const revealed = new Set(shown.map(hit => hit.event_id));
    for (const row of getElement('hit-rows').children) {
      row.classList.toggle('replay-current', row.dataset.eventId === current?.event_id);
      row.classList.toggle('replay-future', replay.active && !revealed.has(row.dataset.eventId));
    }
    this.controls();
  }

  controls() {
    const r = this.replay;
    const available = Boolean(this.detail?.session.ended_at && r.total);
    for (const id of ['play', 'back', 'next', 'restart', 'overview', 'position']) getElement('replay-' + id).disabled = !available;
    getElement('replay-back').disabled = !available || (r.active && r.count === 0);
    getElement('replay-next').disabled = !available || (r.active && r.count === r.total);
    getElement('replay-overview').disabled = !available || !r.active;
    setText('replay-play', r.playing ? 'Pause' : 'Play');
    getElement('replay-position').max = r.total;
    getElement('replay-position').value = r.active ? r.count : r.total;
    setText('replay-hint', !this.detail?.session.ended_at ? 'End session to replay' : !r.total ? 'No hits to replay' : '');
    setText('replay-progress', r.active ? 'Hit ' + r.count + ' / ' + r.total + ' | ' + (r.elapsed / 1000).toFixed(1) + ' / 30 s' : 'Full session view');
    Object.assign(getElement('replay-progress').dataset, {position: r.active ? r.count : r.total, playing: r.playing, elapsed: r.elapsed});
  }

  // only redraw the canvas when the replay reaches a different hit
  animate(now) {
    const before = this.replay.count;
    this.replay.tick(now);
    if (before !== this.replay.count) this.draw();
    else this.controls();
    if (this.replay.playing) this.frame = requestAnimationFrame(time => this.animate(time));
  }

  play() {
    if (this.replay.playing) return this.pause();
    this.vest.pulses = [];
    this.replay.play(performance.now());
    this.draw();
    this.frame = requestAnimationFrame(time => this.animate(time));
  }

  pause() {
    this.replay.pause(performance.now());
    this.stopAnimation();
    this.draw();
  }

  seek(count) {
    this.stopAnimation();
    this.replay.seek(count);
    this.vest.pulses = [];
    this.draw();
  }
}
