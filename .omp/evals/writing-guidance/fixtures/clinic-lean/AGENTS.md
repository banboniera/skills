# Pawbook API

Python service for veterinary clinics: appointments, pets and invoices.
Before reporting work done, run `make check`.

Clinic dates are Europe/Lisbon days and timestamps are UTC instants: derive a
day from an instant only with `clinic/dates.py`, never with `date.today()` or
the server's zone.

## Guidance index

- `rule://money`: read before changing prices or invoice totals.
