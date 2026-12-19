import { readdirSync, realpathSync, statSync } from "node:fs"
import { homedir, tmpdir } from "node:os"
import {
	basename,
	dirname,
	isAbsolute,
	join,
	relative,
	resolve,
	sep,
} from "node:path"

import { compare } from "./session-journal.ts"

import type { Scope } from "./session-journal.ts"
import type { Dirent } from "node:fs"

export const localPath = (path: string): string => {
	const absolute = resolve(path.replace(/^~(?=\/|$)/u, () => homedir()))
	// PI_SESSION_FILE can name a not-yet-created worker below a symlinked profile.
	let ancestor = absolute
	while (!statSync(ancestor, { throwIfNoEntry: false })) {
		ancestor = dirname(ancestor)
	}
	return join(realpathSync(ancestor), relative(ancestor, absolute))
}

export const within = (root: string, path: string): boolean => {
	const rel = relative(root, path)
	return rel !== ".." && !rel.startsWith(`..${sep}`) && !isAbsolute(rel)
}

const encode = (name: string): string => name.replaceAll(/[/\\:]/gu, "-")

type Prefix = [string, string]
const bucketPrefixes = (project: string): Prefix[] => {
	const prefixes: Prefix[] = [[`--${encode(project.slice(1))}`, "--"]]
	for (const [base, prefix] of [
		[homedir(), "-"],
		[tmpdir(), "-tmp"],
	] as const) {
		const root = localPath(base)
		if (within(root, project)) {
			const suffix = encode(relative(root, project))
			prefixes.push([
				suffix ? `${prefix.replace(/-$/u, "")}-${suffix}` : prefix,
				"",
			])
		}
	}
	return prefixes
}

const sortedEntries = (root: string): Dirent[] => {
	const entries = readdirSync(root, { withFileTypes: true })
	entries.sort((a, b) => compare(a.name, b.name))
	return entries
}

export const journals = function* (
	root: string,
	recursive: boolean,
	entries = sortedEntries(root),
): Generator<string> {
	for (const item of entries) {
		const { name } = item
		if (recursive && item.isDirectory()) yield* journals(join(root, name), true)
		else if (
			item.isFile() &&
			/\.jsonl(?:\.gz)?$/u.test(name) &&
			!name.startsWith("__") &&
			name !== "changes.jsonl"
		) {
			yield join(root, name)
		}
	}
}

export const mains = function* (
	root: string,
	project: string,
): Generator<string> {
	const entries = sortedEntries(root)
	yield* journals(root, false, entries)
	const prefixes = bucketPrefixes(project)
	for (const dir of entries) {
		if (!dir.isDirectory()) continue
		for (const [prefix, suffix] of prefixes) {
			const child = prefix === "-" || prefix === "--" ? prefix : `${prefix}-`
			if (
				dir.name === prefix + suffix ||
				(dir.name.startsWith(child) && dir.name.endsWith(suffix))
			) {
				yield* journals(join(root, dir.name), false)
				break
			}
		}
	}
}

// Fnmatch-style exclusions are case-sensitive and wildcards cross path separators.
export const exclusion = (pattern: string): RegExp => {
	let source = "^"
	for (let i = 0; i < pattern.length; i++) {
		const char = pattern.charAt(i)
		if (char === "*") source += ".*"
		else if (char === "?") source += "."
		else if (char === "[") {
			const start = i + (pattern[i + 1] === "!" ? 2 : 1)
			const end = pattern.indexOf("]", start + (pattern[start] === "]" ? 1 : 0))
			if (end === -1) source += String.raw`\[`
			else {
				const chars = pattern
					.slice(start, end)
					.replaceAll(/[\\\]^]/gu, String.raw`\$&`)
				source += `[${start === i + 2 ? "^" : ""}${chars}]`
				i = end
			}
		} else source += char.replaceAll(/[\\^$.*+?(){}|\]]/gu, String.raw`\$&`)
	}
	return new RegExp(`${source}$`, "su")
}

export const excluded = (path: string, scope: Scope): boolean =>
	scope.exclude.some((pattern) => {
		if (pattern.test(path)) return true
		const rel = relative(scope.sessions, path)
		return pattern.test(rel || ".") || pattern.test(basename(path))
	})
