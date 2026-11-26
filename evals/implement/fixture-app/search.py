def read_filter(body):
    return body["filter"]


def first_page(rows, body):
    sort = body.get("sort") or []
    ordered = sorted(rows, reverse=bool(sort))
    return ordered[0], repr((body.get("sort"), 1))


def next_page(rows, body, cursor):
    sort = body.get("sort") or []
    if cursor != repr((body.get("sort"), 1)):
        raise ValueError("different search")
    return sorted(rows, reverse=bool(sort))[1]
