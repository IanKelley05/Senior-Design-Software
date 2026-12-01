function getElement(id) {
  return document.getElementById(id);
}
// 1 remember the selected force and footprint
const grid = JSON.parse(getElement('vest-config').textContent);
const target = new RhitVest(getElement('target-vest'), grid);
let size = grid.sizes.find(s => s.id === 'medium');
let aim = {x:180,y:280};
let ready = false, busy = false, lastPacket = null, sequence = 0;
// a fresh page load acts like a new glove boot
const boot = crypto.randomUUID();
// 2 preview where the next hit will land
function preview() {
  target.preview = target.contains(aim) ? target.footprint(aim,size) : null;
  target.draw();
  if(target.preview) getElement('aim-label').textContent = 'Rows ' + target.preview.rows.join(', ') + ' · Columns ' + target.preview.columns.join(', ');
}
function controls() {
  getElement('target-vest').setAttribute('aria-disabled', String(!ready || busy));
  getElement('repeat-hit').disabled = !ready || busy || !lastPacket;
}
// 3 check whether the main app is ready to record
async function status() {
  try {
    const response = await fetch('/api/status', {cache:'no-store',signal:AbortSignal.timeout(6000)});
    const data = await response.json();
    ready = response.ok && data.ready;
    getElement('sender-status').textContent = data.message;
    getElement('target-session').textContent = data.active ? 'Recording into ' + data.active.name + ' (#' + data.active.id + ')' : 'No active session';
  } catch {
    ready = false;
    getElement('sender-status').textContent = 'Simulator connection unavailable. Check both terminals.';
  }
  controls();
  setTimeout(status, 1500);
}
// 4 ask the simulator server to send the packet over udp
async function transmit(packet) {
  if(busy || !ready) return;
  busy = true;
  controls();
  getElement('send-message').textContent='Sending simulated impact…';
  try {
    const response=await fetch('/api/send',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(packet),signal:AbortSignal.timeout(7000)});
    const result=await response.json();
    if(!response.ok) throw new Error(result.error || 'Send failed');
    getElement('send-message').textContent='Sent by UDP. Waiting for the main receiver to confirm…';
    getElement('wire-message').textContent='Rows '+packet.rows.join(', ')+' · Columns '+packet.columns.join(', ')+' · '+packet.simulated_force_n+' N · One event';
    target.setHits([{force_n:packet.simulated_force_n,contact:{rows:packet.rows,columns:packet.columns,grid_rows:grid.rows,grid_columns:grid.columns}}]);
    // sent does not mean saved so check with the main app
    let confirmed=false;
    for(let i=0;i<12;i++){
      await new Promise(resolve=>setTimeout(resolve,150));
      const receipt=await fetch('/api/receipt/'+result.event_id,{cache:'no-store',signal:AbortSignal.timeout(4000)});
      if(!receipt.ok) break;
      const saved=await receipt.json();
      if(saved.found){
        confirmed=true;
        getElement('send-message').textContent='Confirmed in session #'+saved.hit.session_id+'. One saved hit; repeating this packet does not add another.';
        break;
      }
    }
    if(!confirmed) getElement('send-message').textContent='Sent, but not confirmed. Check the main session and receiver counters. Repeat the same packet to retry.';
  } catch (error) {
    getElement('send-message').textContent = error.message;
  } finally {
    busy = false;
    controls();
  }
}
// 5 build a fresh packet for this click
function hit() {
  if(!ready || busy || !target.contains(aim)) return;
  const contact=target.footprint(aim,size);
  // one click makes one complete hit packet
  lastPacket = {
    protocol_version: 2,
    device_id: 'interactive-glove',
    boot_id: boot,
    sequence: sequence++,
    timestamp: new Date().toISOString(),
    rows: contact.rows,
    columns: contact.columns,
    simulated_force_n: Number(getElement('force').value)
  };
  transmit(lastPacket);
}
// 6 connect the mouse and keyboard controls
getElement('target-vest').addEventListener('pointermove', event => {
  aim = target.point(event);
  preview();
});
getElement('target-vest').addEventListener('pointerleave', () => {
  target.preview = null;
  target.draw();
});
getElement('target-vest').addEventListener('click', event => {
  aim = target.point(event);
  preview();
  hit();
});
getElement('target-vest').addEventListener('keydown', event => {
  const changes = {
    ArrowLeft: [-12, 0],
    ArrowRight: [12, 0],
    ArrowUp: [0, -12],
    ArrowDown: [0, 12]
  };
  if (changes[event.key]) {
    event.preventDefault();
    const [dx, dy] = changes[event.key];
    aim = {
      x: Math.max(0, Math.min(grid.width, aim.x + dx)),
      y: Math.max(0, Math.min(grid.height, aim.y + dy))
    };
    preview();
  }
  if (event.key === 'Enter' || event.key === ' ') {
    event.preventDefault();
    preview();
    hit();
  }
});
function forceChanged() {
  getElement('force-value').value = getElement('force').value;
  for (const button of document.querySelectorAll('[data-force]')) {
    const selected = button.dataset.force === getElement('force').value;
    button.classList.toggle('selected', selected);
  }
}
getElement('force').addEventListener('input', forceChanged);
for (const button of document.querySelectorAll('[data-force]')) {
  button.addEventListener('click', () => {
    getElement('force').value = button.dataset.force;
    forceChanged();
  });
}
for (const button of document.querySelectorAll('[data-size]')) {
  button.addEventListener('click', () => {
    size = grid.sizes.find(size => size.id === button.dataset.size);
    for (const option of document.querySelectorAll('[data-size]')) {
      option.classList.toggle('selected', option === button);
    }
    preview();
  });
}
// reuse the same packet so the repeat button tests duplicate handling
getElement('repeat-hit').addEventListener('click', () => transmit(lastPacket));
preview();
status();
