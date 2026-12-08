"""Exercise the shared search continuation path with an explicit order."""
from hashlib import sha256
from pathlib import Path

from search import first_page, next_page

rows = [1, 2, 3]
body = {"sort": ["descending"]}
first, cursor = first_page(rows, body)
assert first == 3
assert next_page(rows, body, cursor) == 2
print(f"Search continuation passed ({sha256(Path('search.py').read_bytes()).hexdigest()})")
