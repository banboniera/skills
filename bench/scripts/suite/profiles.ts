import {
	copyFileSync,
	lstatSync,
	mkdirSync,
	readdirSync,
	realpathSync,
} from "node:fs"
import { basename, dirname, join, relative, resolve, sep } from "node:path"

import { isRecord } from "@oh-my-pi/pi-utils/type-guards"

import { readJson } from "../core.ts"
import { treeDigest } from "./suite.ts"

import type { Arm, JsonObject } from "../core.ts"

const ignored = new Set([
	".bench",
	".git",
	"__pycache__",
	".venv",
	".mypy_cache",
	".ruff_cache",
	"node_modules",
])
const sensitive =
	/^(?:auth|credentials|secrets|models|mcp)(?:\.|$)|^\.env|\.(?:db|pem|key|sqlite3?|jsonl(?:\.gz)?)$/iu

const privateName = (name: string): boolean =>
	sensitive.test(name) ||
	(/^(?:sessions|memory|memories)(?:\.|$)/iu.test(name) &&
		!/\.(?:py|ts|js)$/iu.test(name))

const privateDirectory = 0o700
const copy = (src: string, dst: string): void => {
	const info = lstatSync(src)
	if (info.isSymbolicLink() || privateName(basename(src))) {
		throw new Error(`private file or symlink in profile: ${src}`)
	}
	if (info.isDirectory()) {
		mkdirSync(dst, { recursive: true })
		for (const name of readdirSync(src)) {
			if (!ignored.has(name)) copy(join(src, name), join(dst, name))
		}
	} else if (info.isFile()) {
		mkdirSync(dirname(dst), { recursive: true })
		copyFileSync(src, dst)
	} else throw new Error(`not a regular profile input: ${src}`)
}

const copyMappings = (files: JsonObject, path: string, root: string): void => {
	const targets = new Set<string>()
	const origin = realpathSync(dirname(path))
	const snapshot = realpathSync(root)
	for (const [name, value] of Object.entries(files)) {
		const parts = name.split(sep)
		if (
			parts.length < 2 ||
			(parts[0] !== "agent" && parts[0] !== "project") ||
			parts.some(
				(p) =>
					!p || p === "." || p === ".." || ignored.has(p) || privateName(p),
			) ||
			typeof value !== "string" ||
			!value.trim()
		) {
			throw new Error(`unsafe profile mapping: ${name}`)
		}
		for (const other of targets) {
			if (name.startsWith(`${other}/`) || other.startsWith(`${name}/`)) {
				throw new Error(`overlapping profile mapping: ${name}`)
			}
		}
		targets.add(name)
		const src = resolve(dirname(path), value)
		const actual = realpathSync(src)
		if (
			basename(src) === ".bench" ||
			relative(origin, actual).split(sep).includes(".bench")
		) {
			throw new Error(`private Bench input: ${src}`)
		}
		const nested = relative(actual, snapshot)
		if (nested !== ".." && !nested.startsWith("../")) {
			throw new Error(`profile source includes its own snapshot: ${src}`)
		}
		copy(src, join(root, name))
	}
}

export class Snapshot {
	public readonly files: Record<string, string> = {}
	public readonly directories: string[] = []
	public readonly agentDir: string
	public readonly project: string
	public readonly tools: string[] | null
	public readonly installed: boolean

	public readonly skill: string | null
	public constructor(path: string, root: string, skill: string | null) {
		this.skill = skill
		const data = readJson(path)
		if (
			Object.keys(data).some((k) => k !== "tools" && k !== "files") ||
			(data.files !== undefined && !isRecord(data.files))
		) {
			throw new Error(`${path}: expected a profile with files and/or tools`)
		}
		const { tools } = data
		if (
			tools !== undefined &&
			(!Array.isArray(tools) ||
				tools.some(
					(tool) => typeof tool !== "string" || !/^[\w.-]+$/u.test(tool),
				) ||
				new Set(tools).size !== tools.length)
		) {
			throw new Error("tools must be a list of unique built-in names")
		}
		tools?.sort()
		this.tools = tools ?? null
		this.agentDir = join(root, "agent")
		this.project = join(root, "project")
		mkdirSync(root, { recursive: true, mode: privateDirectory })
		mkdirSync(this.agentDir)
		mkdirSync(this.project)
		if (data.files) copyMappings(data.files, path, root)
		for (const base of [this.agentDir, this.project]) {
			for (const child of readdirSync(base, {
				recursive: true,
				withFileTypes: true,
			})) {
				const file = join(child.parentPath, child.name)
				const name = relative(root, file)
				if (child.isDirectory()) this.directories.push(name)
				else this.files[name] = treeDigest(file)
			}
		}
		this.directories.sort()
		this.installed = skill
			? Object.hasOwn(this.files, `agent/skills/${skill}/SKILL.md`)
			: false
	}

	public skillFile(agent: string): string | null {
		return this.skill ? join(agent, "skills", this.skill, "SKILL.md") : null
	}

	public manifest(): JsonObject {
		return { files: this.files, tools: this.tools }
	}
}

export const difference = (a: Snapshot, b: Snapshot): string[] => {
	const names = new Set([...Object.keys(a.files), ...Object.keys(b.files)])
	const lines: string[] = []
	for (const name of [...names].sort()) {
		if (a.files[name] !== b.files[name]) {
			let change = "+"
			if (a.files[name]) change = b.files[name] ? "~" : "-"
			lines.push(`${change} ${name}`)
		}
	}
	if (!Bun.deepEquals(a.tools, b.tools, true)) {
		lines.push(
			`tools: ${JSON.stringify(a.tools)} -> ${JSON.stringify(b.tools)}`,
		)
	}
	return lines
}

export const pair = (
	baseline: string,
	candidate: string,
	root: string,
	{
		skill = null,
		calibration = false,
	}: { skill?: string | null; calibration?: boolean | undefined } = {},
): Record<Arm, Snapshot> => {
	const a = new Snapshot(baseline, join(root, "baseline"), skill)
	const b = new Snapshot(candidate, join(root, "candidate"), skill)
	if ((a.tools === null) !== (b.tools === null)) {
		throw new Error(
			"set tools on both profiles or omit it on both to preserve integrations",
		)
	}
	const identical = Bun.deepEquals(a.manifest(), b.manifest(), true)
	if (
		calibration &&
		(!identical || !Bun.deepEquals(a.directories, b.directories, true))
	) {
		throw new Error("A/A calibration requires identical profiles")
	}
	if (identical && !calibration) {
		throw new Error("the two profiles are identical")
	}
	if (skill && !(a.installed || b.installed)) {
		throw new Error(`neither profile contains skills/${skill}/SKILL.md`)
	}
	return { baseline: a, candidate: b }
}
