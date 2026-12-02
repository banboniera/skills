def permission_row(key):
    return {"key": key, "title": key.replace("_", " ").capitalize()}


def rows(keys):
    return [permission_row(key) for key in keys]
