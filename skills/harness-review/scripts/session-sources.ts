// Read only scoped OMP journals. Header fields are evidence, never paths to open.
import { lstatSync, statSync } from "node:fs"
import { isAbsolute, relative } from "node:path"

import { decode, increment, journalError, lines } from "./session-journal.ts"
import {
	excluded,
	journals,
	localPath,
	mains,
	within,
} from "./session-paths.ts"

import type { Counts, Coverage, Row, Scope, Source } from "./session-journal.ts"

type Group = {
	header: Row
	directory: string
	workers: Set<string>
}
const headerLimit = 6
const gzipExtension = ".gz"
const plainJournal = (path: string): string =>
	path.endsWith(gzipExtension) ? path.slice(0, -gzipExtension.length) : path

const header = async (path: string, gaps: Counts): Promise<Row | undefined> => {
	let checked = 0
	try {
		for await (const raw of lines(path)) {
			const row = decode(raw)
			if (row?.type === "session") return row
			if (++checked === headerLimit) break
		}
	} catch (error) {
		if (!journalError(error)) throw error
		increment(gaps, "unreadable")
		return undefined
	}
	increment(gaps, "missing_header_or_cwd")
	return undefined
}

const workersFor = (
	directory: string,
	reserved: Set<string>,
	scope: Scope,
	coverage: Coverage,
): Set<string> => {
	const workers = new Set<string>()
	if (
		!reserved.has(directory) &&
		lstatSync(directory, { throwIfNoEntry: false })?.isDirectory()
	) {
		reserved.add(directory)
		for (const child of journals(directory, true)) {
			if (excluded(child, scope)) coverage.excluded++
			else workers.add(child)
		}
	}
	return workers
}
const sessionGroups = async (
	scope: Scope,
	coverage: Coverage,
): Promise<Map<string, Group>> => {
	const groups = new Map<string, Group>()
	const root = scope.sessions
	const info = statSync(root, { throwIfNoEntry: false })
	if (!info) {
		increment(coverage.gaps, "missing_session_root")
		return groups
	}
	const live = process.env.PI_SESSION_FILE
	const running = live && localPath(live)
	// Plain and archived journals share one worker tree. Check both names before claiming it.
	const reserved = new Set<string>()
	const selected = new Map<string, string>()
	for (const path of info.isFile() ? [root] : mains(root, scope.project)) {
		const directory = plainJournal(path).replace(/\.jsonl$/u, "")
		if (running && (path === running || within(directory, running))) {
			coverage.live_skipped++
			reserved.add(directory)
		} else if (excluded(path, scope)) {
			coverage.excluded++
			reserved.add(directory)
		} else selected.set(path, directory)
	}
	for (const [path, directory] of selected) {
		// Claim shared workers in journal order and open only one header stream at a time.
		const head = await header(path, coverage.gaps)
		if (!head) continue
		if (typeof head.cwd !== "string" || !isAbsolute(head.cwd)) {
			increment(coverage.gaps, "missing_header_or_cwd")
			continue
		}
		if (path !== root && !within(scope.project, head.cwd)) continue
		const workers =
			path === root
				? new Set<string>()
				: workersFor(directory, reserved, scope, coverage)
		groups.set(path, { header: head, directory, workers })
	}
	return groups
}

const sameJournal = async (
	plain: string,
	archive: string,
): Promise<boolean> => {
	// Session IDs and headers alone cannot establish that the histories are identical.
	const right = lines(archive)
	try {
		for await (const left of lines(plain)) {
			const next = await right.next()
			if (next.done) return false
			if (!left.equals(next.value)) return false
		}
		const last = await right.next()
		return last.done ?? false
	} catch (error) {
		if (!journalError(error)) throw error
		// Keep both. The normal scan reports unreadable journals.
		return false
	} finally {
		await right.return()
	}
}

const parentOf = (head: Row): string | undefined => {
	if (head.forkTrigger === "task" || head.forkTrigger === "linked") {
		return undefined
	}
	const continuing = Boolean(head.continuationOf)
	const parent = continuing ? head.continuationOf : head.parentSession
	return typeof parent === "string" ? parent : undefined
}

const parentLinks = async (
	groups: Map<string, Group>,
	issues: Counts,
): Promise<Map<string, string>> => {
	const labels = new Map<string, string | null>()
	const parents = new Map<string, string>()
	for (const [main, group] of groups) {
		const { id } = group.header
		if (typeof id !== "string" || !id) continue
		const plain = plainJournal(main)
		if (
			plain !== main &&
			groups.has(plain) &&
			Bun.deepEquals(groups.get(plain)?.header, group.header) &&
			// Stream one journal pair at a time to bound open files and gzip buffers.
			(await sameJournal(plain, main))
		) {
			parents.set(main, plain)
			continue
		}
		labels.set(id, labels.has(id) ? null : main)
	}
	for (const [main, { header: head }] of groups) {
		if (parents.has(main)) continue
		const parent = parentOf(head)
		if (parent === undefined) continue
		const match = labels.get(parent)
		if (groups.has(parent)) parents.set(main, parent)
		else if (match === null) increment(issues, "ambiguous_parent")
		else if (match) parents.set(main, match)
		else if (parent.endsWith(".jsonl") && groups.has(`${parent}.gz`)) {
			parents.set(main, `${parent}.gz`)
		} else increment(issues, "unresolved_parent")
	}
	return parents
}

const markCycle = (
	chain: Set<string>,
	node: string,
	roots: Map<string, string>,
	issues: Counts,
): void => {
	let inCycle = false
	for (const member of chain) {
		if (member === node) inCycle = true
		if (inCycle) {
			increment(issues, "parent_cycle")
			roots.set(member, member)
		}
	}
}

const families = async (
	groups: Map<string, Group>,
	coverage: Coverage,
): Promise<Map<string, string>> => {
	const issues: Counts = {}
	const parents = await parentLinks(groups, issues)
	// A cycle cannot establish shared history. Descendants can still link to a cycle member.
	const roots = new Map<string, string>()
	for (const main of groups.keys()) {
		const chain = new Set<string>()
		let node = main
		while (!roots.has(node)) {
			const parent = parents.get(node)
			if (!parent) break
			if (chain.has(node)) {
				markCycle(chain, node, roots, issues)
				break
			}
			chain.add(node)
			node = parent
		}
		const root = roots.get(node) ?? node
		roots.set(node, root)
		for (const member of chain) {
			if (!roots.has(member)) roots.set(member, root)
		}
	}
	if (Object.keys(issues).length > 0) coverage.lineage = issues
	return roots
}

const hasWorkerTwins = (workers: Set<string>): boolean => {
	for (const file of workers) {
		const plain = plainJournal(file)
		if (plain !== file && workers.has(plain)) return true
	}
	return false
}

export const sources = async function* (
	scope: Scope,
	coverage: Coverage,
): AsyncGenerator<Source> {
	const groups = await sessionGroups(scope, coverage)
	const roots = await families(groups, coverage)
	const sizes = new Map<string, number>()
	for (const root of roots.values()) sizes.set(root, (sizes.get(root) ?? 0) + 1)
	for (const [path, group] of groups) {
		const family = roots.get(path) ?? path
		yield { path, family, worker: false }
		const shared = (sizes.get(family) ?? 0) > 1 || hasWorkerTwins(group.workers)
		for (const child of group.workers) {
			const slot = shared
				? plainJournal(relative(group.directory, child))
				: undefined
			yield { path: child, family, worker: true, slot }
		}
	}
}
