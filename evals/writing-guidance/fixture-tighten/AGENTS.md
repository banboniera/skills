# Ledger service

Node billing service. Tests: `npm test`. Agent guidance lives in `.omp/`:

- `skill://db-snapshot` — before taking, restoring or pruning a snapshot.
- `skill://flaky-test` — when a test fails intermittently.
- `.omp/rules/billing-money.md` — fires on float math in `src/billing/`.
