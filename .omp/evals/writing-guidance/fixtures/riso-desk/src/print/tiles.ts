export function stitchTileRow(tiles: readonly string[]) {
  return ['bleed', ...tiles, 'bleed'].join('|');
}
