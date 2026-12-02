def summary(rows):
    amt = sum(row["amount"] for row in rows)
    return f"{len(rows)} records, total {amt}"
