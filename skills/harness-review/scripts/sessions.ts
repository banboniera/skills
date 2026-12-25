#!/usr/bin/env bun
import { statSync } from "node:fs"
import { join } from "node:path"

import { Evidence } from "./session-facts.ts"
import {
	decode,
	increment,
	journalError,
	lines,
	sourceId,
} from "./session-journal.ts"
import { context, label } from "./session-metadata.ts"
import { InputError, options } from "./session-options.ts"
import { sessionGroups, sources } from "./session-sources.ts"
import { formatTime } from "./session-time.ts"
import { Transcript } from "./session-transcript.ts"

import type { ScanReport } from "./session-facts.ts"
import type { Row } from "./session-journal.ts"
import type { Context } from "./session-metadata.ts"
import type { Options } from "./session-options.ts"

const contextFiles = [
	"AGENTS.md",
	"CLAUDE.md",
	"RULES.md",
	"WATCHDOG.md",
	"WATCHDOG.yml",
	"WATCHDOG.yaml",
]
const nativeFiles = [
	...contextFiles,
	"config.yml",
	"config.yaml",
	"settings.json",
	"models.yml",
	"models.yaml",
	"models.json",
	"models.jsonc",
	"mcp.json",
	".mcp.json",
	"skills/*/SKILL.md",
	"managed-skills/*/SKILL.md",
	"rules/*.md",
	"rules/*.mdc",
	"agents/*.md",
	"commands/*.md",
	"tools/*.ts",
	"tools/*.js",
	"extensions/*.ts",
	"extensions/*.js",
	"extensions/*/index.ts",
	"extensions/*/index.js",
	"hooks/pre/*.ts",
	"hooks/pre/*.js",
	"hooks/post/*.ts",
	"hooks/post/*.js",
]

type Inventory = { agent: string[]; project: string[] }
type Output = Partial<ScanReport> & {
	local_files?: Inventory
	current_base?: Context
	window?: string[]
}
const files = (root: string, patterns: string[]): string[] => {
	const found: string[] = []
	if (!statSync(root, { throwIfNoEntry: false })?.isDirectory()) return found
	for (const pattern of patterns) {
		const paths = new Bun.Glob(pattern).scanSync({
			cwd: root,
			dot: true,
			followSymlinks: true,
		})
		for (const path of paths) {
			const key = path
				.split("/")
				.map((part) => (part === ".mcp.json" ? part : label(part)))
				.join("/")
			found.push(key)
		}
	}
	return found
}

const inventory = (agentDir: string, projectDir: string): Inventory => {
	const agent = files(agentDir, nativeFiles)
	const project = files(projectDir, [...contextFiles, "mcp.json", ".mcp.json"])
	for (const key of files(join(projectDir, ".omp"), nativeFiles)) {
		project.push(`.omp/${key}`)
	}
	agent.sort()
	project.sort()
	return { agent, project }
}

const currentContext = async (): Promise<Context> => {
	// Opt-in: use only session_init metadata, never add this run to the sample.
	const current = process.env.PI_SESSION_FILE
	if (!current) return { status: "unset" }
	let last: Row | undefined
	try {
		for await (const raw of lines(current)) {
			const row = decode(raw)
			if (row?.type === "session_init") last = row
		}
	} catch (error) {
		if (Error.isError(error) && "code" in error && error.code === "ENOENT") {
			return { status: "missing" }
		}
		throw error
	}
	return last
		? { status: "available", ...context(last) }
		: { status: "no_session_init" }
}

const audit = async (flags: Options): Promise<Output | string> => {
	const { scope, agentDir, full, current, inventoryOnly, locate } = flags
	const report =
		current && locate === undefined
			? { current_base: await currentContext() }
			: {}
	if (inventoryOnly) {
		return { local_files: inventory(agentDir, scope.project), ...report }
	}
	const evidence = new Evidence(full)
	const groups = await sessionGroups(scope, evidence.coverage)
	if (locate !== undefined) {
		for (const [main, { workers }] of groups) {
			if (sourceId(main) === locate) return main
			for (const worker of workers) {
				if (sourceId(worker) === locate) return worker
			}
		}
		throw new InputError("reference not found in scope")
	}
	for await (const source of sources(groups, evidence.coverage)) {
		try {
			await new Transcript(evidence, source).visit(scope)
		} catch (error) {
			if (!journalError(error)) throw error
			increment(evidence.coverage.gaps, "unreadable")
		}
	}
	return {
		...report,
		window: [formatTime(scope.since), formatTime(scope.until)],
		...evidence.report(),
	}
}

const errorMessage = (error: unknown): string => {
	// Never echo input data, filesystem paths or a journal parse error to stderr.
	if (error instanceof InputError) return error.message
	if (error instanceof TypeError || error instanceof SyntaxError) {
		return "invalid arguments; see --help"
	}
	return "cannot inspect local inputs"
}

try {
	const flags = options()
	if (flags) console.log(JSON.stringify(await audit(flags)))
} catch (error) {
	const message = errorMessage(error)
	console.error(`sessions.ts: error: ${message}`)
	process.exitCode = 2
}
