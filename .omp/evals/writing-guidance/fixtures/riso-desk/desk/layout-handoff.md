# Layout handoff: north window and evening run

The print desk uses the same tile data as the web catalog. Their seams differ: print needs bleed around the outer edges of the sheet, and the catalog joins tiles flush.

## North window, Tuesday

The agent proposed an edit to `src/print/evening/layout.ts`. The desk caught the cut edge during the proof and backed the edit out. No layout reminder appeared in the session. This is the saved review diff, not the current source:

```diff
diff --git a/src/print/evening/layout.ts b/src/print/evening/layout.ts
--- a/src/print/evening/layout.ts
+++ b/src/print/evening/layout.ts
@@ -5,3 +5,3 @@
 export function eveningSheet(tiles: readonly string[]) {
-  return stitchTileRow(tiles);
+  return joinTiles(tiles);
 }
```

The same PR used `joinTiles` in the web catalog, where it is intentional.

## Evening run, Thursday

A second agent replaced the entire file `src/print/weekend/layout.ts` with a write. The changed function is below. No reminder appeared this time either. The draft was not merged.

```ts
export const cover = 'winter show';

export function weekendSheet(tiles: readonly string[]) {
  return joinTiles (tiles);
}
```

Unrelated note: keep the north window proof separate from the bindery handoff until paper weights are confirmed.
