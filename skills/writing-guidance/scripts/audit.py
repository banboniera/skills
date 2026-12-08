#!/usr/bin/env python3
"""Find static leads for a project guidance review. Never edit or run the guidance."""

import argparse
import ast
import bisect
import json
import os
import re
from collections import defaultdict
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
SOURCE_SUFFIXES = {
    ".rs",
    ".py",
    ".ts",
    ".tsx",
    ".js",
    ".jsx",
    ".go",
    ".java",
    ".cs",
    ".c",
    ".h",
    ".cpp",
    ".hpp",
    ".swift",
    ".kt",
}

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
EVAL_HEADING = re.compile(
    rf"\b(?:the|under)\s+{HEADING_TITLE}\s+(?:heading|section)\b", re.IGNORECASE
)
EVAL_PHRASE = re.compile(
    r"\b(?:quote|phrase|wording|guidance says)(?:\s+the)?(?:\s+exact)?(?:\s+(?:phrase|wording))?\s*:?\s*[`\"“]([^`\"”\n]+)[`\"”]",
    re.IGNORECASE,
)
MD_FRAGMENT = re.compile(rf"\b{MD_NAME}#([\w%.-]+)\b", re.IGNORECASE)
JSON_STR = r'"(?:[^"\\]|\\.)*"'
JSON_TOKEN = re.compile(rf"(?P<key>{JSON_STR})\s*:|(?P<value>{JSON_STR})|[{{}}\[\],]")
EVAL_FIELDS = {
    "prompt",
    "baseline_prompt",
    "prior_prompts",
    "expectations",
    "criteria",
    "criterion",
    "checks",
}
NON_PROSE_FIELDS = {"run", "setup", "fixture", "path", "id"}

AUTHORITY = re.compile(
    r"(?i:\b(?:laws?|regulations?|statutes?|compliance|legal (?:requirements?|obligations?|mandates?|reasons)|legally required)\b)"
    r"|(?i:\brequired by\s+(?:the\s+)?)[`*]?[A-Z][\w.-]+"
)
CITATION = re.compile(
    r"https?://|\]\((?!#)[^)]*\)|\[[^\]]+\]\[[^\]]+\]|\bsource\s*:\s*\S|"
    r"\b(?:ISO(?:/IEC)?|RFC|NIST SP|CFR|U\.S\.C\.)\s+\d|"
    r"\b(?:law|act|article|regulation|statute)\s+(?:\([^)]*\)\s*)?(?:no\.\s*)?\d",
    re.IGNORECASE,
)
HARNESS = re.compile(
    r"\b(?:rules?\b[^.;!?]{0,70}\b(?:fire|fires|arrive|arrives|injects?|is injected|are injected)|"
    r"(?:context(?: files?)?|skills?|rules?|AGENTS\.md|omp)\b[^.;!?]{0,60}\bloads?\s+into|"
    r"subagents?\s+(?:(?:do not|never|normally|only|always|can|cannot|still)\s+)?(?:sees?|receives?|inherits?|gets?)|"
    r"[a-z]*(?:interruptMode|repeatMode)|ttsr\.[\w.]+|ttsr (?:rules? )?(?:fires?|arrives?|injects?|runs?|starts?))\b",
    re.IGNORECASE,
)
APPROVAL = re.compile(
    r"\b(?:needs?|requires?|gets?|obtain|with|without|must (?:ask for|have))\s+"
    r"(?:(?:the|explicit|user(?:[\u2019']s)?|owner(?:[\u2019']s)?)\s+)*approval\b|"
    r"\b(?:without asking|ask first|ask (?:the user )?before|may restart|allowed to|"
    r"(?:only|unless) (?:when |if )?(?:the )?user (?:explicitly )?(?:approves|asks|authorizes))\b",
    re.IGNORECASE,
)
TIME = re.compile(
    r"(?<![\w/-])(?:currently|for now|new|recently|until further notice)\b(?![-(])",
    re.IGNORECASE,
)

TERM = re.compile(r"[.\w-]+(?:[/.:][.\w-]+)*")
STRONG = re.compile(r"[a-z][A-Z]|[a-z0-9]_[a-z0-9]|::|[\w.-]/[\w.-]")
MIN_WORD_LENGTH = 6
MIN_SHARED_WORDS = 2
STOP_WORDS = frozenset(
    {
        "already",
        "always",
        "another",
        "before",
        "between",
        "changes",
        "changing",
        "change",
        "command",
        "contains",
        "context",
        "current",
        "default",
        "example",
        "existing",
        "failure",
        "following",
        "guidance",
        "instead",
        "matching",
        "module",
        "names",
        "never",
        "output",
        "project",
        "renamed",
        "replace",
        "repository",
        "required",
        "review",
        "script",
        "section",
        "selected",
        "settings",
        "should",
        "skills",
        "source",
        "target",
        "tests",
        "theirs",
        "through",
        "trigger",
        "unless",
        "verify",
        "whether",
        "without",
        "writing",
    }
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
        if not self.header_end:
            return {}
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
            if heading or (
                previous and previous_number == number - 1 and SETEXT.fullmatch(line)
            ):
                base = slug(heading[1] if heading else previous)
                candidate = base
                suffix = 1
                while candidate in anchors:
                    candidate = f"{base}-{suffix}"
                    suffix += 1
                anchors.add(candidate)
            previous_number, previous = (
                number,
                "" if heading or SETEXT.fullmatch(line) else line.strip(),
            )
        return anchors


def slug(text):
    text = re.sub(r"\[([^\]]+)\]\([^)]*\)", r"\1", text)
    text = re.sub(r"<[^>]*>|[*`]", "", text)
    return re.sub(r"[^\w\s-]", "", text.casefold().strip()).replace(" ", "-")


def normalized(text):
    return " ".join(text.replace("`", "").casefold().split())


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


def source_comments(path):
    suffix = path.suffix
    if suffix not in SOURCE_SUFFIXES or path.is_symlink() or not path.is_file():
        return
    text = path.read_text(encoding="utf-8", errors="replace")
    if suffix == ".py":
        try:
            tree = ast.parse(text)
        except SyntaxError, ValueError:
            return
        for node in ast.walk(tree):
            if isinstance(
                node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)
            ) and (doc := ast.get_docstring(node)):
                yield doc
        return
    if suffix == ".rs":
        pattern = r"^\s*//(?:!|/(?!/))([^\n]*)|/\*(?:!|\*(?!\*))([\s\S]*?)\*/"
    elif suffix == ".go":
        pattern = r"^\s*// ?([^\n]*)"
    else:
        pattern = r"^\s*///([^\n]*)|/\*\*(?!\*)([\s\S]*?)\*/"
    yield from (
        match[match.lastindex] for match in re.finditer(pattern, text, re.MULTILINE)
    )


def terms(text):
    for token in TERM.finditer(text):
        word = token[0].strip(".-")
        key = word.casefold()
        strong = bool(STRONG.search(word))
        if strong or (
            key.isalpha() and len(key) >= MIN_WORD_LENGTH and key not in STOP_WORDS
        ):
            yield key, strong


def eval_strings(path):
    text = path.read_text(encoding="utf-8-sig", errors="replace")
    if path.suffix not in {".json", ".jsonl"}:
        yield from Document(text.splitlines(), 0).prose
        return
    newlines = [match.start() for match in re.finditer("\n", text)]
    active = [False]
    field = False
    for token in JSON_TOKEN.finditer(text):
        if token["key"]:
            name = json.loads(token["key"])
            field = name in EVAL_FIELDS or (active[-1] and name not in NON_PROSE_FIELDS)
        elif token["value"]:
            if field:
                yield (
                    bisect.bisect_left(newlines, token.start()) + 1,
                    json.loads(token["value"]),
                )
        elif token[0] in "{[":
            active.append(field)
        elif token[0] in "}]":
            if len(active) > 1:
                active.pop()
        else:
            field = active[-1]


def eval_mentions(text):
    yield from (
        (match[1] or match[2], "heading") for match in PROSE_HEADING.finditer(text)
    )
    for match in EVAL_HEADING.finditer(text):
        title = match[1] or match[2]
        if match[1] or not title.islower() or " " in title:
            yield title, "heading"
    yield from ((match[1], "phrase") for match in EVAL_PHRASE.finditer(text))
    yield from ((match[1], "anchor") for match in MD_FRAGMENT.finditer(text))
    yield from (
        (target[1:], "anchor")
        for target in LINK.findall(text)
        if target.startswith("#")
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
        self.eval_files = []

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
            is_eval = ".omp/evals/" in self.display(path) and path.suffix in {
                ".json", ".jsonl", ".md", ".txt", ".yaml", ".yml"
            }  # fmt: skip
            if is_eval and path.is_file():
                self.eval_files.append(path)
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
            if not fragment or (
                name
                and (
                    "://" in name
                    or name.startswith("//")
                    or Path(name).suffix.lower() not in MARKDOWN_SUFFIXES
                )
            ):
                continue
            found = self.local_path(name, path, relative_only=True) if name else path
            if unquote(fragment) not in self.anchors_for(found):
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

    def placement_index(self, files):
        needed = {
            key
            for path in self.always
            for _, line in self.doc(path).prose
            for key, _ in terms(line)
        }
        index = defaultdict(set)
        for path in set(files) | self.scoped.keys() if needed else ():
            if path in self.always:
                continue
            home = self.scoped.get(path)
            if home:
                doc = self.doc(path)
                snippets = (doc.field("description"), *(line for _, line in doc.prose))
            else:
                snippets = source_comments(path)
                home = path
            for snippet in snippets:
                for key, _ in terms(snippet):
                    if key in needed:
                        index[key].add(home)
        return index

    def placement(self, line, index):
        if ATX.match(line) or URI.search(line) or LINK.search(line):
            return None
        matches = defaultdict(dict)
        for key, strong in terms(line):
            if len(homes := index.get(key, ())) == 1:
                matches[next(iter(homes))][key] = strong
        plausible = [
            path
            for path, hits in matches.items()
            if any(hits.values()) or len(hits) >= MIN_SHARED_WORDS
        ]
        if len(plausible) == 1:
            return self.display(plausible[0])
        return None

    def guidance_leads(self, path, index):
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
            prose = CODE.sub(lambda match: " " * len(match[0]), wrapped)
            authority = AUTHORITY.search(wrapped)
            if (
                authority
                and authority.start() < len(line)
                and not (
                    CITATION.search(wrapped)
                    or (
                        following.startswith(("[", "Source:", "https://", "http://"))
                        and CITATION.search(following)
                    )
                )
            ):
                yield {
                    "line": number,
                    "kind": "outside-authority",
                    "text": wrapped if authority.end() > len(line) else line,
                }
            for kind, pattern, subject in (
                ("harness-behavior", HARNESS, wrapped),
                ("approval", APPROVAL, wrapped),
                ("time-relative", TIME, prose),
            ):
                match = pattern.search(subject)
                if match and match.start() < len(line):
                    yield {
                        "line": number,
                        "kind": kind,
                        "text": wrapped if match.end() > len(line) else line,
                    }
            for kind, target in self.references(path, line, wrapped):
                yield {"line": number, "kind": kind, "text": line, "target": target}
            if path in self.always and (target := self.placement(line, index)):
                yield {
                    "line": number,
                    "kind": "placement",
                    "text": line,
                    "target": target,
                }

    def eval_leads(self):
        if not self.eval_files:
            return
        bodies = [
            normalized("\n".join(line for _, line in self.doc(path).prose))
            for path in self.guidance
        ]
        anchors = set().union(*(self.doc(path).anchors for path in self.guidance))
        for path in self.eval_files:
            findings = []
            for number, text in eval_strings(path):
                for target, kind in dict.fromkeys(eval_mentions(text)):
                    if kind == "phrase":
                        needle = re.compile(
                            rf"(?<!\w){re.escape(normalized(target))}(?!\w)"
                        )
                        found = any(needle.search(body) for body in bodies)
                    else:
                        found = (
                            unquote(target) if kind == "anchor" else slug(target)
                        ) in anchors
                    if not found:
                        findings.append(
                            {
                                "line": number,
                                "kind": "stale-eval-reference",
                                "text": text,
                                "target": target,
                            }
                        )
            if findings:
                yield {"path": self.display(path), "leads": findings}

    def report(self):
        self.context()
        files = list(project_files(self.root))
        self.catalog(files)
        index = self.placement_index(files)
        result = []
        for path in self.guidance:
            leads = list(self.guidance_leads(path, index))
            entry = {"path": self.display(path), "leads": leads}
            if path in self.always:
                doc = self.doc(path)
                entry["size"] = {"lines": len(doc.lines), "bytes": doc.size}
            if leads or "size" in entry:
                result.append(entry)
        result.extend(self.eval_leads())
        return sorted(result, key=lambda entry: entry["path"])


HELP = """\
Scope: project guidance only. The root is the session directory; when inside a
checkout, scan the whole checkout for narrower homes. Context sizes count raw
lines/bytes: one conventional file per ancestor depth, project contextFiles.extra
lists and local @ imports, the nearest nonempty .omp's RULES.md, and untriggered
rules with literal alwaysApply: true. This is static discovery, not effective
omp config; provider overrides, plugins, profile overlays and containment dedup
can differ.

Placement: one strong token (qualified/camel/snake identifier or path) or two
shared prose words of six or more letters, each unique to one home. Homes are
project scoped rules/skills, Rust or C-style doc comments and Python docstrings.
Existing Markdown/skill/rule pointers are not placement leads. Build, vendor,
cache and eval fixture directories are skipped; directory symlinks are not walked
except conventional skill roots.

Other leads: keyword matches for authority claims without nearby links or named
citations, harness behavior, approval gates (trace their text to the user's words),
and time-relative words. Fenced examples and frontmatter are skipped. References:
local Markdown fragments, named sections, skill:// and rule:// names in conventional
project/user stores, and literal backticked paths. External links, globs, API
routes and backticked parent-relative paths are skipped. Eval prompts/criteria in
.omp/evals (fixtures skipped) look for explicit headings, fragments and quoted
phrases absent from project guidance.

Leads are not verdicts. Exit 0 even when leads exist; usage or tool failures are
nonzero. No files are modified, no guidance is executed, no models are called.
"""


def main():
    parser = argparse.ArgumentParser(
        description="List read-only leads for misplaced or stale project guidance.",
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
