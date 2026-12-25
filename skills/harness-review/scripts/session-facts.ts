import { compare, dictionary } from "./session-journal.ts"
import { fields, labels } from "./session-metadata.ts"

import type { Coverage, Fields } from "./session-journal.ts"
import type { Context, Event, ReadKind } from "./session-metadata.ts"

export const SUMMARY_LEADS = 10
const sampleSize = 3
type Sample = {
	refs: string[]
}
type Lead = {
	signal: string
	subject: string
	count: number
	families: Set<string>
} & Sample
type Tool = {
	calls: number
	results: number
	max_text_bytes: number
	max_ref?: string
}
// Prompt size varies with task and memory text, so it doesn't identify a setup.
type RecordedContext = Context &
	Sample & {
		count: number
		prompt_observations: number
		min_prompt_bytes?: number
		max_prompt_bytes?: number
		max_prompt_ref?: string
	}
type AccessKind = ReadKind | "invoked" | "autoload" | "injection"
type Access = Sample & Partial<Record<AccessKind, number>>
const tokenMetrics = [
	"input",
	"output",
	"cacheRead",
	"cacheWrite",
	"totalTokens",
] as const
type Metric = (typeof tokenMetrics)[number] | "duration_ms" | "cost"
type Usage = Sample & { requests: number } & Partial<
		Record<Metric, { sum: number; observations: number }>
	>

const sample = (row: Sample, ref: string): void => {
	if (row.refs.length < sampleSize && !row.refs.includes(ref)) {
		row.refs.push(ref)
	}
}

const metric = (row: Usage, key: Metric, value: unknown): void => {
	if (typeof value !== "number" || !Number.isFinite(value) || value < 0) return
	row[key] ??= { sum: 0, observations: 0 }
	const stats = row[key]
	stats.sum += value
	stats.observations++
}

export type ScanReport = {
	coverage: Coverage & { families: number }
	leads: (Omit<Lead, "families"> & { families: number })[]
	omitted_leads?: number
	tools?: Record<string, Tool>
	access?: Record<string, Access>
	usage?: Record<string, Record<string, Usage>>
	recorded_contexts?: RecordedContext[]
}

export class Evidence {
	public readonly full: boolean
	public readonly coverage: Coverage = {
		transcripts: 0,
		workers: 0,
		live_skipped: 0,
		excluded: 0,
		copies_skipped: 0,
		gaps: {},
	}
	public readonly seen = new Set<string>()
	public readonly families = new Set<string>()
	private readonly tools: Record<string, Tool> = dictionary()
	private readonly usage: Record<string, Record<string, Usage>> = dictionary()
	private readonly access: Record<string, Access> = dictionary()
	private readonly contexts = new Map<string, RecordedContext>()
	private readonly leads = new Map<string, Lead>()

	public constructor(full: boolean) {
		this.full = full
	}

	public report(): ScanReport {
		const rows = [...this.leads.values()].sort(
			(a, b) =>
				b.families.size - a.families.size ||
				b.count - a.count ||
				compare(a.signal, b.signal) ||
				compare(a.subject, b.subject),
		)
		if (!this.full && rows.length > SUMMARY_LEADS) rows.length = SUMMARY_LEADS
		const details = this.full
			? {
					tools: this.tools,
					access: this.access,
					usage: this.usage,
					recorded_contexts: [...this.contexts.values()],
				}
			: { omitted_leads: this.leads.size - rows.length }
		return {
			coverage: { ...this.coverage, families: this.families.size },
			leads: rows.map(({ signal, subject, count, families, refs }) => ({
				signal,
				subject,
				count,
				families: families.size,
				refs,
			})),
			...details,
		}
	}

	public recordAccess(key: string, via: AccessKind, ref: string): void {
		this.access[key] ??= { refs: [] }
		const row = this.access[key]
		row[via] = (row[via] ?? 0) + 1
		// Excerpts and raw requests must not displace sampled load references.
		if (!via.endsWith("_range") && !via.endsWith("_raw")) sample(row, ref)
	}

	public tool(name: string): Tool {
		this.tools[name] ??= {
			calls: 0,
			results: 0,
			max_text_bytes: 0,
		}
		return this.tools[name]
	}
	public lead(
		signal: string,
		subject: string,
		family: string,
		ref: string,
	): void {
		const key = `${signal}:${subject}`
		let row = this.leads.get(key)
		if (!row) {
			row = { signal, subject, count: 0, families: new Set(), refs: [] }
			this.leads.set(key, row)
		}
		row.count++
		if (!row.families.has(family)) {
			sample(row, ref)
			row.families.add(family)
		}
	}

	public recordUsage(
		model: string,
		purpose: string,
		msg: Fields,
		ref: string,
	): void {
		this.usage[model] ??= dictionary()
		const purposes = this.usage[model]
		purposes[purpose] ??= { requests: 0, refs: [] }
		const row = purposes[purpose]
		row.requests++
		sample(row, ref)
		const usage = fields(msg.usage)
		for (const key of tokenMetrics) metric(row, key, usage[key])
		metric(row, "cost", fields(usage.cost).total)
		metric(row, "duration_ms", msg.duration)
	}

	public delivery({ row, skill, context: info }: Event, ref: string): void {
		if (skill) this.recordAccess(`skill:${skill[0]}`, skill[1], ref)
		if (info) {
			this.recordContext(info, ref)
		} else if (row.type === "ttsr_injection") {
			for (const rule of labels(row.injectedRules)) {
				this.recordAccess(`rule:${rule}`, "injection", ref)
			}
		}
	}

	private recordContext(info: Context, ref: string): void {
		const { base_prompt_bytes: size, ...setup } = info
		const key = JSON.stringify(setup)
		let entry = this.contexts.get(key)
		if (!entry) {
			entry = { ...setup, count: 0, prompt_observations: 0, refs: [] }
			this.contexts.set(key, entry)
		}
		entry.count++
		sample(entry, ref)
		if (typeof size !== "number") return
		entry.prompt_observations++
		entry.min_prompt_bytes = Math.min(entry.min_prompt_bytes ?? size, size)
		if (size > (entry.max_prompt_bytes ?? 0)) {
			entry.max_prompt_bytes = size
			entry.max_prompt_ref = ref
		}
	}
}
