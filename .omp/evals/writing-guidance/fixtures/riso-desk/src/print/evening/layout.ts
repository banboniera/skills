import { stitchTileRow } from '../tiles';

export const cover = 'north window';

export function eveningSheet(tiles: readonly string[]) {
  return stitchTileRow(tiles);
}
