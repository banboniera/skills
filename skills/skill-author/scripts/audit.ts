#!/usr/bin/env bun
// Check guidance structure and links without executing the guidance.
import { realpathSync } from "node:fs"
import { basename, dirname, isAbsolute, resolve, sep } from "node:path"
import process from "node:process"

import { Catalog } from "./catalog.ts"
import { children, expandHome, isDir, isFile } from "./paths.ts"
import { References } from "./references.ts"
import { Workspace } from "./workspace.ts"

import type { Lead } from "./references.ts"

export type Entry = {
	path: string
	leads: Lead[]
	size?: { lines: number; bytes: number }
}

const skillRootLeads = function* (catalog: Catalog): Generator<[string, Lead]> {
	const { workspace } = catalog
	for (const path of catalog.misplaced) {
		yield [
			workspace.display(path),
			{
				line: 0,
				kind: "skill-layout",
				text: "Conventional discovery expects skills/<name>/SKILL.md",
			},
		]
	}
	for (const skill of new Set(catalog.bundles.values())) {
		const doc = workspace.doc(skill)
		const dir = dirname(skill)
		const problems = []
		if (doc.headerEnd) {
			if (doc.name() && doc.name() !== basename(dir)) {
				problems.push("name differs from directory")
			}
			if (!doc.description()) problems.push("missing description")
			if (
				!doc.lines.some((line, i) => i >= doc.headerEnd && line.trim() !== "")
			) {
				problems.push("empty skill body")
			}
		} else problems.push("missing or unclosed frontmatter")
		if (problems.length > 0) {
			yield [
				workspace.display(skill),
				{ line: 1, kind: "skill-structure", text: problems.join("; ") },
			]
		}
		for (const entry of children(dir)) {
			if (entry !== skill && isFile(entry)) {
				yield [
					workspace.display(entry),
					{
						line: 0,
						kind: "skill-root-file",
						text: `${basename(entry)} sits beside SKILL.md; move it into references/, scripts/ or assets/`,
					},
				]
			}
		}
	}
}

const collectEntries = (
	workspace: Workspace,
	selected?: Set<string>,
): Map<string, Entry> => {
	const catalog = new Catalog(workspace)
	const refs = new References(catalog)
	const entries = new Map<string, Entry>()
	for (const path of catalog.guidance) {
		const name = workspace.display(path)
		if (selected && !selected.has(name)) continue
		const leads = refs.leads(path)
		if (!selected && leads.length === 0 && !workspace.always.has(path)) continue
		const entry: Entry = { path: name, leads }
		if (workspace.always.has(path)) {
			const doc = workspace.doc(path)
			entry.size = { lines: doc.lines.length, bytes: doc.size }
		}
		entries.set(name, entry)
	}
	for (const [path, lead] of skillRootLeads(catalog)) {
		if (selected && !selected.has(path)) continue
		const entry = entries.get(path)
		if (entry) entry.leads.unshift(lead)
		else entries.set(path, { path, leads: [lead] })
	}

	return entries
}

const usage =
	"usage: audit.ts [-h] [--root ROOT] [--json] [--files PATH [PATH ...]]"
const help = `${usage}

List context sizes, skill structure issues and dangling references.

options:
  -h, --help            show this help message and exit
  --root ROOT           session working directory (default: current directory)
  --json                emit a JSON object with root and per-file sizes/leads
  --files PATH [PATH ...]
                        report exact checkout-relative guidance paths, including clean files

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
Leads are not verdicts. Exit 0 even with leads; nonzero on usage or tool errors.`

const usageError = (message: string): never => {
	console.error(`${usage}\naudit.ts: error: ${message}`)
	process.exit(2)
}

const checkoutPath = (value: string): string => {
	if (isAbsolute(value) || value.split(sep).includes("..")) {
		usageError(`expected a checkout-relative path without '..': ${value}`)
	}

	const path = value
		.split(sep)
		.filter((part) => part !== "" && part !== ".")
		.join(sep)
	return path || "."
}

type Options = { cwd: string; json: boolean; selected: Set<string> | undefined }
const options = (args: string[]): Options | undefined => {
	let cwd = process.cwd()
	let json = false
	const selected = new Set<string>()
	let i = 0
	for (let arg = args[i]; arg !== undefined; arg = args[i]) {
		i++
		if (arg === "-h" || arg === "--help") return undefined
		if (arg === "--json") json = true
		else if (arg.startsWith("--root=")) cwd = arg.slice("--root=".length)
		else if (arg === "--root") {
			const value = args[i++]
			if (value === undefined || value.startsWith("-")) {
				return usageError("argument --root: expected one argument")
			}
			cwd = value
		} else if (arg.startsWith("--files=")) {
			selected.add(checkoutPath(arg.slice("--files=".length)))
		} else if (arg === "--files") {
			const start = i
			let value = args[i]
			while (value !== undefined && !value.startsWith("-")) {
				selected.add(checkoutPath(value))
				value = args[++i]
			}
			if (start === i) {
				usageError("argument --files: expected at least one argument")
			}
		} else usageError(`unrecognized arguments: ${arg}`)
	}
	return { cwd, json, selected: selected.size > 0 ? selected : undefined }
}

const main = (args: string[]): void => {
	const flags = options(args)
	if (!flags) {
		console.log(help)
		return
	}
	const { cwd, json, selected } = flags
	const dir = resolve(expandHome(cwd))
	if (!isDir(dir)) usageError(`not a directory: ${dir}`)
	const audit = new Workspace(realpathSync(dir))
	const entries = collectEntries(audit, selected)
	const files = [...entries.values()].sort((a, b) => {
		if (a.path === b.path) return 0
		return a.path < b.path ? -1 : 1
	})
	if (selected) {
		const missing = selected.difference(entries)
		if (missing.size > 0) {
			usageError(
				`not scanned: ${[...missing].sort().join(", ")}\nAudit root: ${audit.root}\nCheck --root and pass guidance paths relative to the audit root. Use format-specific checks for files outside the audit scope.`,
			)
		}
	}
	if (json) {
		console.log(JSON.stringify({ root: audit.root, files }, null, 2))
		return
	}
	console.log(`Guidance audit leads (not verdicts) — ${audit.root}`)
	for (const entry of files) {
		const { size } = entry
		let suffix = size ? ` (${size.lines} lines, ${size.bytes} bytes)` : ""
		if (selected && entry.leads.length === 0) suffix += " (no leads)"
		console.log(`\n${entry.path}${suffix}`)
		for (const lead of entry.leads) {
			const target = lead.target ? ` → ${lead.target}` : ""
			console.log(`  ${lead.line} [${lead.kind}] ${lead.text}${target}`)
		}
	}
}

if (import.meta.main) main(Bun.argv.slice(2))
