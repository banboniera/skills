import { readdirSync, statSync } from "node:fs"
import { homedir } from "node:os"
import { basename, dirname, isAbsolute, join, relative, sep } from "node:path"

import type { Stats } from "node:fs"

export const contextNames = new Set(["AGENTS.md", "CLAUDE.md"])
export const providers = [
	".omp",
	".agent",
	".agents",
	".claude",
	".codex",
	".opencode",
]
const skipDirs: Record<string, true> = {
	node_modules: true,
	vendor: true,
	target: true,
	dist: true,
	build: true,
	__pycache__: true,
	fixtures: true,
	gold: true,
}
const walkDotDirs = new Set([
	...providers,
	".github",
	".circleci",
	".devcontainer",
])
export const pathToken = /^[.\p{L}\p{N}_-]+(?:\/[.\p{L}\p{N}_-]+)*\/?$/u
export const bareFile =
	/^(?:Dockerfile|Makefile|Justfile|[.\p{L}\p{N}_-]+\.(?:mdc?|rst|txt|toml|jsonc?|ya?ml|rs|py|tsx?|jsx?|sh|sql|lock))$/iu

export const within = (path: string, root: string): boolean => {
	const part = relative(root, path)
	return part !== ".." && !part.startsWith(`..${sep}`) && !isAbsolute(part)
}

export const ancestors = (start: string, boundary?: string): string[] => {
	const paths = [start]
	for (let dir = start; dir !== boundary && dirname(dir) !== dir;) {
		dir = dirname(dir)
		paths.push(dir)
	}
	return paths
}

const lookup = (path: string): Stats | undefined => {
	try {
		return statSync(path, { throwIfNoEntry: false })
	} catch (error) {
		// A candidate parent can be a file, e.g. skills/plugin.json.
		if (Error.isError(error) && "code" in error && error.code === "ENOTDIR") {
			return undefined
		}
		throw error
	}
}

export const isFile = (path: string): boolean => lookup(path)?.isFile() ?? false

export const isDir = (path: string): boolean =>
	lookup(path)?.isDirectory() ?? false

export const children = (dir: string): string[] => {
	if (!isDir(dir)) return []
	const names = readdirSync(dir)
	names.sort()
	return names.map((name) => join(dir, name))
}

export const projectFiles = function* (dir: string): Generator<string> {
	for (const entry of readdirSync(dir, { withFileTypes: true })) {
		const { name } = entry
		if (entry.isDirectory()) {
			if (
				Object.hasOwn(skipDirs, name) ||
				name.startsWith("fixture-") ||
				(name.startsWith(".") && !walkDotDirs.has(name)) ||
				(name === "evals" && basename(dir) === ".omp")
			) {
				continue
			}
			yield* projectFiles(join(dir, name))
		} else if (!entry.isSymbolicLink() || !isDir(join(dir, name))) {
			yield join(dir, name)
		}
	}
}

export const expandHome = (path: string): string =>
	path === "~" || path.startsWith("~/") ? join(homedir(), path.slice(2)) : path

export const partition = (
	value: string,
	separator: string,
): [string, string] => {
	const i = value.indexOf(separator)
	return i === -1 ? [value, ""] : [value.slice(0, i), value.slice(i + 1)]
}
