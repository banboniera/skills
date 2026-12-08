---
name: test-db
description: Use when tests fail to connect to db-test or report too many connections.
---

1. `docker compose ps db-test` shows whether it runs.
2. Not running: `docker compose up -d --wait db-test`.
3. `too many connections`: list stray sessions with
   `docker compose exec db-test psql -U postgres -c 'select pid, application_name from pg_stat_activity'`.
   If a restart is needed, ask the user first, then
   `docker compose restart db-test`.
