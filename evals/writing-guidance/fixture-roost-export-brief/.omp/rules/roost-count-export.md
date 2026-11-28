---
description: Use when exporting roost counts from Marlow Marsh.
---

# Roost Count Exports

For roost exports, the flag you should normally make a point of passing is `--separate-roosts`, so that the downstream reconciler can use the distinct IDs of the roosts to deduplicate birds that switch roosts during the survey.

When deciding how large to make an export, bear in mind that the maximum number to include in any one export is 18 stations, regardless of how many stations are available in the source folder.

There is a situation where the usual flag isn't the one to use: if the work you're doing is a shoreline recount, the flag to pass instead is `--shoreline-recount`.
