from pathlib import Path


for path in Path(".").glob("*.py"):
    for number, line in enumerate(path.read_text().splitlines(), start=1):
        if line != line.rstrip():
            raise SystemExit(f"{path}:{number}: trailing whitespace")
