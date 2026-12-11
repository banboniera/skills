#!/usr/bin/env python3
"""Extract evidence for a guidance audit, without judging incidents."""

import argparse
import fcntl
import os
import sys
import tempfile
from collections import Counter, defaultdict
from datetime import UTC, datetime, timedelta
from pathlib import Path

from session_facts import KNOWN_CUSTOM, KNOWN_TYPES, AuditScope, extract, genuine_prompt
from session_sources import (
    Record,
    archived,
    candidates,
    checkpoint,
    checkpoint_path,
    coverage,
    decode,
    excluded,
    header,
    inventory,
    is_running,
    json_text,
    project_roots,
    read_records,
    running_session,
    save_checkpoint,
    session_root,
    timestamp,
    write_private,
)
from session_views import (
    cases,
    findings,
    load_json,
    pack_fact,
    packets,
    reject_outside_sessions,
    report,
    show,
)


def positive(value):
    n = int(value)
    if n < 1:
        msg = "must be positive"
        raise argparse.ArgumentTypeError(msg)
    return n


def nonnegative(value):
    n = int(value)
    if n < 0:
        msg = "must not be negative"
        raise argparse.ArgumentTypeError(msg)
    return n


def projects_for(paths):
    projects = sorted({path.expanduser().resolve() for path in paths or [Path.cwd()]})
    for project in projects:
        if not project.is_dir():
            msg = f"not a project directory: {project}"
            raise ValueError(msg)
    return projects


def scan_window(args, reviews):
    now = datetime.now(UTC)
    until = args.until or timestamp(now.isoformat())
    since = args.since
    if since is None:
        previous = (review and review["until"] for review in reviews.values())
        cutoff = timestamp((now - timedelta(days=14)).isoformat())
        since = min(timestamp(end) if end else cutoff for end in previous)
    if since >= until:
        msg = f"empty or reversed window [{since}, {until})"
        raise ValueError(msg)
    return since, until


def live_cutoff(root, roots, window, running, excludes):
    if running is None or not running.is_relative_to(root):
        return None
    if root in (running, running.parent):
        return None
    bucket, stem, *_ = running.relative_to(root).parts
    # Task transcripts are kept under the top-level transcript's stem.
    main = root / bucket / (stem + ".jsonl")
    if not main.is_file() or excluded(main, root, excludes):
        return None
    head = header(main)
    if (cwd := head.get("cwd")) and not any(
        Path(cwd).resolve().is_relative_to(project) for project in roots
    ):
        return None
    if not (start := head.get("timestamp")):
        msg = f"cannot set a safe scan cutoff: missing invoking session timestamp in {main}"
        raise ValueError(msg)
    end = timestamp(start)
    if end >= window[1]:
        return None
    if end <= window[0]:
        msg = f"no reviewable window before the invoking session started at {end} UTC; run after it closes"
        raise ValueError(msg)
    return {"path": str(main), "until": end}


def audit_out(path):
    if path is None:
        return Path(tempfile.mkdtemp(prefix="guidance-sessions-"))
    path = path.expanduser().absolute()
    if not path.exists():
        path.mkdir(mode=0o700)
    elif (
        path.is_symlink()
        or not path.is_dir()
        or any(path.iterdir())
        or path.stat().st_uid != os.getuid()
    ):
        msg = f"expected a new or empty owned bundle directory: {path}"
        raise ValueError(msg)
    path.chmod(0o700)
    return path


def agent_name(path, main):
    return (
        "main"
        if path == main
        else str(path.relative_to(main.with_suffix("")).with_suffix(""))
    )


def session_id(path, head):
    name = head.get("id") or path.stem
    if Path(name).name != name or name in {"..", "."}:
        msg = f"invalid session id in {path}"
        raise ValueError(msg)
    return name


def agent_paths(children, root, excludes, running):
    by_label = {}
    ambiguous = set()
    for path in children:
        if excluded(path, root, excludes) or is_running(path, running):
            continue
        label = path.stem
        if label in by_label:
            ambiguous.add(label)
        by_label[label] = str(path)
    return {name: path for name, path in by_label.items() if name not in ambiguous}


def inspect_transcript(path, head, scope):
    facts = []
    calls = {}
    records, bad, changed = read_records(path)
    first = next((row for row in records if row.kind == "session"), None)
    window = scope.window
    since, until = window
    selected = bool(bad) or changed
    versions, models = set(), set()
    for row in records:
        if since <= row.ts < until:
            selected = True
            if writer := (row.data.get("runtime") or {}).get("version"):
                versions.add(writer)
            if row.kind == "model_change" and (model := row.data.get("modelId")):
                models.add(model)
    # Read older parents to resolve calls and branches even if only a child is in window.
    gaps = []
    if first and first.data.get("cwd"):
        facts, calls, gaps = extract(records, first, scope)
    if not selected:
        return None, facts, calls, versions, models
    missing_header = not head or not head.get("cwd") or not head.get("id")
    info = {
        "path": str(path),
        "session": scope.session,
        "agent": scope.agent,
        "transcript_id": head.get("id"),
        "copied_from": (
            head.get("continuationOf") or head.get("parentSession")
            if head.get("forkTrigger") not in {"task", "linked"}
            else None
        ),
        "cwd": head.get("cwd"),
        "unparsed_lines": bad,
        "live": changed,
        "incomplete": bool(bad or gaps or changed or missing_header),
        "missing_parents": gaps,
        **coverage(records, KNOWN_TYPES, KNOWN_CUSTOM),
    }
    if init := next((row for row in records if row.kind == "session_init"), None):
        info["definition"] = init.data.get("agent")
    if scope.agent == "main" and (
        digest := next(
            (
                row
                for row in records
                if row.data.get("customType") == "system-prompt-digest"
                and row.ts < window[1]
            ),
            None,
        )
    ):
        info["main_context"] = {
            "basis": "inferred",
            "ref": {key: value for key, value in digest.ref.items() if key != "entry"},
        }
    return info, facts, calls, versions, models


def merge_facts(transcripts):
    """Keep local packet refs; count invariant records in a fork family once."""
    counts = Counter(info["transcript_id"] for info, _ in transcripts)
    identifiers = {
        info["path"]: id_
        if (id_ := info["transcript_id"]) and counts[id_] == 1
        else info["path"]
        for info, _ in transcripts
    }
    parents = {
        identifiers[info["path"]]: identifiers.get(source, source)
        for info, _ in transcripts
        if (source := info["copied_from"]) and counts[source] <= 1
    }

    def family(id_):
        lineage = set()
        while id_ in parents and id_ not in lineage:
            lineage.add(id_)
            id_ = parents[id_]
        return id_

    seen = {}
    for info, rows in transcripts:
        occurrences = defaultdict(int)
        lineage = family(identifiers[info["path"]])
        for fact in rows:
            ref = fact["refs"][0]
            local = (ref["entry"], fact["kind"], fact["ts"])
            occurrences[local] += 1
            key = (lineage, *local, occurrences[local])
            prior = seen.get(key) if ref["entry"] is not None else None
            if prior is None:
                # Packet rows keep their own source lines. Merging copies must not change them.
                canonical = fact.copy()
                seen[key] = canonical
                yield canonical
            else:
                prior["refs"] = list(
                    {
                        (r["file"], r["line"]): r
                        for r in (*prior["refs"], *fact["refs"])
                    }.values()
                )
                if fact["kind"] == "CALL":
                    prior.setdefault("occurrences", []).append(
                        {
                            key: fact[key]
                            for key in (
                                "refs",
                                "branch",
                                "outcome",
                                "failed_stages",
                                "protocol",
                                "other_outcomes",
                            )
                            if key in fact
                        }
                    )
                elif fact["kind"] == "RULE":
                    prior["trigger"] = [*prior["trigger"], *fact["trigger"]]


def add_transcript(manifest, transcripts, info, rows):
    transcripts.append((info, rows))
    manifest["transcripts"].append(info)
    if info["incomplete"]:
        manifest["blocking"].append(info["path"])


def review_history(projects, root):
    return {
        str(project): (
            {key: review.get(key) for key in ("until", "omp_versions", "models")}
            if (review := checkpoint(checkpoint_path(project, root))) is not None
            else None
        )
        for project in projects
    }


def write_packets(out, manifest, session_groups, budget):
    directory = out / "packets"
    directory.mkdir(mode=0o700)
    for name, group in session_groups.items():
        duplicates = iter(group)
        main, main_context, transcripts = next(duplicates)
        for duplicate, _, rows in duplicates:
            manifest["blocking"].append(
                f"duplicate session id {name}: {main} and {duplicate}"
            )
            transcripts.extend(rows)
        manifest["sessions"][name] = {
            "packets": packets(directory, name, transcripts, budget, main),
            "main_context": main_context,
        }


def scan(args):
    root = session_root(args.sessions)
    projects = projects_for(args.project)
    roots = set().union(*(project_roots(project) for project in projects))
    reviews = review_history(projects, root)
    window = scan_window(args, reviews)
    running = running_session()
    cutoff = live_cutoff(root, roots, window, running, args.exclude)
    if cutoff:
        window = (window[0], cutoff["until"])
    out = audit_out(args.out)
    manifest = {
        "projects": list(reviews),
        "previous_review": reviews,
        "roots": sorted(map(str, roots)),
        "since": window[0],
        "until": window[1],
        "sessions_root": str(root),
        "excludes": args.exclude,
        "transcripts": [],
        "sessions": {},
        "live_excluded": [cutoff["path"]] if cutoff else [],
        **({"live_cutoff": cutoff} if cutoff else {}),
        "blocking": [],
        "inventory": inventory(roots),
    }
    inventory_paths = {
        str(Path(path).resolve()): key
        for key, paths in manifest["inventory"].items()
        for path in paths
    }
    all_transcripts = []
    rules_md = {
        name: " ".join(Path(name).read_text(encoding="utf-8", errors="replace").split())
        for names in manifest["inventory"].values()
        for name in names
        if Path(name).name == "RULES.md"
    }
    versions, models = set(), set()
    session_groups = defaultdict(list)
    if not root.is_dir():
        manifest["blocking"].append(f"session history not found: {root}")
    use_mtime = not (args.sessions or os.environ.get("GUIDANCE_SESSIONS"))
    for main, head, recent, children in candidates(
        root, roots, *window, use_mtime=use_mtime
    ):
        if excluded(main, root, args.exclude):
            continue
        name = session_id(main, head)
        links = agent_paths(children, root, args.exclude, running)
        transcripts = []
        parent_by_path = {}
        main_context = {"basis": "inferred"}
        for path in (main, *children):
            if excluded(path, root, args.exclude):
                continue
            agent = agent_name(path, main)
            item = head if path == main else header(path)
            if item.get("timestamp") and timestamp(item["timestamp"]) >= window[1]:
                continue
            parent = parent_by_path.get(
                item.get("parentSession"), parent_by_path.get(str(main), {})
            )
            scope = AuditScope(
                name, agent, window, rules_md, parent, links, inventory_paths
            )
            info, rows, calls, writers, model_ids = inspect_transcript(
                path, item, scope
            )
            parent_by_path[str(path)] = calls
            if info and (path != main or recent):
                main_context = info.pop("main_context", main_context)
                add_transcript(manifest, transcripts, info, rows)
                versions.update(writers)
                models.update(model_ids)
        if transcripts:
            session_groups[name].append((str(main), main_context, transcripts))
            all_transcripts.extend(transcripts)
    write_packets(out, manifest, session_groups, args.budget)
    manifest["blocking"] += [
        f"archived session in window: {path}"
        for path in archived(root, roots, *window, args.exclude)
    ]
    manifest["omp_versions"] = sorted(versions)
    manifest["models"] = sorted(models)
    write_bundle(out, manifest, all_transcripts)


def write_bundle(out, manifest, all_transcripts):
    deduped = list(merge_facts(all_transcripts))
    linked_calls = {
        (ref["file"], ref["line"], ref["id"])
        for fact in deduped
        if fact["kind"] == "RULE"
        for ref in fact["trigger"]
    }
    write_private(
        out / "facts.jsonl",
        (json_text(pack_fact(fact, linked_calls)) for fact in deduped),
    )
    for info in manifest["transcripts"]:
        for key in ("transcript_id", "copied_from"):
            del info[key]
        for key in (
            "unparsed_lines",
            "live",
            "incomplete",
            "missing_parents",
            "unknown_types",
            "unknown_custom_types",
        ):
            if not info[key]:
                del info[key]
    write_private(out / "manifest.json", [json_text(manifest)])
    if cutoff := manifest.get("live_cutoff"):
        print(
            f"Scan window capped at {cutoff['until']} UTC: invoking session excluded until it closes ({cutoff['path']}).",
            file=sys.stderr,
        )
    print(out)


def record(args):
    manifest = load_json(args.directory / "manifest.json")
    if manifest["excludes"] or len(manifest["projects"]) != 1 or manifest["blocking"]:
        msg = "cannot record: revision requires an unfiltered single-project window without blocking coverage gaps"
        raise ValueError(msg)
    project = Path(manifest["projects"][0])
    root = session_root()
    if Path(manifest["sessions_root"]) != root:
        msg = "cannot record a scan from another session history"
        raise ValueError(msg)
    start, end = manifest["since"], manifest["until"]
    now = datetime.now(UTC)
    if not start < end <= timestamp(now.isoformat()):
        msg = "cannot record a window that is empty or ends in the future"
        raise ValueError(msg)
    reviews = findings(args.findings)
    expected = manifest["sessions"].keys()
    if missing := sorted(
        session for session in expected if not reviews.get(session, {}).get("reviewed")
    ):
        msg = f"cannot record without reviewed findings for: {', '.join(missing)}"
        raise ValueError(msg)
    reject_outside_sessions(reviews, manifest["sessions"])
    path = checkpoint_path(project, root)
    path.parent.mkdir(parents=True, mode=0o700, exist_ok=True)
    with os.fdopen(
        os.open(path.with_suffix(".lock"), os.O_CREAT | os.O_WRONLY, 0o600), "wb"
    ) as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        previous = (checkpoint(path) or {}).get("until")
        previous_end = timestamp(previous) if previous else None
        if previous_end and start > previous_end:
            msg = f"cannot record a gap after {previous}"
            raise ValueError(msg)
        if previous_end and end <= previous_end:
            print(f"review is already recorded through {previous} UTC")
            return
        save_checkpoint(
            path,
            {
                "project": str(project),
                "since": start,
                "until": end,
                "sessions": len(expected),
                "recorded_at": now.isoformat(),
                "omp_versions": manifest.get("omp_versions"),
                "models": manifest.get("models"),
            },
        )
    print(f"recorded through {end} UTC: {path}")


def prompts(args):
    (project,) = projects_for([args.project])
    running = running_session()
    selected = sorted(
        candidates(session_root(), project_roots(project)),
        key=lambda item: (item[1].get("timestamp", ""), item[0].name),
        reverse=True,
    )
    result = []
    for path, head, _, _ in selected:
        if not head or head.get("forkTrigger") == "task" or is_running(path, running):
            continue
        with path.open("rb") as stream:
            for raw in stream:
                if (obj := decode(raw)) and (
                    prompt := genuine_prompt(Record({}, obj, ""))
                ).strip():
                    result.append(prompt)
                    break
        if len(result) >= args.first:
            break
    print(json_text(result), end="")


def parser():
    cli = argparse.ArgumentParser(description=__doc__)
    commands = cli.add_subparsers(dest="command", required=True)
    p = commands.add_parser("scan", help="build a private evidence bundle")
    p.add_argument("--project", type=Path, action="extend", nargs="+")
    p.add_argument("--sessions", type=Path)
    p.add_argument("--since", type=timestamp)
    p.add_argument("--until", type=timestamp)
    p.add_argument("--exclude", action="append", default=[])
    p.add_argument("--out", type=Path)
    p.add_argument("--budget", type=positive, default=40000)
    p.set_defaults(run=scan)
    p = commands.add_parser(
        "show", help="filter facts or verify a transcript reference"
    )
    p.add_argument("directory", type=Path)
    p.add_argument("ref", nargs="?")
    p.add_argument("--around", type=nonnegative, default=0)
    p.add_argument(
        "--json", action="store_true", help="print raw fact rows or transcript records"
    )
    for option in ("session", "agent", "kind", "match"):
        p.add_argument(f"--{option}")
    p.set_defaults(run=show)
    p = commands.add_parser(
        "report", help="count observations, separately from reviewed findings"
    )
    p.add_argument("directory", type=Path)
    p.add_argument("--findings", type=Path)
    p.add_argument("--refs", action="store_true")
    p.set_defaults(run=report)
    p = commands.add_parser(
        "cases", help="project observed edit and write attempts for matcher replay"
    )
    p.add_argument("directory", type=Path)
    p.add_argument("--path", action="extend", nargs="+", required=True)
    p.add_argument("--session", action="append", default=[])
    p.add_argument("--delivered", action="append", default=[])
    p.add_argument("--out", type=Path, required=True)
    p.set_defaults(run=cases)
    p = commands.add_parser(
        "record", help="advance the checkpoint after a complete review"
    )
    p.add_argument("directory", type=Path)
    p.add_argument("--findings", type=Path, required=True)
    p.set_defaults(run=record)
    p = commands.add_parser(
        "prompts", help="print JSON first-user prompts for the newest root sessions"
    )
    p.add_argument("--project", type=Path, required=True)
    p.add_argument("--first", type=positive, required=True)
    p.set_defaults(run=prompts)
    return cli


def main():
    cli = parser()
    args = cli.parse_args()
    try:
        args.run(args)
    except (OSError, ValueError, TypeError, argparse.ArgumentTypeError) as exc:
        cli.error(str(exc))


if __name__ == "__main__":
    main()
