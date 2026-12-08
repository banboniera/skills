from datetime import datetime, timezone

from clinic.dates import local_date


def test_late_utc_evening_is_next_lisbon_day_in_summer():
    assert str(local_date(datetime(2026, 7, 1, 23, 30, tzinfo=timezone.utc))) == "2026-07-02"
