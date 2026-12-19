import {
	cpSync,
	existsSync,
	lstatSync,
	mkdirSync,
	readdirSync,
	realpathSync,
	statSync,
	writeFileSync,
} from "node:fs"
import { isAbsolute, join, relative, resolve } from "node:path"
import { fileURLToPath } from "node:url"

import { invoke } from "./sandbox.ts"

import type { Snapshot } from "../suite/profiles.ts"
import type { Output, View } from "./sandbox.ts"

const OBSERVE = fileURLToPath(new URL("observe.ts", import.meta.url))
const GIT_ENV = {
	GIT_CONFIG_NOSYSTEM: "1",
	GIT_CONFIG_GLOBAL: "/dev/null",
	GIT_TERMINAL_PROMPT: "0",
}
const MINUTE = 60
const HOUR = 3600
const GIT_TIMEOUT = 30_000
const CHECK_TIMEOUT = 600
const UNRESOLVED = 125
const OUTPUT_LIMIT = 3000
const units: Record<string, number> = { s: 1, m: MINUTE, h: HOUR }
export const durationSeconds = (value: string): number =>
	Number(value.slice(0, -1)) * (units[value.slice(-1)] ?? Number.NaN)

export const requireOutput = (result: Output, what: string): string => {
	if (result.timedOut) throw new Error(`${what} timed out`)
	const text = result.stdout.toString()
	if (result.code !== 0) {
		throw new Error(
			`${what} exited ${result.code}: ${(result.stderr || text).trim()}`,
		)
	}
	return text
}

const git = async (
	work: string,
	command: string,
	...args: string[]
): Promise<string> => {
	const cmd = [
		"git",
		"-c",
		"core.hooksPath=/dev/null",
		"-c",
		"user.name=Trial",
		"-c",
		"user.email=trial@example.invalid",
		command,
		...args,
	]
	const child = Bun.spawn(cmd, {
		cwd: work,
		env: { ...GIT_ENV, PATH: "/usr/bin:/bin" },
		stderr: "pipe",
		timeout: GIT_TIMEOUT,
		killSignal: "SIGKILL",
	})
	const [code, output, error] = await Promise.all([
		child.exited,
		child.stdout.text(),
		child.stderr.text(),
	])
	if (code !== 0) {
		throw new Error(
			`git ${command} exited ${code}: ${(error || output).trim()}`,
		)
	}
	return output.trim()
}

const commitTree = async (work: string, message: string): Promise<void> => {
	await git(work, "add", "--all")
	await git(work, "commit", "--allow-empty", "--quiet", "-m", message)
}

export const plainTree = (path: string): void => {
	const stat = lstatSync(path)
	if (stat.isSymbolicLink()) {
		throw new Error(
			`symbolic links are not allowed in trial inputs or session files: ${path}`,
		)
	}
	if (stat.isDirectory()) {
		for (const child of readdirSync(path)) plainTree(join(path, child))
	} else if (!stat.isFile()) throw new Error(`unsupported trial file: ${path}`)
}

export const suitePath = (suiteDir: string, value: string): string => {
	const path = resolve(suiteDir, value)
	if (
		isAbsolute(value) ||
		value.split("/").some((part) => part === ".git" || part === "..") ||
		(existsSync(path) && realpathSync(path) !== path)
	) {
		throw new Error(`not a safe suite artifact path: ${value}`)
	}
	if (!statSync(path, { throwIfNoEntry: false })?.isDirectory()) {
		throw new Error(`suite artifact is not a directory: ${path}`)
	}
	return path
}

export const copyTree = (
	path: string,
	dest: string,
	kind: "fixture" | "profile" | "overlay",
): void => {
	plainTree(path)
	cpSync(path, dest, {
		recursive: true,
		// Preserving a fixture timestamp can hide same-size edits from Git.
		preserveTimestamps: kind !== "overlay",
		filter(source, target) {
			if (source.endsWith("/.git")) return false
			if (
				kind === "profile" &&
				existsSync(target) &&
				statSync(source).isFile()
			) {
				throw new Error(
					`profile would overwrite fixture file: ${relative(path, source)}`,
				)
			}
			return true
		},
	})
}

export type Copy = {
	work: string
	base: string
}

// Suite.load validates cases before proof or execution. Routing probes
// need neither a proof nor a sampled case kind.
export type Workspace = {
	fixture?: string
	setup?: string
	max_time?: string
	checks?: { name: string; run: string; timeout?: number }[]
}

export const prepareCopy = async (
	item: Workspace,
	suiteDir: string,
	built: Snapshot,
	root: string,
): Promise<Copy> => {
	const work = join(root, "work")
	mkdirSync(root, { recursive: true })
	mkdirSync(work)
	if (item.fixture) copyTree(suitePath(suiteDir, item.fixture), work, "fixture")
	await git(work, "init", "-q", "--template=")
	await commitTree(work, "fixture")
	copyTree(built.project, work, "profile")
	await commitTree(work, "profile")
	const base = await git(work, "rev-parse", "HEAD")
	if (item.setup) {
		const result = await invoke(
			["/bin/sh", "-c", item.setup],
			{ cwd: work, rw: [work] },
			durationSeconds(item.max_time ?? "20m"),
		)
		requireOutput(result, "setup")
	}
	return { work, base }
}

export type Check = {
	name: string
	passed: boolean | null
	output: string
}

export const runChecks = async (
	item: Workspace,
	copy: Copy,
	suiteDir: string,
	sessions: string,
): Promise<Check[]> => {
	const view: View = {
		cwd: copy.work,
		rw: [copy.work],
		ro: [suiteDir, sessions, OBSERVE],
		env: {
			...GIT_ENV,
			TRIAL_BASE: copy.base,
			SUITE_DIR: suiteDir,
			TRIAL_SESSION: sessions,
			TRIAL_OBSERVE: OBSERVE,
		},
	}
	const checks: Check[] = []
	for (const { name, run, timeout } of item.checks ?? []) {
		// Checks share one writable workspace and must run in suite order.
		const result = await invoke(
			["/bin/sh", "-c", run],
			view,
			timeout ?? CHECK_TIMEOUT,
		)
		const passed =
			result.timedOut || result.code === UNRESOLVED ? null : result.code === 0
		const output = result.timedOut
			? "timed out"
			: (result.stdout.toString() + result.stderr).slice(-OUTPUT_LIMIT)
		checks.push({ name, passed, output })
	}
	return checks
}

export const saveDiff = async (copy: Copy, dest: string): Promise<void> => {
	// Include non-ignored untracked files without changing the agent's index.
	const command =
		'index=$(mktemp -d) && export GIT_INDEX_FILE="$index/index" && ' +
		'git read-tree "$TRIAL_BASE" && git add -A && ' +
		'git diff --cached --binary --no-ext-diff --no-textconv "$TRIAL_BASE" --'
	const result = await invoke(["/bin/sh", "-c", command], {
		cwd: copy.work,
		rw: [copy.work],
		env: { ...GIT_ENV, TRIAL_BASE: copy.base },
	})
	if (result.timedOut || result.code) {
		throw new Error(
			`cannot capture trial diff: ${result.timedOut ? "timed out" : result.stderr}`,
		)
	}
	writeFileSync(dest, result.stdout)
}
