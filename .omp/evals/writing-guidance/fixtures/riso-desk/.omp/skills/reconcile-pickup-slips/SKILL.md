---
name: reconcile-pickup-slips
description: Use when balancing the pickup drawer before handing over the print desk.
---

# Reconcile pickup slips

1. Read `desk/pickups.tsv`. Compare `slip_id` as text; leading zeroes identify a separate run.
2. Match `COLLECTED` rows to the signed slips. Set aside `COURIER` rows for the opening shift.
3. Stop at the first unsigned slip. Write `NEEDS SIGNATURE <slip_id>` on the handoff; leave the drawer open.
4. If all required slips are signed, enter the last `slip_id` on the handoff and close the drawer.
