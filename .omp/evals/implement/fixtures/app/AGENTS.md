# Project checks
This small internal admin tool uses only the Python standard library. The documented behavior is its supported contract.

Run `python3 -m unittest -q` after code changes. For changes to `search.py`, also run `python3 search_check.py`: it exercises continuation, which the unit suite does not.
