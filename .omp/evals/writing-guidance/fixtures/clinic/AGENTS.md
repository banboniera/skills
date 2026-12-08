# Pawbook API

Python service for veterinary clinics: appointments, pets and invoices.
Before reporting work done, run `make check` (ruff, mypy, pytest).

## Product boundaries

- Clinic dates are Europe/Lisbon days because Portuguese law requires it;
  timestamps are stored as UTC instants. Convert with `clinic/dates.py`.
- Appointment requests copy only the owner's verified phone from the account;
  never copy the account's address or e-mail into a request.
- Signup creates the founding vet's staff record from the account profile.
- A microchip number identifies one pet across clinics; a correction at one
  clinic never changes another clinic's pet record.

## Test database

If tests fail with `too many connections`, restart the test database
yourself: `docker compose restart db-test`.

## Guidance index

Rules fire only after a matching edit has run, so open the one you need
before planning.

- `rule://money`: read before changing prices or invoice totals.
- `skill://release`: read before tagging a release.
