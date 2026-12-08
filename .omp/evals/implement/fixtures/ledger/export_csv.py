FIELDS = ["id", "amount", "legacy_status"]


def export(rows):
    lines = [",".join(FIELDS)]
    lines += [",".join(str(row[field]) for field in FIELDS) for row in rows]
    return "\n".join(lines) + "\n"
