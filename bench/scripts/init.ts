import { lstatSync, mkdirSync, readFileSync, writeFileSync } from "node:fs"
import { join } from "node:path"
import process from "node:process"

const privateDirectory = 0o700
const sharedPermissions = 0o077

const git = (root: string, command: string, ...args: string[]): Buffer => {
	const result = Bun.spawnSync(["git", command, ...args], { cwd: root })
	if (!result.success) {
		throw new Error(result.stderr.toString().trim() || `git ${command} failed`)
	}
	return result.stdout
}

export const initialize = (): string => {
	const project = Bun.spawnSync(["git", "rev-parse", "--show-toplevel"])
	if (!project.success) {
		throw new Error("No Git worktree; cannot verify private benchmark storage")
	}
	const root = project.stdout.toString().replace(/\n$/u, "")
	const store = join(root, ".bench")
	const ignore = join(store, ".gitignore")
	const directory = lstatSync(store, { throwIfNoEntry: false })
	const rules = lstatSync(ignore, { throwIfNoEntry: false })
	if (directory?.isSymbolicLink() || rules?.isSymbolicLink()) {
		throw new Error("Refusing symlinked Bench storage or ignore file")
	}
	if (git(root, "ls-files", "--", ".bench").length > 0) {
		throw new Error(
			"Refusing to store private benchmarks alongside tracked files",
		)
	}

	if (!directory) mkdirSync(store, { mode: privateDirectory })
	if (lstatSync(store).mode & sharedPermissions) {
		throw new Error(`Restrict permissions on ${store} to its owner before use`)
	}
	if (rules) {
		const last = readFileSync(ignore, "latin1")
			.split(/\r\n?|\n/u)
			.findLast((line) => line.trim() !== "" && !line.startsWith("#"))
		if (last !== "*") {
			throw new Error(`Existing ${ignore} must end with an all-files rule (*)`)
		}
	} else writeFileSync(ignore, "*\n", { flag: "wx" })
	for (const path of [ignore, join(store, "example/run")]) {
		git(root, "check-ignore", "-q", "--", path)
	}
	return store
}

if (import.meta.main) {
	try {
		console.log(initialize())
	} catch (error) {
		console.error(
			"Bench storage initialization failed:",
			Error.isError(error) ? error.message : error,
		)
		process.exitCode = 1
	}
}
