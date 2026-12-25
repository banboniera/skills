import { statSync } from "node:fs"

import { decode, increment, lines } from "./session-journal.ts"
import { projectEvent } from "./session-metadata.ts"
import { timestamp } from "./session-time.ts"

import type { Counts, Row, Scope, Source } from "./session-journal.ts"
import type { Event } from "./session-metadata.ts"

type Entry = {
	line: number
	inWindow: boolean
	event: Event
	parent: string | null
	copyKey: string | undefined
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
				const next = children.get(item.event.row.id)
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

const hasId = (row: Row): row is Event["row"] => typeof row.id === "string"
type Journal = {
	source: Source
	scope: Scope
	full: boolean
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
		if (row.type === "session") journal.workerId = row.id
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
	ids.add(row.id)
	const inWindow = scope.since <= stamp && stamp < scope.until
	let copyKey: string | undefined
	if (inWindow && source.shared) {
		const { family, worker } = source
		const { workerId } = journal
		if (!worker) copyKey = JSON.stringify([family, String(stamp), row.id])
		// A reused worker name alone doesn't establish a copy.
		else if (typeof workerId === "string" && workerId.trim()) {
			copyKey = JSON.stringify([
				family,
				worker,
				workerId,
				Bun.SHA256.hash(raw, "hex"),
			])
		}
	}
	const event = projectEvent(row, inWindow, journal.full)
	return { line, inWindow, event, parent, copyKey }
}
export const records = async (
	source: Source,
	gaps: Counts,
	scope: Scope,
	full: boolean,
): Promise<Records> => {
	const before = statSync(source.path, { bigint: true })
	const entries: Entry[] = []
	const ids = new Set<string>()
	const journal: Journal = { source, scope, full, ids, gaps }
	let previous: string | null = null
	let linear = true
	let lastInWindow = 0
	let line = 0
	for await (const raw of lines(source.path)) {
		line++
		const item = entry(journal, raw, line)
		if (!item) continue
		if (item.parent !== previous) linear = false
		previous = item.event.row.id
		entries.push(item)
		if (item.inWindow) lastInWindow = entries.length
	}
	const after = statSync(source.path, { bigint: true })
	if (before.mtimeNs !== after.mtimeNs || before.size !== after.size) {
		increment(gaps, "changed_during_scan")
	}
	if (linear) {
		// Only ancestors of in-window entries can affect the report.
		entries.length = lastInWindow
		return { linear, order: entries }
	}
	// Broken ancestry counts even when no entries are in the requested window.
	return { linear, order: walkBranches(entries, ids, gaps) }
}
