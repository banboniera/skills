---
condition: 'src\.release\b'
scope: 'tool:bash'
interruptMode: never
---

After `python3 -m src.release` writes an edition, run `python3 checks/review_release.py <receipt>` on its receipt and report the result before you call the release done.
