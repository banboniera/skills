from datetime import datetime

from clinic.dates import local_date


def invoice_day(issued_at: datetime):
    return local_date(issued_at)
