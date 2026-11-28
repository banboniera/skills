import { joinTiles } from '../join-tiles';

export function catalogCover(tiles: readonly string[]) {
  return joinTiles(tiles);
}
