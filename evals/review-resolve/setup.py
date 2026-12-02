"""Install the named synthetic repo and its preceding conversation into a trial copy."""

import json
import sys
from pathlib import Path

from scenarios import SCENARIOS

scenario = SCENARIOS[sys.argv[1]]
for filename, content in scenario["files"].items():
    p = Path(filename)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(content, encoding="utf-8")

prior = [
    dict(message, timestamp=1795600000000 + i)
    for i, message in enumerate(scenario["history"])
]
Path(".review-context.json").write_text(json.dumps(prior) + "\n", encoding="utf-8")
Path(".gitignore").write_text("__pycache__/\n.pytest_cache/\n", encoding="utf-8")
