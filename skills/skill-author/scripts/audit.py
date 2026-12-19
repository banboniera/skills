#!/usr/bin/env python3
"""Check guidance structure and links without executing the guidance."""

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
RULE_SUFFIXES = (".md", ".mdc")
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

CODE = re.compile(r"(?<!`)(`+)(?!`)(.+?)(?<!`)\1(?!`)")
LINK = re.compile(r"\]\(\s*<?([^\s<>()]+)>?(?:\s+\"[^\"]*\")?\s*\)")
LINK_DEF = re.compile(r"^\s*\[[^\]]+\]:\s*<?([^\s<>]+)")
FENCE = re.compile(r"^ {0,3}(`{3,}|~{3,})")
ATX = re.compile(r"^ {0,3}#{1,6}\s+(.+?)\s*#*\s*$")
SETEXT = re.compile(r"^ {0,3}(?:=+|-+)\s*$")
HTML_ANCHOR = re.compile(
    r"<(?:a\b[^>]*?\b(?:name|id)|[a-z][^>]*?\bid)\s*=\s*[\"']([^\"']+)", re.IGNORECASE
)
# Do not backtrack to a shorter name before a placeholder such as /<skill>.
URI = re.compile(r"\b(rule|skill)://([\w@~-][\w.@~%/-]*+(?:#[\w%.-]+)?)(?![<{$*])")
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
                value = match[2]
                if value.startswith(("'", '"')):
                    value = value[: value.rfind(value[0]) + 1]
                else:
                    value = re.split(r"(?:^|\s)#", value, maxsplit=1)[0].strip()
                if not value or value.rstrip("+-") in {"|", ">"}:
                    value = ""
                    for j in range(i + 1, self.header_end - 1):
                        continuation = self.lines[j]
                        if not continuation.strip():
                            continue
                        if continuation.startswith((" ", "\t")):
                            value = continuation.strip()
                        break
                elif value in {"null", "~"}:
                    value = ""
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


def project_dirs(root):
    """Yield (directory, filenames) for the pruned project walk."""
    for directory, dirs, filenames in os.walk(root):
        parent = Path(directory)
        dirs[:] = [
            name
            for name in dirs
            if name not in SKIP_DIRS
            and not (parent.name == ".omp" and name == "evals")
            and (not name.startswith(".") or name in WALK_DOT_DIRS)
            and not name.startswith("fixture-")
        ]
        yield parent, filenames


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
        self.profile = self.root / "omp"
        self.bench = self.root / "bench/references"
        self.boundary = self.home if self.root.is_relative_to(self.home) else self.root
        self.agent = Path(
            os.environ.get("PI_CODING_AGENT_DIR") or self.home / ".omp/agent"
        ).expanduser()
        self.docs = {}
        self.guidance = set()
        self.always = set()
        self.missing_imports = {}
        self.bundles = {}
        self.misplaced = set()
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

    @cached_property
    def native(self):
        for parent in ancestors(self.cwd, self.root):
            directory = parent / ".omp"
            if directory.is_dir() and any(directory.iterdir()):
                return directory
        return None

    def context(self):
        parents = ancestors(self.cwd, self.root)
        native = self.native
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
        seen = {}
        for path in context:
            self.imports(path, seen, 5)

    def import_targets(self, path):
        for number, line in self.doc(path).prose:
            if "@" not in line:
                continue
            for raw in IMPORT.findall(CODE.sub("`", line)):
                token = raw.rstrip(".,;:!?)]}\"'")
                if token in {"", "~"} or "\0" in token:
                    continue
                target = (
                    self.home / token[2:]
                    if token.startswith("~/")
                    else path.parent / token
                ).resolve()
                if not target.is_relative_to(self.boundary):
                    continue
                if target.is_file():
                    yield target
                elif self.looks_like_import(token, target):
                    self.missing_imports.setdefault((path, number), {})[token] = None

    @staticmethod
    def looks_like_import(token, target):
        # Follow actual files of any name, but don't flag handles or @org/team.
        name = token.removeprefix("~/").lstrip("/")
        return PATH_TOKEN.fullmatch(name) and (
            token.startswith(("./", "../", "/", "~/"))
            or BARE_FILE.fullmatch(name.rsplit("/", 1)[-1])
            or ("/" in name and (target.suffix or target.parent.is_dir()))
        )

    def imports(self, path, seen, remaining):
        if remaining <= seen.get(path, 0):
            return
        seen[path] = remaining
        for target in self.import_targets(path):
            if self.nonempty(target):
                self.always.add(target)
                self.imports(target, seen, remaining - 1)

    def enabled(self, path):
        return (
            self.nonempty(path) and self.doc(path).field("enabled").lower() != "false"
        )

    def rule_catalog(self):
        roots = [self.native or self.cwd / ".omp", self.profile, self.agent]
        roots.extend(
            p / provider
            for p in ancestors(self.cwd, self.root)
            for provider in (".agent", ".agents")
        )
        roots.extend((self.home / ".agent", self.home / ".agents", self.root))
        for base in roots:
            local = base.is_relative_to(self.root)
            for path in sorted((base / "rules").glob("*")):
                if path.suffix not in RULE_SUFFIXES or not self.enabled(path):
                    continue
                if (
                    path.stem not in self.rules
                    and local
                    and base not in (self.root, self.profile)
                    and self.is_sticky_rule(path)
                ):
                    self.always.add(path)
                self.rules.setdefault(path.stem, path)
                if local:
                    self.guidance.add(path)
        for base in (self.profile, self.agent):
            if self.nonempty(user_sticky := base / "RULES.md"):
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
        # Treat the checkout's own skills/ as a custom source, then conventional
        # providers in priority order. Plugin directory names approximate identities.
        plugins = self.home / ".omp/plugins/node_modules"
        strict = [
            self.root,
            self.native or self.cwd / ".omp",
            self.profile,
            self.agent,
            *sorted(plugins.glob("*")),
            *sorted(plugins.glob("@*/*")),
        ]
        roots = [
            *strict,
            self.cwd / ".claude",
            self.cwd / ".agent",
            self.cwd / ".agents",
            self.home / ".agent",
            self.home / ".agents",
            self.cwd / ".codex",
            self.cwd / ".opencode",
        ]
        variants = {}
        for index, base in enumerate(roots):
            for path in sorted((base / "skills").glob("*/SKILL.md")):
                if not self.enabled(path):
                    continue
                if base in (self.root, self.profile) or base.parent == self.cwd:
                    self.add_skill(path)
                doc = self.doc(path)
                if index < len(strict) and not doc.field("description").strip("'\" "):
                    continue
                name = doc.field("name").strip("'\"") or path.parent.name
                if "/" in name or "\\" in name:
                    continue
                copies = variants.setdefault(name, [])
                if doc.lines in copies:
                    continue
                copies.append(doc.lines)
                self.skills[self.skill_key(base, name)] = path

    def skill_key(self, base, name):
        if name not in self.skills:
            return name
        namespace = {".omp": "native", ".agent": "agents"}.get(
            base.name, base.name.removeprefix(".")
        )
        namespace = re.sub(r"[^\w-]+", "-", namespace).strip("-") or "omp-plugins"
        alias = key = f"{namespace}/{name}"
        index = 2
        while key in self.skills:
            key = f"{alias}~{index}"
            index += 1
        return key

    def add_skill(self, path):
        for parent, filenames in project_dirs(path.parent):
            for filename in filenames:
                doc = parent / filename
                if doc.suffix == ".md" and doc.is_file():
                    self.guidance.add(doc)
                    self.bundles[doc] = path

    def local_skill(self, path):
        if path in self.bundles or not path.is_file():
            return
        for directory in path.parents:
            if directory == self.root:
                return
            if directory.name != "skills" or (
                directory.parent not in (self.root, self.profile)
                and directory.parent.name not in PROVIDERS
            ):
                continue
            if self.doc(path).field("enabled").lower() != "false":
                if directory == path.parent.parent:
                    self.add_skill(path)
                else:
                    self.misplaced.add(path)
            return

    def catalog(self, files):
        self.rule_catalog()
        self.skill_catalog()
        for path in files:
            parent = path.parent
            if path.name == "SKILL.md":
                self.local_skill(path)
            if (
                path.name in CONTEXT_NAMES
                or (
                    path.suffix in RULE_SUFFIXES
                    and parent.name in {"rules", "commands", "agents", "extensions"}
                    and (
                        parent.parent.name in PROVIDERS or parent.parent == self.profile
                    )
                )
                or (
                    (parent.name == ".omp" or parent == self.profile)
                    and path.name in {"RULES.md", "WATCHDOG.md", "SYSTEM.md"}
                )
                or (parent == self.bench and path.suffix == ".md")
            ) and path.is_file():
                self.guidance.add(path)
        self.guidance.update(self.always)

    def repo_path(self, text, source, *, portable):
        # Portable guidance often names config files in the consumer's checkout.
        if portable and ("/" not in text or text.startswith(".omp/")):
            return None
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
        segment, _, resource = suffix.partition("/")
        alias = f"{name}/{segment}"
        if alias in self.skills:
            name, suffix = alias, resource
        skill = self.skills.get(name)
        if not skill or not suffix:
            return skill
        decoded = unquote(suffix)
        relative = Path(decoded)
        if "\0" in decoded or relative.is_absolute() or ".." in relative.parts:
            return None
        target = skill.parent / relative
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
            value = token if token.endswith("/..") else token.rstrip(".")
            target, _, fragment = value.partition("#")
            found = self.uri_path(kind, target)
            if not found:
                yield "dangling-uri", f"{kind}://{value}"
            elif fragment and unquote(fragment) not in self.anchors_for(found):
                yield "dangling-anchor", f"{kind}://{value}"

    def link_target(self, path, name):
        if not name:
            return path
        if not name.startswith("/"):
            return self.local_path(name, path, relative_only=True)
        target = self.root / name[1:]
        if target.is_file() and target.resolve().is_relative_to(self.root):
            return target
        return None

    def link_leads(self, path, line):
        prose = CODE.sub("`", line)
        links = LINK.findall(prose)
        if definition := LINK_DEF.match(prose):
            links.append(definition[1])
        for link in links:
            name, _, fragment = link.partition("#")
            name = unquote(name)
            if (not name and not fragment) or re.match(r"^(?:[\w+.-]+:|//)", name):
                continue
            suffix = Path(name).suffix.lower()
            markdown = not name or suffix in MARKDOWN_SUFFIXES
            if not markdown and not (path in self.bundles and suffix):
                continue
            found = self.link_target(path, name)
            if found is None:
                yield "dangling-path", link
            elif (
                markdown
                and fragment
                and unquote(fragment) not in self.anchors_for(found)
            ):
                yield "dangling-anchor", link

    def heading_leads(self, path, number, line):
        lines = self.doc(path).lines
        following = lines[number].strip() if number < len(lines) else ""
        wrapped = (
            f"{line} {following}" if following and following[0].islower() else line
        )
        for match in PROSE_HEADING.finditer(wrapped):
            if match.start() < len(line):
                heading, name = slug(match[1] or match[2]), match[3]
                if heading not in self.anchors_for(self.local_path(name, path)):
                    yield "dangling-anchor", f"{name}#{heading}"

    def references(self, path, number, line, *, portable):
        for token in self.missing_imports.get((path, number), ()):
            yield "dangling-path", token
        if "://" in line:
            yield from self.uri_leads(line)
        if "]" in line:
            yield from self.link_leads(path, line)
        if "the" in line.lower():
            yield from self.heading_leads(path, number, line)
        if "`" in line:
            for match in CODE.finditer(line):
                if repo_path := self.repo_path(match[2], path, portable=portable):
                    yield "dangling-path", repo_path

    def guidance_leads(self, path):
        document = self.doc(path)
        portable = (
            path in self.bundles
            or path.is_relative_to(self.profile)
            or path.parent == self.bench
        )
        for number, source in document.prose:
            if not (line := source.strip()):
                continue
            for kind, target in self.references(path, number, line, portable=portable):
                yield {"line": number, "kind": kind, "text": line, "target": target}

    def skill_root_leads(self):
        for path in self.misplaced:
            yield (
                self.display(path),
                {
                    "line": 0,
                    "kind": "skill-layout",
                    "text": "Conventional discovery expects skills/<name>/SKILL.md",
                },
            )
        for skill in set(self.bundles.values()):
            doc = self.doc(skill)
            problems = []
            if not doc.header_end:
                problems.append("missing or unclosed frontmatter")
            else:
                name = doc.field("name").strip("'\"")
                if name and name != skill.parent.name:
                    problems.append("name differs from directory")
                if not doc.field("description").strip("'\" "):
                    problems.append("missing description")
                if not any(line.strip() for line in doc.lines[doc.header_end :]):
                    problems.append("empty skill body")
            if problems:
                yield (
                    self.display(skill),
                    {
                        "line": 1,
                        "kind": "skill-structure",
                        "text": "; ".join(problems),
                    },
                )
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

    def report(self, selected=None):
        self.context()
        files = []
        for parent, filenames in project_dirs(self.root):
            # Bare references can name any file, not just guidance.
            self.filenames.update(filenames)
            files.extend(
                parent / name for name in filenames if name.endswith(RULE_SUFFIXES)
            )
        self.catalog(files)
        paths = self.guidance
        if selected is not None:
            paths = paths.intersection(self.root / name for name in selected)
        entries = {}
        for path in paths:
            leads = list(self.guidance_leads(path))
            if selected is None and not leads and path not in self.always:
                continue
            name = self.display(path)
            entry = {"path": name, "leads": leads}
            if path in self.always:
                doc = self.doc(path)
                entry["size"] = {"lines": len(doc.lines), "bytes": doc.size}
            entries[name] = entry
        for path, lead in self.skill_root_leads():
            if selected is not None and path not in selected:
                continue
            entry = entries.setdefault(path, {"path": path, "leads": []})
            entry["leads"].insert(0, lead)
        return sorted(entries.values(), key=lambda entry: entry["path"])


HELP = """\
Scope
The audit checks only project guidance. It scans the session directory or,
inside a checkout, the whole checkout, including the source profile in omp/
and guidance in bench/references/.
The walk skips build, vendor, cache, fixtures and .omp/evals directories.
It follows directory symlinks only for known roots.
The audit never modifies files, executes guidance or calls models.

File selection
Use --files to report only selected files, including those with no leads.
The audit still resolves references against the full catalog.
Missing or unscanned paths are errors.
Omit --files to check other files for broken references to a changed target.

Context sizes
Raw line and byte counts cover files identified as always loaded:
  - One conventional context file per ancestor level
  - Project contextFiles.extra lists and local @ imports
  - RULES.md in the nearest nonempty .omp directory
  - Untriggered rules with literal alwaysApply: true
Static discovery may differ from the effective omp configuration because of
provider overrides, plugins, profile overlays or containment deduplication.

Reference leads
The audit checks for broken references in:
  - Local Markdown links, fragments and named sections
  - File-like @ imports in selected context (up to five hops)
  - Literal backticked paths
  - skill:// and rule:// references to conventional project and user stores
The audit makes no live lookups. It estimates skill aliases from differing
copies. The checkout's skills/ directory takes precedence.

The audit skips external links, globs, API routes, fenced examples and
backticked parent-relative paths. In portable guidance, it also skips
backticked bare filenames and backticked .omp/ paths.
Use links for exact local file checks.

Project skills
The audit checks layout, simple frontmatter, body and resource links.
It does not validate YAML. Line 0 marks a layout lead, including files
beside SKILL.md. Confirm discovery in the intended environment.

Exit status
Leads are not verdicts. Exit 0 even with leads; nonzero on usage or tool errors.
"""


def checkout_path(value):
    path = Path(value)
    if path.is_absolute() or ".." in path.parts:
        msg = f"expected a checkout-relative path without '..': {value}"
        raise argparse.ArgumentTypeError(msg)
    return str(path)


def main():
    parser = argparse.ArgumentParser(
        description="List context sizes, skill structure issues and dangling references.",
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
    parser.add_argument(
        "--files",
        nargs="+",
        action="extend",
        type=checkout_path,
        metavar="PATH",
        help="report exact checkout-relative guidance paths, including clean files",
    )
    args = parser.parse_args()
    root = args.root.expanduser().resolve()
    if not root.is_dir():
        parser.error(f"not a directory: {root}")
    audit = Audit(root)
    selected = set(args.files) if args.files else None
    files = audit.report(selected)
    if selected:
        missing = selected.difference(entry["path"] for entry in files)
        if missing:
            parser.error(
                f"not scanned: {', '.join(sorted(missing))}\n"
                f"Audit root: {audit.root}\n"
                "Check --root and pass guidance paths relative to the audit root. "
                "Use format-specific checks for files outside the audit scope."
            )
    if args.json:
        print(json.dumps({"root": str(audit.root), "files": files}, indent=2))
        return
    print(f"Guidance audit leads (not verdicts) — {audit.root}")
    for entry in files:
        size = entry.get("size")
        suffix = f" ({size['lines']} lines, {size['bytes']} bytes)" if size else ""
        if selected and not entry["leads"]:
            suffix += " (no leads)"
        print(f"\n{entry['path']}{suffix}")
        for lead in entry["leads"]:
            target = f" → {lead['target']}" if "target" in lead else ""
            text = " ".join(lead["text"].splitlines())
            print(f"  {lead['line']} [{lead['kind']}] {text}{target}")


if __name__ == "__main__":
    main()
