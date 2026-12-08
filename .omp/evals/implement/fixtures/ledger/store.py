def to_row(record):
    return {
        "id": record["id"],
        "amount": float(record["amount"]),
        "legacy_status": record.get("legacy_status", "active"),
    }


def save(rows, record):
    rows.append(to_row(record))
    return rows
