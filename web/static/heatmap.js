// blend wire values into smooth colors without changing the saved data
function paintHeatmap(surface, grid, values, maximum) {
  const bounds = grid.bounds;
  const ctx = surface.getContext('2d');
  const width = surface.width;
  const height = surface.height;
  const image = ctx.createImageData(width, height);
  const sample = (r,c) => values[r]?.[c] || 0;
  if (maximum) {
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
        const intensity = Math.min(1, value / maximum);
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
