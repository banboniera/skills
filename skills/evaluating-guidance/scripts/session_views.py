"""Packet rendering and the bundle's read-only views."""

import json
import os
import re
import sys
from collections import Counter, defaultdict
from functools import partial
from itertools import chain, groupby
from pathlib import Path

from session_projection import (
    call_paths,
    case_path,
    matcher_request,
    native_projections,
)
from session_sources import (
    blocks,
    decode,
    excerpt,
    fingerprint,
    json_text,
    text_of,
    write_private,
)

CONTEXT_FIELDS = ("skills", "rules", "files", "rules_md")


def load_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def facts(directory):
    with (directory / "facts.jsonl").open(encoding="utf-8") as stream:
        for line in stream:
            yield json.loads(line)


def reference(ref):
    return f"{ref['file']}:{ref['line']}"


def compact_ref(ref, file=None):
    return {
        key: value
        for key, value in ref.items()
        if key != "entry" and (key != "file" or value != file)
    }


def pack_refs(row):
    file = row["refs"][0]["file"]
    grouped = defaultdict(list)
    for ref in row["refs"]:
        if ref != row.get("parent_call"):
            grouped[ref["file"]].append(compact_ref(ref, ref["file"]))
    packed = {**row, "file": file, "refs": grouped.pop(file)}
    if parent := row.get("parent_call"):
        packed["parent_call"] = compact_ref(parent)
    if grouped:
        packed["other_refs"] = dict(grouped)
    if alternatives := row.get("other_outcomes"):
        packed["other_outcomes"] = [
            {**alt, "ref": compact_ref(alt["ref"], file)} for alt in alternatives
        ]
    return packed


def pack_fact(row, linked_calls):
    packed = pack_refs(row)
    if (
        row["kind"] == "CALL"
        and row["tool"] not in {"edit", "write"}
        and (call_id := row.get("id"))
        and not any(
            (ref["file"], ref["line"], call_id) in linked_calls
            for location in (row, *row.get("occurrences", ()))
            for ref in (location["refs"][0],)
        )
    ):
        del packed["id"]
    if triggers := row.get("trigger"):
        packed["trigger"] = [compact_ref(ref, packed["file"]) for ref in triggers]
    if copies := row.get("occurrences"):
        packed["occurrences"] = [pack_refs(copy) for copy in copies]
    return packed


def primary_ref(fact):
    return {"file": fact["file"], **fact["refs"][0]}


def fact_refs(fact):
    yield from ({"file": fact["file"], **ref} for ref in fact["refs"])
    for file, refs in fact.get("other_refs", {}).items():
        yield from ({"file": file, **ref} for ref in refs)
    if parent := fact.get("parent_call"):
        yield parent


def last_line(fact):
    return fact["refs"][0]["line"]


def stage_labels(fact):
    for stage in fact.get("failed_stages") or ():
        yield f"{excerpt(stage['command'], 180)} (st {stage['status']})"


def outcome_text(fact, *, compact=False):
    parts = [] if compact and fact["outcome"] == "ok" else [fact["outcome"]]
    parts.extend(f"stage failed: {label}" for label in stage_labels(fact))
    return ", ".join(parts)


def alternate_outcomes_text(fact, *, compact=False):
    if alternatives := fact.get("other_outcomes"):
        return " / " + ", ".join(
            " ".join(
                filter(
                    None,
                    (
                        a["branch"],
                        outcome_text(a, compact=compact),
                        f"L{a['ref']['line']}",
                    ),
                )
            )
            for a in alternatives
        )
    return ""


def call_text(fact, path=None):
    format_path = path if path is not None else str
    if "paths" in fact:
        target = ", ".join(map(format_path, fact["paths"]))
    else:
        target = fact["target"]
        if fact["tool"] in {"edit", "write", "read"}:
            target = format_path(target)
    outcome = outcome_text(fact, compact=path is not None)
    label = " ".join(filter(None, (fact["tool"], target, outcome)))
    if fact.get("guidance"):
        label += " [guidance]"
    if fact.get("protocol"):
        label += " (protocol)"
    return label + alternate_outcomes_text(fact, compact=path is not None)


def context_text(fact, listing):
    if fact["basis"] == "unknown":
        return "base not stored"
    parts = []
    if fact.get("generic_rules") and not fact.get("rules_md"):
        parts.append("generic-rules origin unknown")
    for key, baseline in listing.items():
        observed = set(fact.get(key, ()))
        delta = [f"+{name}" for name in sorted(observed - baseline)]
        delta.extend(f"-{name}" for name in sorted(baseline - observed))
        if delta:
            parts.append(f"{key} {' '.join(delta)}")
    return "; ".join(parts) or "as listed"


def quote_excerpt(text):
    return json.dumps(text, ensure_ascii=False)


def ask_text(fact, quote):
    label = "; ".join(
        f"{quote(a['question'])} → {quote(a['answer'])}" for a in fact["answers"]
    )
    if not label:
        label = quote(fact["question"]) if "question" in fact else fact["status"]
    if fact["timed_out"]:
        label += " (timeout: current/default, not submitted by user)"
    return label


def rule_text(fact, quote):
    label = f"{', '.join(fact['rules'])} · {fact['mode']}"
    if matched := fact["matched"]:
        label += " · " + " | ".join(map(quote, matched.values()))
    if fact["trigger"]:
        link = "batch msg" if fact["linkage"] == "batch" else fact["linkage"]
        refs = dict.fromkeys(ref["line"] for ref in fact["trigger"])
        label += f" · {link} " + ",".join(f"L{line}" for line in refs)
    return label


def user_text(fact, quote):
    flags = " ".join(
        filter(
            None,
            (
                "steer" if fact["steer"] else "",
                fact["author"] if fact["author"] != "user" else "",
            ),
        )
    )
    body = quote(fact["excerpt"])
    return f"{flags}: {body}" if flags else body


def assign_text(fact, agents, quote):
    body = quote(fact["excerpt"])
    parent = fact["parent_call"]
    if not parent:
        return body
    name = agents.get(parent["file"]) or Path(parent["file"]).stem
    return f"{body} (parent {name} L{parent['line']})"


def boundary_text(fact):
    floor = fact.get("first_kept")
    model = fact.get("model")
    return (
        fact["boundary"]
        + (f" {model}" if model else "")
        + (f" (keeps from {floor})" if floor else "")
    )


def read_text(fact, path=None):
    route = fact["route"]
    target = fact["target"] if path is None else path(fact["target"])
    extent = fact["extent"]
    if path is None or extent != "body":
        target += f" {extent}"
    return target + (f" ({route})" if route != "read" else "")


def stop_text(fact, quote):
    reason = fact.get("reason")
    if reason and fact.get("reason_is_excerpt"):
        reason = quote(reason)
    return f"{fact['by']} {reason}" if reason else fact["by"]


def guard_text(fact, *, compact):
    count = "" if compact and fact["count"] == 1 else f"x{fact['count']} "
    reason = fact["reason"]
    return count + (quote_excerpt(reason) if compact else reason)


def advisor_text(fact, *, compact):
    display = (
        " (display only)" if fact["display_only"] else "" if compact else " (claim)"
    )
    body = fact["excerpt"]
    return f"{fact['severity']}{display}: {quote_excerpt(body) if compact else body}"


def task_text(fact, *, compact):
    status = "" if compact and fact["status"] == "completed" else f" {fact['status']}"
    return fact["child"] + status


def output_text(fact, quote):
    tool, _, body = fact["excerpt"].partition(" ")
    return f"{tool} {quote(body)}"


EXCERPT_LABELS = {
    "STOP": stop_text,
    "ASK": ask_text,
    "RULE": rule_text,
    "USER": user_text,
    "DENY": lambda f, quote: f"{f['reason']}: {quote(f['excerpt'])}",
    "OUTPUT": output_text,
}


PATH_LABELS = {"CALL": call_text, "READ": read_text}
DEFAULT_LABELS = {"GUARD": guard_text, "ADVISOR": advisor_text, "TASK": task_text}


def row_lines(fact):
    if lines := fact.get("job_lines"):
        return ",".join(f"L{line}" for line in lines)
    if fact.get("late_result"):
        return f"(call L{fact['refs'][1]['line']}) L{last_line(fact)}"
    return f"L{last_line(fact)}"


def line_text(fact, listing, agents, path=None):
    kind = fact["kind"]
    quote = quote_excerpt if path is not None else str
    if kind == "CONTEXT":
        label = context_text(fact, listing)
    elif kind == "ASSIGN":
        label = assign_text(fact, agents, quote)
    elif render := PATH_LABELS.get(kind):
        label = render(fact, path)
    elif render := DEFAULT_LABELS.get(kind):
        label = render(fact, compact=path is not None)
    elif kind == "BOUNDARY":
        label = boundary_text(fact)
    elif render := EXCERPT_LABELS.get(kind):
        label = render(fact, quote)
    else:
        label = quote(fact["excerpt"])
    prior = " [before window]" if fact.get("prior") else ""
    bullet = "- " if path is None else ""
    return f"{bullet}{kind}{prior} {label} {row_lines(fact)}\n"


def packet_line(fact, listing, agents, path):
    if not fact.get("failed_stages"):
        return line_text(fact, listing, agents, path)
    stages = "; ".join(stage_labels(fact))
    outcome = f" [call {fact['outcome']}]" if fact["outcome"] != "ok" else ""
    return f"STAGE {fact['tool']} {stages}{outcome}{alternate_outcomes_text(fact, compact=True)} {row_lines(fact)}\n"


def fold_kind(fact):
    if fact.get("edited") and not fact.get("guidance"):
        return "EDITS"
    if (
        fact["kind"] != "CALL"
        or fact["outcome"] != "ok"
        or fact.get("guidance")
        or fact.get("failed_stages")
        or fact.get("other_outcomes")
        or fact.get("late_result")
    ):
        return None
    return (
        "EDITS"
        if fact["tool"] in {"edit", "write"} and not fact.get("internal")
        else "CALLS"
    )


def counted(name, n):
    return f"{name}\u00d7{n}" if n > 1 else name


def edit_labels(counter, path):
    paths = ((*path.rpartition("/"), n) for path, n in counter.items())
    for (base, sep), matches in groupby(paths, key=lambda entry: entry[:2]):
        entries = [counted(name, n) for _, _, name, n in matches]
        prefix = base + sep
        if not prefix:
            yield ", ".join(entries)
        elif len(entries) > 1:
            yield path(prefix) + ": " + ", ".join(entries)
        else:
            yield path(prefix + entries[0])


def folded_calls(kind, rows, path):
    counter = Counter()
    first = next(rows)
    start = end = last_line(first)
    for fact in chain((first,), rows):
        end = last_line(fact)
        if kind == "EDITS":
            paths = fact.get("paths", (fact["target"],))
            counter.update(dict.fromkeys(paths, 1))
        else:
            counter[fact["tool"]] += 1
    span = f"L{start}" if start == end else f"L{start}\u2013L{end}"
    names = (
        "; ".join(edit_labels(counter, path))
        if kind == "EDITS"
        else " ".join(counted(name, n) for name, n in counter.items())
    )
    return f"{kind} {names} {span}\n"


def turn_text(turn, listing, agents, path):
    first = turn[0]
    stamp = first["ts"][11:19]
    yield f"### Turn {first['turn']} · {branch_text(first['branch'])}{stamp}\n"
    for kind, group in groupby(turn, key=fold_kind):
        if kind is None:
            yield from (packet_line(fact, listing, agents, path) for fact in group)
        else:
            yield folded_calls(kind, group, path)


def context_listing(transcripts):
    contexts = [
        fact
        for _, rows in transcripts
        for fact in rows
        if fact["kind"] == "CONTEXT" and fact["basis"] == "observed"
    ]
    listing = {}
    for key in CONTEXT_FIELDS:
        common = Counter(
            tuple(sorted(fact.get(key, ()))) for fact in contexts
        ).most_common(1)
        listing[key] = set(common[0][0]) if common else set()
    return listing


def packet_intro(listing, agents, main_file):
    intro = ""
    for key, values in listing.items():
        if values:
            intro += f"Observed child {key}: {', '.join(sorted(values))}\n"
    if main_file not in agents:
        intro += f"Parent transcript (main): {main_file}\n"
        agents[main_file] = "main"
    return intro


def branch_text(branch):
    return "" if branch == "active" else f"{branch} · "


def prior_text(branch, prior, listing, agents, path):
    suffix = "" if branch == "active" else f" · {branch}"
    yield f"### Prior guidance{suffix}\n"
    yield from (line_text(fact, listing, agents, path) for fact in prior)


def transcript_turns(rows, listing, agents):
    if not rows:
        yield lambda _: ("No facts in window.\n",)
        return
    grouped = defaultdict(list)
    prior_guidance = defaultdict(list)
    for fact in rows:
        if fact.get("prior") and fact["kind"] in {"READ", "RULE"}:
            prior_guidance[fact["branch"]].append(fact)
            continue
        grouped[fact["turn"]].append(fact)
    for branch, prior in prior_guidance.items():
        yield partial(prior_text, branch, prior, listing, agents)
    for turn in grouped.values():
        yield partial(turn_text, turn, listing, agents)


COPY_ROOT = re.compile(r"(?:^|/)[^/]*(?:fixture|worktrees?|heldout-\d+-base)[^/]*/")


def aliasable_path(path):
    # Keep copies and checkout roots visible; locations may determine what was approved.
    return not (
        path.startswith(("/", "../", "./", "~/"))
        or "://" in path
        or COPY_ROOT.search(path)
    )


def path_prefixes(path):
    if aliasable_path(path):
        for i, char in enumerate(path):
            if i and char == "/":
                yield path[: i + 1]


def path_aliases(paths, page_count):
    """Choose positive-net prefixes; a path uses only its first matching alias."""
    candidates = {path: tuple(path_prefixes(path)) for path in paths}
    remaining = set(paths)
    reserved = {path.partition("/")[0] for path in paths}
    aliases = {}
    number = 1
    while remaining:
        alias = f"${number}"
        number += 1
        if alias in reserved:
            continue
        counts = Counter()
        for path in remaining:
            for prefix in candidates[path]:
                counts[prefix] += paths[path]
        best = ""
        net = 0
        for prefix, count in counts.items():
            saved = count * (len(prefix) - len(alias) - 1) - page_count * len(
                f"{alias} = {prefix}\n"
            )
            if saved > net or (saved == net > 0 and prefix < best):
                net, best = saved, prefix
        if not best:
            break
        aliases[best] = alias
        remaining.difference_update(
            path for path in candidates if best in candidates[path]
        )
    return aliases


def packet_heading(info, root, stem=None):
    file = info["path"]
    if stem and (file == stem + ".jsonl" or file.startswith(stem + "/")):
        name = "@" + file[len(stem) :]
    elif stem:
        name = file
    else:
        name = Path(file).relative_to(root)
    return f"\n## {info['agent']} · {name}\n"


def page_stem(page, root, main_file):
    headings = [info for info, _, _ in page if info is not None]
    if len(headings) <= 1:
        return None, ""
    stem = str(Path(main_file).with_suffix(""))
    legend = f"Transcript stem (@): {stem}\n"
    saved = sum(
        len(packet_heading(info, root)) - len(packet_heading(info, root, stem))
        for info in headings
    )
    return (stem, legend) if saved > len(legend) else (None, "")


def shorten_path(aliases, path):
    if aliasable_path(path):
        for prefix, alias in aliases.items():
            if path.startswith(prefix):
                return f"{alias}/{path[len(prefix) :]}"
    return path


def render_page(page, root, main_file, aliases):
    stem, legend = page_stem(page, root, main_file)
    shorten = partial(shorten_path, aliases)
    return legend, [
        (packet_heading(info, root, stem) if info is not None else "")
        + ("".join(render(shorten)) if aliases else body)
        for info, body, render in page
    ]


LEAD_KINDS = (
    "USER",
    "STOP",
    "RULE",
    "ASK",
    "STAGE",
    "ADVISOR",
    "GUARD",
    "DENY",
    "failed CALL",
    "OUTPUT",
)


def lead_kind(fact):
    kind = fact["kind"]
    if kind == "CALL":
        if fact.get("failed_stages"):
            return "STAGE"
        return "failed CALL" if fact["outcome"] == "failed" else None
    if kind == "STOP":
        return f"STOP {fact['by']}"
    return kind if kind in LEAD_KINDS else None


def packet_leads(transcripts):
    groups = defaultdict(lambda: defaultdict(dict))
    for info, rows in transcripts:
        for fact in rows:
            if (kind := lead_kind(fact)) and not fact.get("prior"):
                groups[kind][info["agent"]][last_line(fact)] = None
    labels = []
    for kind in LEAD_KINDS:
        keys = (
            sorted(key for key in groups if key.startswith("STOP "))
            if kind == "STOP"
            else (kind,)
        )
        for key in keys:
            if agents := groups.get(key):
                locations = [
                    f"{agent}:" + ",".join(f"L{line}" for line in lines)
                    for agent, lines in agents.items()
                ]
                labels.append(f"{key} {' '.join(locations)}")
    return f"Leads: {' · '.join(labels)}\n" if labels else ""


def packets(directory, session, transcripts, budget, main_file):
    pages = [[]]
    targets = Counter()
    length = 0
    agents = {info["path"]: info["agent"] for info, _ in transcripts}
    listing = context_listing(transcripts)
    root = Path(
        os.path.commonpath([Path(file).parent for file in (*agents, main_file)])
    )
    root_title = f"Transcript root: {root.as_posix().rstrip('/')}/\n"
    intro = packet_leads(transcripts) + packet_intro(listing, agents, main_file)
    overhead = len(session) + len(root_title) + 35

    def register(path):
        targets[path] += 1
        return path

    for info, rows in transcripts:
        section = packet_heading(info, root)
        for i, render in enumerate(transcript_turns(rows, listing, agents)):
            body = "".join(render(register))
            heading = info if i == 0 else None
            page_intro = len(intro) if len(pages) == 1 else 0
            if (
                pages[-1]
                and length
                + (len(section) if heading else 0)
                + len(body)
                + overhead
                + page_intro
                > budget
            ):
                pages.append([])
                length = 0
                heading = info
            pages[-1].append((heading, body, render))
            length += (len(section) if heading else 0) + len(body)
    paths = []
    aliases = path_aliases(targets, len(pages))
    path_legend = "".join(f"{alias} = {prefix}\n" for prefix, alias in aliases.items())
    for i, page in enumerate(pages, 1):
        name = f"{session}.md" if i == 1 else f"{session}.{i}.md"
        path = directory / name
        stem_legend, body = render_page(page, root, main_file, aliases)
        transcript_legend = stem_legend or root_title
        title = f"# Session {session} · page {i}/{len(pages)}\n{transcript_legend}{path_legend}"
        if i == 1:
            title += intro
        if len(title) + sum(map(len, body)) > budget:
            title += "A whole turn exceeds the page budget; kept intact.\n"
        write_private(path, (title, *body))
        paths.append(f"packets/{name}")
    return paths


def read_references(refs, around=0):
    """Resolve by physical lines in one pass per file; verify indexed fingerprints."""
    by_file = defaultdict(dict)
    for ref in refs:
        by_file[ref["file"]][ref["line"]] = ref
    for name, targets in by_file.items():
        wanted = {
            line for n in targets for line in range(max(1, n - around), n + around + 1)
        }
        latest = max(wanted)
        actual = []
        with Path(name).open("rb") as stream:
            for n, raw in enumerate(stream, 1):
                if n in targets:
                    ref = targets.pop(n)
                    obj = decode(raw)
                    if "fp" in ref and (obj is None or fingerprint(raw) != ref["fp"]):
                        msg = f"fingerprint mismatch: {name}:{n}"
                        raise ValueError(msg)
                    actual.append((ref, obj))
                elif n in wanted:
                    actual.append(({"file": name, "line": n}, decode(raw)))
                if n >= latest:
                    break
        if targets:
            n = min(targets)
            mismatch = "fingerprint mismatch: " if "fp" in targets[n] else ""
            msg = f"{mismatch}{name}:{n} is missing"
            raise ValueError(msg)
        yield from actual


def display_record(obj):
    if obj is None:
        return {"unparsed": True}
    if obj.get("type") == "session_init":
        result = {
            key: obj[key] for key in ("id", "type", "timestamp", "agent") if key in obj
        }
        result["task"] = excerpt(obj.get("task") or "", 450)
        prompt = obj.get("systemPrompt") or ""
        result["systemPrompt"] = excerpt(
            prompt if isinstance(prompt, str) else "\n".join(prompt), 1200
        )
        return result
    msg = obj.get("message") or (obj if obj.get("type") == "custom_message" else None)
    if msg is not None:
        result = {
            key: obj[key]
            for key in ("id", "type", "timestamp", "customType")
            if key in obj
        }
        result.update(
            {
                key: msg[key]
                for key in (
                    "role",
                    "toolCallId",
                    "toolName",
                    "stopReason",
                    "errorMessage",
                    "isError",
                    "attribution",
                    "details",
                )
                if key in msg
            }
        )
        if "details" in result:
            result["details"] = excerpt(json_text(result["details"]), 1200)
        result["text"] = text_of(msg)
        if msg.get("role") == "toolResult":
            result["text"] = result["text"][:6000]
        if calls := [
            {key: block.get(key) for key in ("name", "id", "arguments")}
            for block in blocks(msg)
            if block.get("type") == "toolCall"
        ]:
            result["calls"] = [
                {**call, "arguments": json_text(call["arguments"])[:4000]}
                for call in calls
            ]
        return result
    return {key: val for key, val in obj.items() if key not in {"summary", "context"}}


def find_reference(directory, file, line):
    for fact in facts(directory):
        for item in fact_refs(fact):
            if item["file"] == file and item["line"] == line:
                return item
    manifest = load_json(directory / "manifest.json")
    for session in manifest["sessions"].values():
        source = session["main_context"].get("ref")
        if source and source["file"] == file and source["line"] == line:
            return source
    if line > 0 and file in transcript_index(manifest):
        return {"file": file, "line": line}
    return None


def show_ref(args):
    ref = args.ref.removeprefix("ref:")
    match = re.fullmatch(r"(.+):L?(\d+)", ref)
    if not match:
        msg = "reference must be transcript-path:L<number>"
        raise ValueError(msg)
    file, line = match[1], int(match[2])
    found = find_reference(args.directory, file, line)
    if found is None:
        msg = f"reference is not in this bundle: {ref}"
        raise ValueError(msg)
    for source, obj in read_references([found], args.around):
        if source["line"] == line:
            body = json_text(obj if args.json else display_record(obj))
            print(body if args.json else f"{reference(source)} {body}", end="")
        else:
            preview = json_text(display_record(obj))
            if args.json:
                # The preview is JSON text already, so wrapping can at most double it.
                body = json_text(
                    {"line": source["line"], "preview": excerpt(preview, 120)}
                )
                print(body, end="")
            else:
                prefix = f"L{source['line']} "
                print(prefix + excerpt(preview, 300 - len(prefix)))


def show(args):
    if args.ref:
        show_ref(args)
        return
    pattern = re.compile(args.match, re.IGNORECASE) if args.match else None
    transcripts = transcript_index(load_json(args.directory / "manifest.json"))
    agents = {path: item["agent"] for path, item in transcripts.items()}
    no_baseline = {key: set() for key in CONTEXT_FIELDS}
    sections = defaultdict(list)
    scoped = args.session or args.agent
    for fact in facts(args.directory):
        if args.kind and fact["kind"] != args.kind.upper():
            continue
        location = fact
        if scoped:
            location = next(
                (
                    item
                    for item in fact_locations(fact)
                    if (
                        not args.session
                        or transcripts[item["file"]]["session"] == args.session
                    )
                    and (not args.agent or agents[item["file"]] == args.agent)
                ),
                None,
            )
            if location is None:
                continue
        selected = (
            fact_at(fact, location)
            if scoped and (pattern is not None or not args.json)
            else fact
        )
        if pattern is not None and not pattern.search(json_text(selected)):
            continue
        if args.json:
            print(json_text(fact), end="")
        else:
            sections[location["file"]].append(line_text(selected, no_baseline, agents))
    for path, rows in sections.items():
        print(f"## {agents[path]} · {path}")
        print("".join(rows), end="")


def fact_at(fact, location):
    if location is fact:
        if "occurrences" not in fact and "other_refs" not in fact:
            return fact
        return {
            key: value
            for key, value in fact.items()
            if key not in {"occurrences", "other_refs"}
        }
    selected = {
        key: value
        for key, value in fact.items()
        if key
        not in {
            "occurrences",
            "other_refs",
            "failed_stages",
            "protocol",
            "other_outcomes",
        }
    }
    selected.update(location)
    return selected


def transcript_index(manifest):
    return {item["path"]: item for item in manifest["transcripts"]}


def fact_locations(fact):
    yield fact
    if fact["kind"] == "CALL":
        yield from fact.get("occurrences", ())
    else:
        for path, refs in fact.get("other_refs", {}).items():
            yield {"file": path, "refs": refs}


def findings(path):
    data = load_json(path)
    if not isinstance(data, dict) or not isinstance(data.get("sessions"), dict):
        msg = "findings must have a sessions object"
        raise TypeError(msg)
    for session, review in data["sessions"].items():
        if (
            not isinstance(review, dict)
            or not isinstance(review.get("reviewed"), bool)
            or not isinstance(review.get("incidents"), list)
        ):
            msg = f"invalid findings review for {session}"
            raise TypeError(msg)
        for incident in review["incidents"]:
            if not isinstance(incident, dict) or incident.get("status") not in {
                "confirmed",
                "dismissed",
                "unresolved",
            }:
                msg = f"invalid incident status for {session}"
                raise ValueError(msg)
            if incident["status"] != "confirmed":
                continue
            labels = ("mode", "agent", "decision", "actual", "expected")
            if (
                not all(
                    isinstance(incident.get(key), str) and incident[key].strip()
                    for key in labels
                )
                or incident.get("attribution")
                not in {
                    "missing",
                    "wrong",
                    "not delivered",
                    "ignored",
                    "not guidance",
                    "unknown",
                }
                or not isinstance(incident.get("refs"), list)
                or not incident["refs"]
                or not all(
                    isinstance(ref, str) and re.search(r":L?\d+$", ref)
                    for ref in incident["refs"]
                )
            ):
                msg = f"invalid confirmed incident for {session}"
                raise ValueError(msg)
    return data["sessions"]


def print_refs(refs):
    by_file = defaultdict(set)
    for ref in refs:
        by_file[ref["file"]].add(ref["line"])
    for file, lines in sorted(by_file.items()):
        print(f"  {file}: " + ", ".join(f"L{line}" for line in sorted(lines)))


def observation_counts(directory):
    activity = defaultdict(list)
    repeated = defaultdict(list)
    for fact in facts(directory):
        if fact.get("prior"):
            continue
        if fact["kind"] == "RULE":
            for rule in fact["rules"]:
                activity[f"rule://{rule}"].append(fact)
        elif fact["kind"] == "READ" and fact["extent"] not in {
            "failed",
            "no-result",
            "unknown",
        }:
            activity[fact["key"]].append(fact)
        elif (
            fact["kind"] == "USER"
            and fact["author"] == "user"
            and (normalized := fact.get("normalized"))
        ):
            repeated[normalized].append(fact)
    return activity, repeated


def reject_outside_sessions(reviews, sessions):
    if extra := sorted(reviews.keys() - sessions.keys()):
        msg = f"findings include sessions outside this window: {', '.join(extra)}"
        raise ValueError(msg)


def report(args):
    manifest = load_json(args.directory / "manifest.json")
    print(
        f"Coverage: {len(manifest['sessions'])} sessions; {len(manifest['transcripts'])} transcripts; {len(manifest['blocking'])} blocking gaps; {manifest['since']} to {manifest['until']} UTC"
    )
    if manifest["live_excluded"]:
        print(f"Running audit sessions excluded: {len(manifest['live_excluded'])}")
    activity, repeated = observation_counts(args.directory)
    transcripts = transcript_index(manifest)
    report_activity(manifest["inventory"], activity, args.refs, transcripts)
    print("Repeated user instructions (leads):")
    for items in repeated.values():
        count = len({transcripts[item["file"]]["session"] for item in items})
        if count > 1:
            print(f"{count} sessions: {items[0]['excerpt']}")
            print_refs(ref for item in items for ref in fact_refs(item))
    if args.findings:
        reviews = findings(args.findings)
        reject_outside_sessions(reviews, manifest["sessions"])
        report_findings(reviews, refs=args.refs)


def report_activity(inventory, activity, refs, transcripts):
    for target in sorted(set(inventory) | activity.keys()):
        items = activity.get(target)
        if not items:
            print(
                f"{target}: no observed activity under this coverage ({', '.join(inventory[target])})"
            )
            continue
        rule_counts = Counter(f["mode"] for f in items if f["kind"] == "RULE")
        read_counts = Counter(f["extent"] for f in items if f["kind"] == "READ")
        agents = {
            (item["session"], item["agent"])
            for f in items
            for item in (transcripts[f["file"]],)
        }
        sessions = {session for session, _ in agents}
        rules = (
            ", ".join(f"{mode}={n}" for mode, n in sorted(rule_counts.items())) or "-"
        )
        reads = (
            ", ".join(f"{extent}={n}" for extent, n in sorted(read_counts.items()))
            or "-"
        )
        print(
            f"{target}: deliveries {rules}; reads {reads}; {len(sessions)} sessions, {len(agents)} agents"
        )
        if refs:
            print_refs(ref for item in items for ref in fact_refs(item))


def report_findings(reviews, *, refs):
    counts = Counter()
    modes = defaultdict(list)
    for session, review in reviews.items():
        for incident in review["incidents"]:
            status = incident["status"]
            counts[status] += 1
            if status == "confirmed":
                modes[incident["mode"], incident["attribution"]].append(
                    (session, incident)
                )
    print(
        f"Findings: confirmed: {counts['confirmed']}; dismissed: {counts['dismissed']}; unresolved: {counts['unresolved']}"
    )
    for (mode, cause), items in sorted(modes.items()):
        print(
            f"{mode} ({cause}): {len(items)} incidents, {len({s for s, _ in items})} sessions"
        )
        if refs:
            updated = (
                ref.rsplit(":", 1) for _, incident in items for ref in incident["refs"]
            )
            print_refs(
                {"file": file, "line": int(line.removeprefix("L"))}
                for file, line in updated
            )


def replay_branches(call, by_call, sessions, names, transcripts):
    seen = set()
    fallback = None
    for location in (call, *call.get("occurrences", ())):
        if sessions and transcripts[location["file"]]["session"] not in sessions:
            continue
        ref = primary_ref(location)
        outcomes = {location["branch"]: location["outcome"]}
        outcomes.update(
            (item["branch"], item["outcome"])
            for item in location.get("other_outcomes", ())
        )
        matched = defaultdict(list)
        for branch, rule in by_call[reference(ref), call["id"]]:
            if names and not names.intersection(rule["rules"]):
                continue
            matched[branch].append(rule)
        if fallback is None:
            fallback = (location, location["branch"], location["outcome"], [])
        for branch, rules in matched.items():
            if any(id(rule) not in seen for rule in rules):
                seen.update(map(id, rules))
                yield location, branch, outcomes.get(branch, "no-result"), rules
    if not seen and not names and fallback:
        yield fallback


def case_candidates(args, transcripts):
    calls = []
    by_call = defaultdict(list)
    for fact in facts(args.directory):
        if (
            fact["kind"] == "CALL"
            and fact["tool"] in {"edit", "write"}
            and not fact.get("internal")
        ):
            calls.append(fact)
        elif fact["kind"] == "RULE" and not fact.get("prior"):
            for ref in fact["trigger"]:
                source = {"file": fact["file"], **ref}
                by_call[(reference(source), ref["id"])].append(
                    (ref["delivery_branch"], fact)
                )
    sessions, names = set(args.session), set(args.delivered)
    return [
        (call["id"], call["tool"], location, branch, outcome, rules)
        for call in calls
        for location, branch, outcome, rules in replay_branches(
            call, by_call, sessions, names, transcripts
        )
    ]


def replay_inputs(chosen, transcripts):
    sources = {
        reference(ref): obj
        for ref, obj in read_references(
            (primary_ref(loc) for _, _, loc, _, _, _ in chosen)
        )
    }
    for call_id, _, location, _, _, _ in chosen:
        ref = primary_ref(location)
        source = sources[reference(ref)]
        block = next(
            b
            for b in blocks(source["message"])
            if b.get("type") == "toolCall" and b["id"] == call_id
        )
        args = block.get("arguments")
        yield ref, transcripts[ref["file"]], args if isinstance(args, dict) else {}


def cases(args):
    manifest = load_json(args.directory / "manifest.json")
    roots = sorted(
        map(Path, manifest["roots"]), key=lambda path: len(path.parts), reverse=True
    )
    transcripts = transcript_index(manifest)
    chosen = case_candidates(args, transcripts)
    inputs = list(replay_inputs(chosen, transcripts))
    requests = [
        matcher_request(tool, arguments, info["cwd"])
        for (_, tool, _, _, _, _), (_, info, arguments) in zip(
            chosen, inputs, strict=True
        )
    ]
    projections = native_projections(requests)
    out = []
    unsupported = empty = 0
    for (_, tool, location, branch, outcome, rules), (
        ref,
        path_info,
        arguments,
    ), projection in zip(chosen, inputs, projections, strict=True):
        cwd = Path(path_info["cwd"])
        paths = set(call_paths(arguments))
        subjects = projection["subjects"] if projection else ()
        if projection:
            paths.update(projection["paths"])
        matches = {
            path: matched
            for path in paths
            if (matched := case_path(path, cwd, roots, args.path))
        }
        unsupported += not paths or bool(
            matches.keys() - {path for path, _, _ in subjects}
        )
        exact = (
            len(paths) == len(subjects) == 1
            and rules
            and all(rule["linkage"] == "exact" for rule in rules)
        )
        delivery = "exact" if exact else "batch" if rules else "unknown"
        delivered = sorted({name for rule in rules for name in rule["rules"]})
        for path, snippet, match_paths in subjects:
            if matched_path := matches.get(path):
                if not snippet:
                    empty += 1
                    continue
                out.append(
                    {
                        "path": matched_path,
                        "paths": match_paths,
                        "snippet": snippet,
                        "source": "tool",
                        "tool": tool,
                        "agent": path_info.get("definition") or path_info["agent"],
                        "outcome": outcome,
                        "branch": branch,
                        "delivery": delivery,
                        "delivered": delivered,
                        "refs": list(
                            {
                                reference(r): r
                                for r in (
                                    *fact_refs(location),
                                    *(r for rule in rules for r in fact_refs(rule)),
                                )
                            }.values()
                        ),
                        "transcript": ref["file"],
                        "line": ref["line"],
                    }
                )
    write_private(args.out, [json_text({"rule_cases": out})])
    print(
        f"{len(out)} cases; {unsupported} unsupported edit/write calls skipped; {empty} empty snippets skipped",
        file=sys.stderr,
    )
