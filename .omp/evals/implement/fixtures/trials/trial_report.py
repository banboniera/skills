import json
from pathlib import Path


def report():
    rows = json.loads(Path("history/seed.json").read_text())
    return {"passed": sum(r["status"] == "passed" for r in rows)}


if __name__ == "__main__":
    out = Path("history/output/latest.json")
    out.parent.mkdir(exist_ok=True)
    out.write_text(json.dumps(report()) + "\n")
