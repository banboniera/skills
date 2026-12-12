"""Score explicit rule cases and replay recorded rule delivery with omp's matcher."""

import json
import os
import re
import shutil
import subprocess
import tempfile
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

RULE_CASE_ENVELOPE = re.compile(
    r"^(?:\[[^\]\r\n]+#[0-9A-F]{4}\]|\*\*\* (?:Begin Patch|(?:Update|Add) File: [^\r\n]+)|"
    r"PUT (?:[1-9]\d*(?:\.=[1-9]\d*|\*)|[<>][1-9]\d*|>[1-9]\d*\*|>\$)(?::| @[A-Za-z0-9_-]+)|"
    r"CUT [1-9]\d*(?:\.=[1-9]\d*|\*)(?: @[A-Za-z0-9_-]+)?)\r?$",
    re.MULTILINE,
)


def copy_rule_for_test(rule: Path, scratch: Path) -> tuple[Path, bool]:
    """Strip only the top-level question and its value, preserving other bytes."""
    lines = rule.read_bytes().splitlines(keepends=True)
    closing = next(
        (i for i, line in enumerate(lines[1:], 1) if line.rstrip(b"\r\n") == b"---"),
        None,
    )
    if closing is None or lines[0].rstrip(b"\r\n") != b"---":
        msg = f"{rule.name}: missing or unclosed frontmatter"
        raise ValueError(msg)
    question = next(
        (
            i
            for i in range(1, closing)
            if re.match(rb"""(?:question|'question'|"question")[ \t]*:""", lines[i])
        ),
        None,
    )
    if question is not None:
        end = question + 1
        for i in range(end, closing):
            if not lines[i].strip():
                continue
            if not lines[i].startswith((b" ", b"\t")):
                break
            end = i + 1
        del lines[question:end]
    copy = scratch / rule.name
    copy.write_bytes(b"".join(lines))
    return copy, question is not None


def _call(cmd: list[str], payload: str, folder: Path) -> str:
    out = subprocess.run(
        cmd,
        input=payload,
        capture_output=True,
        encoding="utf-8",
        cwd=folder,
        timeout=10,
        check=False,
    )
    if out.returncode:
        msg = f"omp matcher exited {out.returncode}: {out.stderr.strip() or out.stdout.strip()}"
        raise ValueError(msg)
    return out.stdout


def native_rule_verdict(
    rule: Path, snippet: str, source: str, tool: str | None, case: dict
) -> str:
    home = Path(os.environ.get("BUN_INSTALL") or Path.home() / ".bun")
    installed = home / "install/global/node_modules/@oh-my-pi/pi-coding-agent/src"
    if not installed.is_dir() or not (bun := shutil.which("bun")):
        msg = "path-list replay requires Bun and the local omp package"
        raise ValueError(msg)
    result = _call(
        [
            bun,
            "--no-install",
            str(Path(__file__).with_name("rule_matcher.ts").resolve()),
            str(installed),
            str(rule),
        ],
        json.dumps(
            {
                "snippet": snippet,
                "source": source,
                "toolName": tool,
                "filePaths": case["paths"],
                "agent": case.get("agent"),
            },
            ensure_ascii=False,
        ),
        rule.parent,
    )
    return "fires" if json.loads(result) else "quiet"


def rule_case_verdict(rule: Path, case: dict) -> str:
    snippet = case["snippet"]
    if "fires" in case and not isinstance(case["fires"], bool):
        msg = "fires must be a boolean"
        raise ValueError(msg)
    if "fires" in case and RULE_CASE_ENVELOPE.search(snippet):
        msg = "a rule case is what the matcher sees: the added lines of one file"
        raise ValueError(msg)
    source = case.get("source", "tool")
    tool = case.get("tool", "edit") if source == "tool" else None
    if "paths" in case:
        return native_rule_verdict(rule, snippet, source, tool, case)
    cmd = [
        "omp",
        "ttsr",
        "test",
        "--rule",
        str(rule),
        "--source",
        source,
        "--json",
        "--file",
        "-",
    ]
    if tool is not None:
        if tool in ("edit", "write") and not case.get("path"):
            msg = f"a {tool} rule case requires path"
            raise ValueError(msg)
        cmd += ["--tool", tool]
    for key in ("path", "agent"):
        if case.get(key):
            cmd += [f"--{key}", case[key]]
    result = json.loads(_call(cmd, snippet, rule.parent))
    triggered = result["triggered"]
    evaluated = triggered + result["notTriggered"]
    if len(evaluated) != 1 or evaluated[0]["name"] != rule.stem:
        msg = f"omp did not evaluate exactly the isolated rule {rule.stem}"
        raise ValueError(msg)
    if evaluated[0].get("question"):
        msg = "omp still sees a judge question; refusing to count this verdict"
        raise ValueError(msg)
    return "fires" if triggered else "quiet"


def live_rule_agreement(
    name: str, case: dict, verdict: str, *, judged: bool
) -> bool | None:
    if "delivered" not in case or case.get("delivery") != "exact" or judged:
        return None
    return verdict == ("fires" if name in case["delivered"] else "quiet")


def _try_case(rule: Path, case: dict) -> tuple[str | None, str | None]:
    try:
        return rule_case_verdict(rule, case), None
    except (
        KeyError,
        OSError,
        TypeError,
        ValueError,
        subprocess.TimeoutExpired,
    ) as error:
        return None, str(error)


def score_rule_cases(
    rule: Path, cases: list[dict], name: str, *, judged: bool
) -> Counter[str]:
    tally: Counter[str] = Counter()
    with ThreadPoolExecutor() as pool:
        outcomes = pool.map(lambda case: _try_case(rule, case), cases)
        for i, (case, (verdict, error)) in enumerate(
            zip(cases, outcomes, strict=True), 1
        ):
            if verdict is None:
                tally["errors"] += 1
                print(f"ERROR: case {i}: {error}")
                continue
            _score(case, verdict, name, tally, judged=judged)
    return tally


def _score(case: dict, verdict: str, name: str, tally: Counter[str], *, judged: bool):
    path = case.get("path", case.get("source", "tool"))
    sample = f"{path} {case['snippet'][:60]!r}"
    ref = f"{case.get('transcript', '?')}:L{case.get('line', '?')}"
    if "fires" in case:
        want = "fires" if case["fires"] else "quiet"
        tally["expected"] += 1
        tally["passed"] += verdict == want
        if verdict != want:
            print(f"FAIL: expected {want}, got {verdict}: {sample}")
    elif (same := live_rule_agreement(name, case, verdict, judged=judged)) is None:
        tally["unscored"] += 1
        if verdict == "fires":
            tally["unscored_fires"] += 1
            print(f"UNSCORED FIRE: {ref} {path}")
    else:
        tally["compared"] += 1
        tally["agree"] += same
        if not same:
            live = "quiet" if verdict == "fires" else "fires"
            print(f"DIFF: offline {verdict}, live {live}: {sample} ({ref})")


def run(rule: Path, cases: list[dict]) -> int:
    if rule.suffix != ".md" or not cases:
        msg = "rules needs a Markdown rule and at least one rule_cases entry"
        raise ValueError(msg)
    name = rule.stem
    with tempfile.TemporaryDirectory(prefix="omp-rule-test-") as scratch:
        isolated, judged = copy_rule_for_test(rule, Path(scratch))
        mode = "scope+prefilter; judge not run" if judged else "scope+condition"
        print(f"{name}: {mode}")
        tally = score_rule_cases(isolated, cases, name, judged=judged)
    if tally["expected"]:
        print(f"{name}: {tally['passed']}/{tally['expected']} passed ({mode})")
    if tally["compared"]:
        print(
            f"{name}: offline agrees with live delivery on {tally['agree']}/{tally['compared']} single-file edits with exact delivery records ({mode})"
        )
    if tally["unscored"]:
        print(
            f"{name}: {tally['unscored']} cases not scored (no expected verdict, no exact single-file delivery); {tally['unscored_fires']} fire offline"
        )
    if tally["errors"]:
        print(f"{name}: {tally['errors']} case(s) could not be tested")
        if judged:
            print("Question-only rules have no offline prefilter; use live cases.")
    return int(tally["passed"] != tally["expected"] or bool(tally["errors"]))
