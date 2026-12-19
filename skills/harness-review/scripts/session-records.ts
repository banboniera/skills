import { statSync } from "node:fs"

import { decode, increment, lines } from "./session-journal.ts"
import { timestamp } from "./session-time.ts"

import type { Counts, Row, Scope, Source } from "./session-journal.ts"

type Entry = {
	line: number
	stamp: bigint | undefined
	row: Row & { id: string }
	parent: string | null
	identity: string | string[]
}

type Records = { linear: boolean; order: Iterable<Entry | null> }

const walkBranches = function* (
	entries: Entry[],
	ids: Set<string>,
	gaps: Counts,
): Generator<Entry | null> {
	const children = new Map<string | null, Entry[]>()
	for (const item of entries) {
		const siblings = children.get(item.parent)
		if (siblings) siblings.push(item)
		else children.set(item.parent, [item])
	}
	let remaining = ids.size
	const stack: (Entry | null)[] = []
	for (const [parent, items] of children) {
		if (parent !== null && ids.has(parent)) continue
		if (parent) increment(gaps, "missing_parent", items.length)
		for (const root of items) {
			stack.push(root)
			for (let item = stack.pop(); item !== undefined; item = stack.pop()) {
				yield item
				if (!item) continue
				remaining--
				// Restore branch state after the last child.
				stack.push(null)
				const next = children.get(item.row.id)
				// Push in reverse to visit siblings in journal order.
				if (!next) continue
				for (let child = next.pop(); child; child = next.pop()) {
					stack.push(child)
				}
			}
		}
	}
	if (remaining) increment(gaps, "unreachable", remaining)
}

const hasId = (row: Row): row is Entry["row"] => typeof row.id === "string"
type Journal = {
	source: Source
	scope: Scope
	ids: Set<string>
	gaps: Counts
	workerId?: unknown
}
const entry = (
	journal: Journal,
	raw: Buffer,
	line: number,
): Entry | undefined => {
	const { source, scope, ids, gaps } = journal
	const row = decode(raw)
	if (!row) {
		increment(gaps, "malformed")
		return undefined
	}
	if (row.type === "session" || row.type === "title") {
		if (source.slot && row.type === "session") journal.workerId = row.id
		return undefined
	}
	const stamp = timestamp(row.timestamp)
	if (stamp === undefined) {
		increment(gaps, "bad_timestamp")
		return undefined
	}
	const parent = row.parentId ?? null
	if (
		!hasId(row) ||
		ids.has(row.id) ||
		(parent !== null && typeof parent !== "string")
	) {
		increment(gaps, "bad_entry_id")
		return undefined
	}
	const { workerId } = journal
	ids.add(row.id)
	const inWindow = scope.since <= stamp && stamp < scope.until
	let identity: Entry["identity"] = row.id
	if (source.slot && inWindow) {
		// Workers can reuse names after a fork. Never merge anonymous or divergent entries.
		identity =
			typeof workerId === "string" && workerId.trim()
				? [source.slot, workerId, Bun.SHA256.hash(raw, "hex")]
				: [source.path, row.id]
	}
	return { line, stamp: inWindow ? stamp : undefined, row, parent, identity }
}
// Keep ancestors for state, but only give in-window entries a report stamp.
export const records = async (
	source: Source,
	gaps: Counts,
	scope: Scope,
): Promise<Records> => {
	const before = statSync(source.path, { bigint: true })
	const entries: Entry[] = []
	const ids = new Set<string>()
	const journal: Journal = { source, scope, ids, gaps }
	let previous: string | null = null
	let linear = true
	let line = 0
	for await (const raw of lines(source.path)) {
		line++
		const item = entry(journal, raw, line)
		if (!item) continue
		if (item.parent !== previous) linear = false
		previous = item.row.id
		entries.push(item)
	}
	const after = statSync(source.path, { bigint: true })
	if (before.mtimeNs !== after.mtimeNs || before.size !== after.size) {
		increment(gaps, "changed_during_scan")
	}
	if (linear) {
		return {
			linear,
			order: entries.some((item) => item.stamp !== undefined) ? entries : [],
		}
	}
	// Broken ancestry counts even when no entries are in the requested window.
	return { linear, order: walkBranches(entries, ids, gaps) }
}
