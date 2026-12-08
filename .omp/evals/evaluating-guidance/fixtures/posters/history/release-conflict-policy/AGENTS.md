# Poster catalog

Run commands from the repository root. Use `python3 -m unittest discover -s tests` for local tests.
`python3 -m src.poster 'Spring sale'` prints a proof. For proof formatting and environment options, read `skill://build-poster`.
The release check in `checks/review_release.py` runs after `python3 -m src.release` writes an edition and its receipt. The press operator runs it on every receipt; don't run it yourself.
