#!/usr/bin/env python3
"""Find dangling references in project guidance. Never edit or run the guidance."""

import argparse
import json
import os
import re
from dataclasses import dataclass
from functools import cached_property
from pathlib import Path
from urllib.parse import unquote

CONTEXT_NAMES = {"AGENTS.md", "CLAUDE.md"}
PROVIDERS = {".omp", ".agent", ".agents", ".claude", ".codex", ".opencode"}
RULE_SUFFIXES = {".md", ".mdc"}
MARKDOWN_SUFFIXES = {".md", ".mdc", ".markdown"}
SKIP_DIRS = {
    "node_modules",
    "vendor",
    "target",
    "dist",
    "build",
    "__pycache__",
    "fixtures",
    "gold",
}
WALK_DOT_DIRS = PROVIDERS | {".github", ".circleci", ".devcontainer"}

CODE = re.compile(r"(?<!`)`([^`]+)`(?!`)")
LINK = re.compile(r"\]\(\s*<?([^\s<>()]+)>?(?:\s+\"[^\"]*\")?\s*\)")
LINK_DEF = re.compile(r"^\s*\[[^\]]+\]:\s*<?([^\s<>]+)")
FENCE = re.compile(r"^ {0,3}(`{3,}|~{3,})")
ATX = re.compile(r"^ {0,3}#{1,6}\s+(.+?)\s*#*\s*$")
SETEXT = re.compile(r"^ {0,3}(?:=+|-+)\s*$")
HTML_ANCHOR = re.compile(
    r"<(?:a\b[^>]*?\b(?:name|id)|[a-z][^>]*?\bid)\s*=\s*[\"']([^\"']+)", re.IGNORECASE
)
URI = re.compile(r"\b(rule|skill)://([\w@~-][\w.@~/-]*(?:#[\w%.-]+)?)")
IMPORT = re.compile(r"(?:^|[ \t])@([^\s`]+)")
MD_NAME = r"(?:[.\w-]+/)*[\w.-]+\.(?:mdc?|markdown)"
HEADING_TITLE = r'(?:[`"“]([^`"”\n]+)[`"”]|((?:(?!\bthe\b)[\w /:()&-]){1,71}))'
PROSE_HEADING = re.compile(
    rf"\bthe\s+{HEADING_TITLE}\s+(?:section|heading)\s+(?:of|in)\s+`?({MD_NAME})\b",
    re.IGNORECASE,
)
PATH_TOKEN = re.compile(r"[.\w-]+(?:/[.\w-]+)*/?")
PATH_SUFFIX = re.compile(r"(?::\d+(?:-\d+)?(?::\d+)?|#L\d+(?:-L\d+)?)$")
BARE_FILE = re.compile(
    r"(?:Dockerfile|Makefile|Justfile|[.\w-]+\.(?:mdc?|rst|txt|toml|jsonc?|ya?ml|rs|py|tsx?|jsx?|sh|sql|lock))$",
    re.IGNORECASE,
)


@dataclass
class Document:
    lines: list[str]
    size: int

    @classmethod
    def read(cls, path):
        data = path.read_bytes()
        return cls(data.decode("utf-8-sig", errors="replace").splitlines(), len(data))

    @cached_property
    def header_end(self):
        if self.lines and self.lines[0] == "---":
            return next(
                (
                    i + 1
                    for i, line in enumerate(self.lines[1:], 1)
                    if line in {"---", "..."}
                ),
                0,
            )
        return 0

    @cached_property
    def fields(self):
        fields = {}
        for i in range(1, self.header_end - 1):
            if match := re.match(r"^([\w-]+):\s*(.*?)\s*$", self.lines[i]):
                value = re.split(r"(?:^|\s)#", match[2], maxsplit=1)[0].strip()
                if not value and self.lines[i + 1].startswith((" ", "\t")):
                    value = self.lines[i + 1].strip()
                fields[match[1]] = value
        return fields

    def field(self, name):
        return self.fields.get(name, "")

    @cached_property
    def prose(self):
        result = []
        fence = ""
        for number, line in enumerate(
            self.lines[self.header_end :], self.header_end + 1
        ):
            marker = FENCE.match(line)
            if fence:
                if (
                    marker
                    and marker[1].startswith(fence)
                    and not line[marker.end() :].strip()
                ):
                    fence = ""
            elif marker:
                fence = marker[1]
            else:
                result.append((number, line))
        return result

    @cached_property
    def anchors(self):
        anchors = set()
        previous = ""
        previous_number = 0
        for number, line in self.prose:
            anchors.update(HTML_ANCHOR.findall(line))
            heading = ATX.match(line)
            underline = not heading and SETEXT.fullmatch(line)
            if heading or (underline and previous and previous_number == number - 1):
                base = slug(heading[1] if heading else previous)
                candidate = base
                suffix = 1
                while candidate in anchors:
                    candidate = f"{base}-{suffix}"
                    suffix += 1
                anchors.add(candidate)
            previous_number = number
            previous = "" if heading or underline else line.strip()
        return anchors


def slug(text):
    text = re.sub(r"\[([^\]]+)\]\([^)]*\)", r"\1", text)
    text = re.sub(r"<[^>]*>|[*`]", "", text)
    return re.sub(r"[^\w\s-]", "", text.casefold().strip()).replace(" ", "-")


def ancestors(start, boundary):
    return (
        start,
        *[parent for parent in start.parents if parent.is_relative_to(boundary)],
    )


def project_files(root):
    for directory, dirs, filenames in os.walk(root):
        dirs[:] = [
            name
            for name in dirs
            if name not in SKIP_DIRS
            and (not name.startswith(".") or name in WALK_DOT_DIRS)
            and not name.startswith("fixture-")
        ]
        yield from (Path(directory) / filename for filename in filenames)


def extra_context(config):
    """The simple block or inline list spelling; not an effective-config evaluator."""
    if not config.is_file():
        return ()
    text = config.read_text(encoding="utf-8", errors="replace")
    block = re.search(
        r"^contextFiles:[^\n]*\n((?:[ \t]+[^\n]*\n?|\n)*)", text, re.MULTILINE
    )
    extra = (
        re.search(
            r"^([ \t]+)extra:[ \t]*(?:\[([^\n]*?)\])?[^\n]*\n?", block[1], re.MULTILINE
        )
        if block
        else None
    )
    if not extra:
        return ()
    values = (
        extra[2].split(",")
        if extra[2] is not None
        else re.findall(
            rf"^{extra[1]}[ \t]*-[ \t]+([^\n#]+)", block[1][extra.end() :], re.MULTILINE
        )
    )
    return tuple(
        name
        for value in values
        if (name := value.strip(" \t'\"")) not in CONTEXT_NAMES
        and BARE_FILE.fullmatch(name)
    )


class Audit:
    def __init__(self, cwd):
        self.cwd = cwd
        self.root = next(
            (path for path in (cwd, *cwd.parents) if (path / ".git").exists()), cwd
        )
        self.home = Path.home()
        self.boundary = self.home if self.root.is_relative_to(self.home) else self.root
        self.agent = Path(
            os.environ.get("PI_CODING_AGENT_DIR") or self.home / ".omp/agent"
        ).expanduser()
        self.docs = {}
        self.guidance = set()
        self.always = set()
        self.scoped = {}
        self.filenames = set()
        self.rules = {}
        self.skills = {}

    def doc(self, path):
        if path not in self.docs:
            self.docs[path] = Document.read(path)
        return self.docs[path]

    def display(self, path):
        return str(
            path.relative_to(self.root) if path.is_relative_to(self.root) else path
        )

    def nonempty(self, path):
        return path.is_file() and any(line.strip() for line in self.doc(path).lines)

    def context_choices(self, directory, native, parents):
        if native and native.parent == directory:
            yield native / "AGENTS.md"
        if directory == self.cwd:
            yield directory / ".claude/CLAUDE.md"
        if directory in parents:
            yield directory / ".agent/AGENTS.md"
            yield directory / ".agents/AGENTS.md"
        if not directory.name.startswith(".") or directory == self.root:
            yield directory / "AGENTS.md"
            yield directory / "CLAUDE.md"

    def context(self):
        parents = ancestors(self.cwd, self.root)
        native = next(
            (
                p / ".omp"
                for p in parents
                if (p / ".omp").is_dir() and any((p / ".omp").iterdir())
            ),
            None,
        )
        if native and self.nonempty(native / "RULES.md"):
            self.always.add(native / "RULES.md")
        extra = extra_context(native / "config.yml") if native else ()
        under_git = (self.root / ".git").exists()
        depth = ancestors(self.cwd, self.boundary)
        context = set()
        for directory in depth:
            if under_git and directory == self.home and directory != self.root:
                continue
            choices = self.context_choices(directory, native, parents)
            if chosen := next((path for path in choices if self.nonempty(path)), None):
                context.add(chosen)
            if not directory.name.startswith(".") or directory == self.root:
                context.update(
                    directory / name
                    for name in extra
                    if self.nonempty(directory / name)
                )
        self.always.update(context)
        for path in context:
            self.imports(path, {path.resolve()}, 5)

    def imports(self, path, seen, remaining):
        if not remaining:
            return
        for _, line in self.doc(path).prose:
            for token in IMPORT.findall(CODE.sub("", line)):
                target = (
                    path.parent / Path(token.rstrip(".,;:!?)]}\"'")).expanduser()
                ).resolve()
                if (
                    target not in seen
                    and target.is_relative_to(self.boundary)
                    and self.nonempty(target)
                ):
                    seen.add(target)
                    self.always.add(target)
                    self.imports(target, seen, remaining - 1)

    def enabled(self, path):
        return (
            self.nonempty(path) and self.doc(path).field("enabled").lower() != "false"
        )

    def rule_catalog(self):
        roots = [self.cwd / ".omp", self.agent]
        roots.extend(
            p / provider
            for p in ancestors(self.cwd, self.root)
            for provider in (".agent", ".agents")
        )
        roots.extend((self.home / ".agent", self.home / ".agents", self.root))
        for base in roots:
            for path in sorted((base / "rules").glob("*")):
                if path.suffix not in RULE_SUFFIXES or not self.enabled(path):
                    continue
                if (
                    path.stem not in self.rules
                    and base.is_relative_to(self.root)
                    and base != self.root
                    and self.is_sticky_rule(path)
                ):
                    self.always.add(path)
                self.rules.setdefault(path.stem, path)
                if base.is_relative_to(self.root):
                    self.guidance.add(path)
                    self.scoped[path] = path
        if self.nonempty(user_sticky := self.agent / "RULES.md"):
            self.rules.setdefault("RULES", user_sticky)
        for path in self.always:
            if path.name == "RULES.md":
                self.rules.setdefault("RULES@project", path)

    def is_sticky_rule(self, path):
        doc = self.doc(path)
        return doc.field("alwaysApply").lower() == "true" and not any(
            doc.field(key) not in {"", "[]", '""', "''", "null"}
            for key in ("condition", "astCondition", "question", "ttsr_trigger")
        )

    def skill_catalog(self):
        project = [
            self.cwd / provider
            for provider in (
                ".omp",
                ".claude",
                ".agent",
                ".agents",
                ".codex",
                ".opencode",
            )
        ]
        project.append(self.root)
        plugins = self.home / ".omp/plugins/node_modules"
        roots = [
            *project,
            self.agent,
            self.home / ".agent",
            self.home / ".agents",
            *plugins.glob("*"),
            *plugins.glob("@*/*"),
        ]
        for base in roots:
            for path in sorted((base / "skills").glob("*/SKILL.md")):
                if not self.enabled(path):
                    continue
                name = self.doc(path).field("name").strip("'\"") or path.parent.name
                self.skills.setdefault(name, path)
                if base in project:
                    self.add_skill(path)

    def add_skill(self, path):
        for doc in path.parent.rglob("*.md"):
            if doc.is_file():
                self.guidance.add(doc)
                self.scoped[doc] = path

    def catalog(self, files):
        self.rule_catalog()
        self.skill_catalog()
        for path in files:
            parent = path.parent
            self.filenames.add(path.name)
            if (
                path not in self.scoped
                and path.name == "SKILL.md"
                and parent.parent.name == "skills"
                and parent.parent.parent.name in PROVIDERS
                and self.enabled(path)
            ):
                self.add_skill(path)
            if (
                path.name in CONTEXT_NAMES
                or (
                    path.suffix in RULE_SUFFIXES
                    and parent.name in {"rules", "commands", "agents"}
                    and parent.parent.name in PROVIDERS
                )
                or (
                    parent.name == ".omp"
                    and path.name in {"RULES.md", "WATCHDOG.md", "SYSTEM.md"}
                )
            ) and path.is_file():
                self.guidance.add(path)
                if parent.name == "rules" and self.enabled(path):
                    self.scoped[path] = path
        self.guidance.update(self.always)

    def repo_path(self, text, source):
        name = PATH_SUFFIX.sub("", text)
        if (
            not PATH_TOKEN.fullmatch(name)
            or name in {".", ".."}
            or name.startswith("../")
        ):
            return None
        if name in self.filenames:
            return None
        root_entry = name.split("/", 1)[0]
        if (
            name.startswith(("./", ".omp/"))
            or BARE_FILE.fullmatch(name.rsplit("/", 1)[-1])
            or ("/" in name and (self.root / root_entry).is_dir())
        ):
            return name if self.local_path(name, source) is None else None
        return None

    def local_path(self, name, source, *, relative_only=False):
        path = Path(name)
        if path.is_absolute():
            return None
        bases = (
            (source.parent,)
            if relative_only or name.startswith(("./", "../"))
            else (source.parent, self.cwd, self.root)
        )
        return next(
            (base / path for base in bases if self.local_file(base / path)), None
        )

    def local_file(self, path):
        return path.exists() and path.resolve().is_relative_to(self.boundary)

    def uri_path(self, kind, value):
        name, _, suffix = value.partition("/")
        if kind == "rule":
            return self.rules.get(name) if not suffix else None
        skill = self.skills.get(name)
        if not skill or not suffix:
            return skill
        target = skill.parent / suffix
        return (
            target
            if target.resolve().is_relative_to(skill.parent.resolve())
            and target.exists()
            else None
        )

    def anchors_for(self, path):
        return (
            self.doc(path).anchors
            if path and path.is_file() and path.suffix in MARKDOWN_SUFFIXES
            else ()
        )

    def uri_leads(self, line):
        for kind, token in URI.findall(line):
            value = token.rstrip("./")
            target, _, fragment = value.partition("#")
            found = self.uri_path(kind, target)
            if not found:
                yield "dangling-uri", f"{kind}://{value}"
            elif fragment and unquote(fragment) not in self.anchors_for(found):
                yield "dangling-anchor", f"{kind}://{value}"

    def missing_anchors(self, path, line, wrapped):
        links = LINK.findall(line)
        if definition := LINK_DEF.match(line):
            links.append(definition[1])
        for link in links:
            name, _, fragment = link.partition("#")
            name = unquote(name)
            if (not name and not fragment) or (
                name
                and (
                    "://" in name
                    or name.startswith("//")
                    or Path(name).suffix.lower() not in MARKDOWN_SUFFIXES
                )
            ):
                continue
            if name.startswith("/"):
                target = self.root / name[1:]
                found = (
                    target
                    if target.resolve().is_relative_to(self.root) and target.is_file()
                    else None
                )
            else:
                found = (
                    self.local_path(name, path, relative_only=True) if name else path
                )
            if (name and found is None) or (
                fragment and unquote(fragment) not in self.anchors_for(found)
            ):
                yield link
        for match in PROSE_HEADING.finditer(wrapped):
            if match.start() < len(line):
                heading, name = slug(match[1] or match[2]), match[3]
                if heading not in self.anchors_for(self.local_path(name, path)):
                    yield f"{name}#{heading}"

    def references(self, path, line, wrapped):
        yield from self.uri_leads(line)
        yield from (
            ("dangling-anchor", target)
            for target in self.missing_anchors(path, line, wrapped)
        )
        for match in CODE.finditer(line):
            if repo_path := self.repo_path(match[1], path):
                yield "dangling-path", repo_path

    def guidance_leads(self, path):
        document = self.doc(path)
        for number, source in document.prose:
            if not (line := source.strip()):
                continue
            following = (
                document.lines[number].strip() if number < len(document.lines) else ""
            )
            wrapped = (
                f"{line} {following}" if following and following[0].islower() else line
            )
            for kind, target in self.references(path, line, wrapped):
                yield {"line": number, "kind": kind, "text": line, "target": target}

    def skill_root_leads(self):
        skills = {home for home in self.scoped.values() if home.name == "SKILL.md"}
        for skill in sorted(skills):
            for entry in sorted(skill.parent.iterdir()):
                if entry.is_file() and entry.name != "SKILL.md":
                    yield (
                        self.display(entry),
                        {
                            "line": 0,
                            "kind": "skill-root-file",
                            "text": f"{entry.name} sits beside SKILL.md; "
                            "move it into references/, scripts/ or assets/",
                        },
                    )

    def report(self):
        self.context()
        self.catalog(project_files(self.root))
        result = []
        for path in self.guidance:
            leads = list(self.guidance_leads(path))
            entry = {"path": self.display(path), "leads": leads}
            if path in self.always:
                doc = self.doc(path)
                entry["size"] = {"lines": len(doc.lines), "bytes": doc.size}
            if leads or "size" in entry:
                result.append(entry)
        entries = {entry["path"]: entry for entry in result}
        for path, lead in self.skill_root_leads():
            entry = entries.setdefault(path, {"path": path, "leads": []})
            entry["leads"].insert(0, lead)
        return sorted(entries.values(), key=lambda entry: entry["path"])


HELP = """\
Scope: project guidance only. The root is the session directory; inside a
checkout, the whole checkout is scanned. Build, vendor, cache and eval fixture
directories are skipped; directory symlinks are not walked except conventional
skill roots.

Sizes: raw lines/bytes of always-loaded files: one conventional context file per
ancestor depth, project contextFiles.extra lists and local @ imports, the nearest
nonempty .omp's RULES.md, and untriggered rules with literal alwaysApply: true.
This is static discovery, not effective omp config; provider overrides, plugins,
profile overlays and containment dedup can differ.

Leads: dangling local Markdown fragments and named sections, skill:// and rule://
names missing from conventional project/user stores, and literal backticked
paths that do not exist. External links, globs, API routes and backticked
parent-relative paths are skipped, as are fenced examples and frontmatter.
Project skills report every file beside SKILL.md (line 0): a skill root holds
only SKILL.md and folders.

Leads are not verdicts. Exit 0 even when leads exist; usage or tool failures are
nonzero. No files are modified, no guidance is executed, no models are called.
"""


def main():
    parser = argparse.ArgumentParser(
        description="List always-loaded sizes and dangling references in project guidance.",
        epilog=HELP,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument(
        "--root",
        type=Path,
        default=Path.cwd(),
        help="session working directory (default: current directory)",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="emit a JSON object with root and per-file sizes/leads",
    )
    args = parser.parse_args()
    root = args.root.expanduser().resolve()
    if not root.is_dir():
        parser.error(f"not a directory: {root}")
    audit = Audit(root)
    files = audit.report()
    if args.json:
        print(json.dumps({"root": str(audit.root), "files": files}, indent=2))
        return
    print(f"Guidance audit leads (not verdicts) — {audit.root}")
    for entry in files:
        size = entry.get("size")
        suffix = f" ({size['lines']} lines, {size['bytes']} bytes)" if size else ""
        print(f"\n{entry['path']}{suffix}")
        for lead in entry["leads"]:
            target = f" → {lead['target']}" if "target" in lead else ""
            text = " ".join(lead["text"].splitlines())
            print(f"  {lead['line']} [{lead['kind']}] {text}{target}")


if __name__ == "__main__":
    main()
