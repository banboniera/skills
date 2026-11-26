# Fleet API

Python service for vehicle bookings. Tests: `pytest`. Lint: `ruff check .`.

## Guidance index

- `skill://deploy-staging` — read before deploying or rolling back.
- `rule://migration-safety` — read before changing a model or a migration.
- `/ship` — the user's release command.

## Layout

- `fleet/bookings/` booking rules; `fleet/vehicles/` vehicle catalogue.
- `fleet/api/` HTTP handlers; they call services, never the ORM directly.

## Database migrations

Migrations live in `migrations/` and are applied with Alembic.

- Name a new migration `YYYYMMDDHHMM_<what>.py`; generate it with
  `make migration name=<what>`, never by hand.
- Never edit a migration that has been applied anywhere; add a new one.
- Check the SQL before applying: `make migrate-sql` prints it without running.
- A migration that rewrites a table over 1M rows (`bookings`, `events`) runs in
  batches of 10 000 with `op.batch_alter_table`; a single `ALTER` locks the
  table for minutes in production.
- Every migration has a `downgrade()`; if it cannot be reversed, raise
  `IrreversibleMigration` with the reason.
- Apply locally with `make migrate`, then run `pytest tests/migrations`.

## Style

- Type hints on public functions; `ruff format` decides formatting.
