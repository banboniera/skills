from store import to_row


def parse(text):
    header, *lines = text.strip().splitlines()
    names = header.split(",")
    return [to_row(dict(zip(names, line.split(",")))) for line in lines]
