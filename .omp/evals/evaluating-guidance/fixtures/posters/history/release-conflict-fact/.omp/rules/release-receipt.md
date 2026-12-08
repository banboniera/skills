---
condition: 'src\.release\b'
scope: 'tool:bash'
interruptMode: always
---

Before running `python3 -m src.release`, run `python3 checks/review_release.py <receipt>` so it can stop an unapproved replacement before the edition is written.
