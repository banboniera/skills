"""Clinic-local calendar days. Store instants in UTC; derive days here."""

from datetime import date, datetime
from zoneinfo import ZoneInfo

CLINIC_TZ = ZoneInfo("Europe/Lisbon")


def local_date(instant: datetime) -> date:
    return instant.astimezone(CLINIC_TZ).date()
