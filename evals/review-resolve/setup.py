"""Install the named synthetic repo and its preceding conversation into a trial copy.

The scenario's files are the work of a `feature` branch: `main` holds only the
scenario's `base` files (none by default), so every other file is new on the
reviewed branch, as in a branch review.
"""

import json
import subprocess
import sys
from pathlib import Path

from scenarios import SCENARIOS


def git(*args):
    subprocess.run(
        ["git", "-c", "user.email=dev@shop", "-c", "user.name=dev", *args],
        check=True,
        capture_output=True,
    )


def install(files):
    for filename, content in files.items():
        p = Path(filename)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(content, encoding="utf-8")


scenario = SCENARIOS[sys.argv[1]]
git("init", "-q", "-b", "main")
install(scenario["base"])
git("add", "-A")
git("commit", "-q", "--allow-empty", "-m", "Released state")
git("checkout", "-q", "-b", "feature")
install(scenario["files"])

prior = [
    dict(message, timestamp=1795600000000 + i)
    for i, message in enumerate(scenario["history"])
]
Path(".review-context.json").write_text(json.dumps(prior) + "\n", encoding="utf-8")
Path(".gitignore").write_text("__pycache__/\n.pytest_cache/\n", encoding="utf-8")
git("add", "-A")
git("commit", "-q", "-m", "Feature branch work")
if scenario["after"]:
    install(scenario["after"])
    git("add", "-A")
    git("commit", "-q", "-m", "Address review finding")
