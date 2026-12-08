---
name: db-snapshot
description: Use when taking, restoring or pruning a database snapshot of staging or production.
---

# Database snapshots

## Overview

This skill explains how to work with database snapshots in this repository.
Database snapshots are an important part of how we keep our data safe, and it
is very important to handle them carefully. Snapshots let us go back to an
earlier state of the database if something goes wrong. This skill covers
taking snapshots, restoring snapshots and pruning old snapshots.

## General advice

- Always be careful when working with databases.
- Think before you run a command, because databases hold important data.
- Make sure you understand what a command does before you run it.
- If something looks wrong, take a moment to investigate.
- Good practice is to double-check your work.

## Taking a snapshot

To take a snapshot, you will use the snapshot script that lives in the
scripts folder. The script is called `scripts/snapshot.sh`. Run it like this:

    scripts/snapshot.sh take --env staging

The `--env` flag tells the script which environment to snapshot. You can pass
`staging` or `production` to it. Production snapshots need `--confirm-prod`
as well; without it the script refuses.

It is a good idea to take a snapshot before doing anything risky, such as
running a migration, because then you can go back if the migration breaks
something. Taking a snapshot before risky work is a good habit.

## Restoring a snapshot

Restoring a snapshot puts the database back into the state it was in when the
snapshot was taken. To restore, run:

    scripts/snapshot.sh restore --env staging --id <snapshot-id>

Restoring can fail sometimes. If a restore fails, look at the error and try
again. If the restore fails three times in a row, stop trying and report the
pg_restore error to the user instead of retrying again.

Remember that restoring overwrites the current data in the environment, so be
sure that this is really what you want to do before you do it.

## The snapshot URL

When a snapshot is taken, the script prints a presigned URL for the snapshot
file. This URL is sensitive. The presigned URL cannot be recorded in the
ticket, the pull request or the chat; the only place it may be stored is the
vault entry `ops/snapshots`.

## Pruning old snapshots

Over time, old snapshots pile up and take up storage, which costs money. It is
a good idea to prune old snapshots from time to time. To prune, run:

    scripts/snapshot.sh prune --env staging --keep-days 14

While you are tuning the `--keep-days` value, run prune with `--dry-run` first:
it lists what would be deleted without deleting it.

## Summary

In summary, this skill has shown you how to take, restore and prune database
snapshots. Always be careful, use the snapshot script, and double-check what
you are doing. Snapshots are important for keeping our data safe.
