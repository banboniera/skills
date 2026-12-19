import { compare, dictionary } from "./session-journal.ts"
import { context, fields, labels, skillPrompt } from "./session-metadata.ts"

import type { Counts, Coverage, Fields, Row } from "./session-journal.ts"
import type { Context } from "./session-metadata.ts"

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
	errors: number
	max_text_bytes: number
	max_ref?: string
}
type LoadKind = "read" | "invoked" | "autoload" | "injection"
type Load = Sample & Partial<Record<LoadKind, number>>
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
	loads?: Record<string, Load>
	skill_reads?: Record<string, Counts>
	usage?: Record<string, Record<string, Usage>>
	recorded_contexts?: (Context & Sample)[]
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
	public readonly skillReads: Record<string, Counts> = dictionary()
	public readonly seen = new Set<string>()
	public readonly families = new Set<string>()
	private readonly tools: Record<string, Tool> = dictionary()
	private readonly usage: Record<string, Record<string, Usage>> = dictionary()
	private readonly loads: Record<string, Load> = dictionary()
	private readonly contexts = new Map<string, Context & Sample>()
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
					loads: this.loads,
					skill_reads: this.skillReads,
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

	public load(key: string, via: LoadKind, ref: string): void {
		this.loads[key] ??= { refs: [] }
		const row = this.loads[key]
		row[via] = (row[via] ?? 0) + 1
		sample(row, ref)
	}

	public tool(name: string): Tool {
		this.tools[name] ??= {
			calls: 0,
			results: 0,
			errors: 0,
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

	public delivery(row: Row, msg: Fields, custom: unknown, ref: string): void {
		const excluded = Boolean(msg.excludeFromContext)
		const synthetic = Boolean(msg.synthetic)
		if (
			!excluded &&
			(msg.role === "developer" || custom === "skill-prompt" || synthetic)
		) {
			const skill = skillPrompt(msg)
			if (skill) this.load(`skill:${skill[0]}`, skill[1], ref)
		}
		if (row.type === "session_init") {
			const info = context(row)
			const key = JSON.stringify(info)
			let entry = this.contexts.get(key)
			if (!entry) {
				entry = { ...info, refs: [] }
				this.contexts.set(key, entry)
			}
			sample(entry, ref)
		} else if (row.type === "ttsr_injection") {
			for (const rule of labels(row.injectedRules)) {
				this.load(`rule:${rule}`, "injection", ref)
			}
		}
	}
}
