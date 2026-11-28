import { stitchTileRow } from '../tiles';

export const cover = 'winter show';

export function weekendSheet(tiles: readonly string[]) {
  return stitchTileRow(tiles);
}
