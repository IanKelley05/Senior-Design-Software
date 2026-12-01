// both pages use this to draw the vest
// hits become grid values then colors then a picture on the canvas
class RhitVest {
  // 1 set up the canvas and load the vest outline
  constructor(canvas, grid) {
    this.canvas = canvas;
    this.grid = grid;
    this.ctx = canvas.getContext('2d');
    this.path = new Path2D(grid.outline);
    this.contacts = [];
    this.preview = null;
    this.pulses = [];
    this.frame = null;
    // build colors on a smaller canvas then stretch them when drawing
    this.surface = document.createElement('canvas');
    this.surface.width = grid.width / 2;
    this.surface.height = grid.height / 2;
    canvas.width = grid.width * 2;
    canvas.height = grid.height * 2;
    this.reduced = matchMedia('(prefers-reduced-motion: reduce)').matches;
    this.setHits([]);
  }

  // 2 turn a mouse click into a position on the vest
  point(event) {
    const rect = this.canvas.getBoundingClientRect();
    return { x: (event.clientX - rect.left) * this.grid.width / rect.width,
      y: (event.clientY - rect.top) * this.grid.height / rect.height };
  }

  // ignore clicks on the head or outside the vest
  contains(point) {
    const test = this.surface.getContext('2d');
    return test.isPointInPath(this.path, point.x, point.y);
  }

  // find the wires covered by the selected glove size
  footprint(point, size) {
    const grid = this.grid;
    const bounds = grid.bounds;
    const column = Math.min(grid.columns, Math.max(1, Math.floor((point.x - bounds.x) / bounds.width * grid.columns) + 1));
    const row = Math.min(grid.rows, Math.max(1, Math.floor((point.y - bounds.y) / bounds.height * grid.rows) + 1));
    const range = (center, length, maximum) => {
      // shift the footprint inward if it would run past the edge
      const start = Math.max(1, Math.min(maximum - length + 1, center - Math.floor((length - 1) / 2)));
      return Array.from({length}, (_, i) => start + i);
    };
    return {rows: range(row, size.rows, grid.rows), columns: range(column, size.columns, grid.columns)};
  }
  matches(contact) {
    return contact && contact.grid_rows === this.grid.rows && contact.grid_columns === this.grid.columns;
  }

  // 3 build tables for coverage and the strongest force
  static fields(hits, grid) {
    const mapped = hits.filter(hit => hit.contact && hit.contact.grid_rows === grid.rows && hit.contact.grid_columns === grid.columns);
    const counts = Array.from({length: grid.rows}, () => Array(grid.columns).fill(0));
    const forces = Array.from({length: grid.rows}, () => Array(grid.columns).fill(0));
    // row and column combinations estimate the area covered by the glove
    // a broad footprint still counts as one hit in the session totals
    for (const hit of mapped) {
      for (const row of hit.contact.rows) {
        for (const column of hit.contact.columns) {
          counts[row - 1][column - 1]++;
          const previousForce = forces[row - 1][column - 1];
          forces[row - 1][column - 1] = Math.max(previousForce, hit.force_n);
        }
      }
    }
    return {mapped, counts, forces, peak: Math.max(0, ...counts.flat()), peakForce: Math.max(0, ...forces.flat())};
  }

  // 4 choose the mode and queue the new hit flashes
  setHits(hits, fresh = [], options = {}) {
    const grid = this.grid;
    const fields = RhitVest.fields(hits, grid);
    this.mode = options.mode || this.mode || 'coverage';
    this.contacts = fields.mapped.map(hit => hit.contact);
    this.counts = fields.counts;
    this.forces = fields.forces;
    this.peak = fields.peak;
    this.peakForce = fields.peakForce;
    this.values = this.mode === 'force' ? this.forces : this.counts;
    // keep the full session scale during replay so colors stay consistent
    this.scaleMaximum = options.scaleMaximum ?? (this.mode === 'force' ? this.peakForce : this.peak);
    this.canvas.dataset.spatialHits = this.contacts.length;
    this.canvas.dataset.peakCoverage = this.peak;
    this.canvas.dataset.peakForce = this.peakForce;
    this.canvas.dataset.heatMode = this.mode;
    this.canvas.dataset.scaleMaximum = this.scaleMaximum;
    this.canvas.setAttribute('aria-label', this.contacts.length + ' spatial hits. ' + (this.mode === 'force' ? 'Peak simulated estimated force: ' + this.peakForce + ' N.' : 'Peak estimated wire coverage: ' + this.peak + ' hits.') + ' Faint lines show ' + grid.columns + ' columns and ' + grid.rows + ' rows.');
    this.buildHeat();
    for (const hit of fresh) {
      if (this.matches(hit.contact)) {
        this.pulses.push({contact: hit.contact, at: performance.now()});
      }
    }
    this.draw();
  }
  clear() {
    this.pulses = [];
    this.setHits([]);
  }

  // 5 turn grid values into colored pixels
  buildHeat() {
    const grid = this.grid;
    const bounds = grid.bounds;
    const ctx = this.surface.getContext('2d');
    const width = this.surface.width;
    const height = this.surface.height;
    const image = ctx.createImageData(width, height);
    const sample = (r,c) => this.values[r]?.[c] || 0;
    if (this.scaleMaximum) {
      for (let y = 0; y < height; y++) {
        for (let x = 0; x < width; x++) {
          // find the four wire crossings surrounding this pixel
          const gridX = (x * 2 - bounds.x) / bounds.width * grid.columns - 0.5;
          const gridY = (y * 2 - bounds.y) / bounds.height * grid.rows - 0.5;
          const column = Math.floor(gridX);
          const row = Math.floor(gridY);
          const across = gridX - column;
          const down = gridY - row;

          // blend nearby values so we do not get hard square edges
          const value =
            sample(row, column) * (1 - across) * (1 - down) +
            sample(row, column + 1) * across * (1 - down) +
            sample(row + 1, column) * (1 - across) * down +
            sample(row + 1, column + 1) * across * down;
          if (value <= 0) continue;

          // blue is low then yellow then red near the session maximum
          const intensity = Math.min(1, value / this.scaleMaximum);
          const colors = [[38, 139, 168], [255, 196, 98], [255, 91, 70]];
          const colorIndex = intensity < 0.5 ? 0 : 1;
          const blend = intensity < 0.5 ? intensity * 2 : (intensity - 0.5) * 2;

          // each pixel stores red green blue and transparency
          const offset = (y * width + x) * 4;
          for (let channel = 0; channel < 3; channel++) {
            image.data[offset + channel] = colors[colorIndex][channel] +
              blend * (colors[colorIndex + 1][channel] - colors[colorIndex][channel]);
          }
          image.data[offset + 3] = Math.min(1, intensity * 1.5) * 240;
        }
      }
    }
    ctx.putImageData(image,0,0);
  }

  // 6 outline the estimated contact area
  drawContact(ctx, contact, alpha=1) {
    const grid = this.grid;
    const bounds = grid.bounds;
    const left=bounds.x+(Math.min(...contact.columns)-1)*bounds.width/grid.columns;
    const top=bounds.y+(Math.min(...contact.rows)-1)*bounds.height/grid.rows;
    const width=(Math.max(...contact.columns)-Math.min(...contact.columns)+1)*bounds.width/grid.columns;
    const height=(Math.max(...contact.rows)-Math.min(...contact.rows)+1)*bounds.height/grid.rows;
    ctx.strokeStyle='rgba(255,255,255,'+alpha+')';
    ctx.lineWidth=2;
    ctx.beginPath();
    ctx.ellipse(left+width/2,top+height/2,width/2,height/2,0,0,Math.PI*2);
    ctx.stroke();
  }

  // 7 draw the dummy then the colors then the wires and hit outlines
  draw() {
    const ctx = this.ctx;
    const grid = this.grid;
    const bounds = grid.bounds;
    const now = performance.now();
    ctx.setTransform(2,0,0,2,0,0);
    ctx.clearRect(0,0,grid.width,grid.height);
    // draw the head and neck but only accept hits on the vest
    ctx.fillStyle='#293542';
    ctx.strokeStyle='#536479';
    ctx.lineWidth=1.2;
    ctx.beginPath();
    ctx.roundRect(161,64,38,48,10);
    ctx.fill();
    ctx.beginPath();
    ctx.ellipse(180,42,33,37,0,0,Math.PI*2);
    ctx.fill();
    ctx.stroke();
    ctx.fillStyle='#25313e';
    ctx.fill(this.path);
    // clipping keeps the colors and wires inside the vest
    ctx.save();
    ctx.clip(this.path);
    ctx.imageSmoothingEnabled=true;
    ctx.drawImage(this.surface,0,0,grid.width,grid.height);
    // draw the copper wires faintly over the heatmap
    ctx.strokeStyle='rgba(205,161,112,.22)';
    ctx.lineWidth=.8;
    for(let col=0;col<grid.columns;col++) {
      const x=bounds.x+(col+.5)*bounds.width/grid.columns;
      ctx.beginPath();
      ctx.moveTo(x,bounds.y);
      ctx.lineTo(x,bounds.y+bounds.height);
      ctx.stroke();
    }
    for(let row=0;row<grid.rows;row++) {
      const y=bounds.y+(row+.5)*bounds.height/grid.rows;
      ctx.beginPath();
      ctx.moveTo(bounds.x,y);
      ctx.lineTo(bounds.x+bounds.width,y);
      ctx.stroke();
    }
    if(this.preview) this.drawContact(ctx,this.preview,.9);
    // remove each new hit highlight after eight hundred milliseconds
    this.pulses=this.pulses.filter(p=>now-p.at<800);
    for (const pulse of this.pulses) {
      const alpha = this.reduced ? 1 : 1 - (now - pulse.at) / 800;
      this.drawContact(ctx, pulse.contact, alpha);
    }
    ctx.restore();
    ctx.strokeStyle='#8191a4';
    ctx.lineWidth=1.5;
    ctx.stroke(this.path);
    // only animate while a highlight is still fading
    if (this.pulses.length && !this.frame) {
      this.frame = requestAnimationFrame(() => {
        this.frame = null;
        this.draw();
      });
    }
  }
}
globalThis.RhitVest=RhitVest;


// 8 replay timing is separate from the drawing code
// spread all the hits across thirty seconds
// count tells us how many hits to show so far
class RhitReplay {
  constructor(total = 0) { this.reset(total); }
  reset(total) {
    this.total = total;
    this.duration = 30000;
    this.elapsed = 0;
    this.count = 0;
    this.active = false;
    this.playing = false;
    this.lastTime = null;
  }
  play(now) {
    if (!this.total || this.playing) return;
    if (this.elapsed >= this.duration) this.seek(0);
    this.active = true;
    this.playing = true;
    this.count = Math.max(1, this.count);
    this.lastTime = now;
  }

  // only add playing time so pauses do not skip ahead
  tick(now) {
    if (!this.playing) return;
    this.elapsed = Math.min(this.duration, this.elapsed + Math.max(0, now - this.lastTime));
    this.lastTime = now;
    // each hit gets an equal slice of the thirty second timeline
    this.count = Math.min(this.total, Math.floor(this.elapsed / this.duration * this.total) + 1);
    if (this.elapsed >= this.duration) {
      this.playing = false;
      this.lastTime = null;
    }
  }
  pause(now) {
    this.tick(now);
    this.playing = false;
    this.lastTime = null;
  }

  // stepping and dragging both pause on an exact hit
  seek(count) {
    this.active = true;
    this.playing = false;
    this.lastTime = null;
    this.count = Math.max(0, Math.min(this.total, Math.trunc(count)));
    this.elapsed = this.total ? Math.max(0, this.count - 1) / this.total * this.duration : 0;
  }
  step(direction) {
    const count = this.active ? this.count : (direction < 0 ? this.total : 0);
    this.seek(count + direction);
  }
  overview() { this.reset(this.total); }
}
globalThis.RhitReplay = RhitReplay;
