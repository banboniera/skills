import { increment, isObject, sourceId } from "./session-journal.ts"
import {
	body,
	failed,
	fields,
	items,
	label,
	nbytes,
	readKeys,
} from "./session-metadata.ts"
import { records } from "./session-records.ts"

import type { Evidence } from "./session-facts.ts"
import type { Fields, Row, Scope, Source } from "./session-journal.ts"

const largeResult = 16_384
const correction =
	/(?:^\s*(?:no|stop|wrong|actually)|(?<![\p{L}\p{N}_])(?:i (?:asked|said|told you|meant)|you (?:missed|forgot|ignored)|not what i|don't do that|do not do that))(?![\p{L}\p{N}_])/imu
const signals = new Map(
	Object.entries({
		"tool-call-loop-redirect": "loop-redirect",
		"unexpected-stop-retry": "stop-retry",
		"provider-refusal": "provider-refusal",
	}),
)

const canonicalOrder = (_key: string, value: unknown): unknown => {
	if (!isObject(value)) return value
	const keys = Object.keys(value)
	keys.sort()
	return Object.fromEntries(keys.map((key) => [key, value[key]]))
}

type State = true | string | { tool: string; path: unknown }
type Undo = [string, State | undefined]

// Track calls and retries per ancestry, but count a failed job only once per file.
export class Transcript {
	private readonly evidence: Evidence
	private readonly source: Source
	private readonly failedJobs = new Set<string>()
	private readonly state = new Map<string, State>()
	private readonly stack: Undo[][] = []
	private ref = ""
	private inWindow = false

	public constructor(evidence: Evidence, source: Source) {
		this.evidence = evidence
		this.source = source
	}

	public async visit(scope: Scope): Promise<void> {
		const refId = sourceId(this.source.path)
		const group =
			this.source.worker && !this.source.slot ? refId : this.source.family
		const { linear, order } = await records(
			this.source,
			this.evidence.coverage.gaps,
			scope,
		)
		let included = false
		for (const item of order) {
			if (!item) {
				this.restore()
				continue
			}
			if (!linear) this.stack.push([])
			this.ref = ""
			this.inWindow = item.stamp !== undefined
			if (item.stamp !== undefined) {
				included = true
				const key = JSON.stringify([group, String(item.stamp), item.identity])
				if (this.evidence.seen.has(key)) {
					this.evidence.coverage.copies_skipped++
				} else {
					this.evidence.seen.add(key)
					this.ref = `${refId}:${item.line}`
				}
			}
			// Even unreported ancestors establish turn boundaries and call IDs.
			this.observe(item.row)
		}
		if (included) {
			this.evidence.coverage.transcripts++
			if (this.source.worker) this.evidence.coverage.workers++
			this.evidence.families.add(this.source.family)
		}
	}

	private restore(): void {
		const changes = this.stack.pop()
		if (!changes) throw new Error("Unbalanced branch traversal")
		for (let undo = changes.pop(); undo; undo = changes.pop()) {
			const [key, old] = undo
			if (old === undefined) this.state.delete(key)
			else this.state.set(key, old)
		}
	}

	private remember(key: string, value: State): State | undefined {
		const old = this.state.get(key)
		this.stack.at(-1)?.push([key, old])
		this.state.set(key, value)
		return old
	}

	private lead(signal: string, subject: string): void {
		this.evidence.lead(signal, subject, this.source.family, this.ref)
	}
	private model(msg: Fields, purpose: string): void {
		const hasProvider = Boolean(msg.provider)
		const model =
			(hasProvider ? `${label(msg.provider)}/` : "") + label(msg.model)
		if (msg.stopReason === "error") this.lead("model-error", model)
		else if (msg.stopReason === "aborted") this.lead("aborted", model)
		if (this.evidence.full) {
			this.evidence.recordUsage(model, purpose, msg, this.ref)
		}
	}
	private assistant(msg: Fields): void {
		this.remember("assistant", true)
		if (this.ref) this.model(msg, "assistant")
		for (const block of items(msg.content)) {
			if (!isObject(block) || block.type !== "toolCall") continue
			const tool = label(block.name)
			const args = block.arguments
			if (typeof block.id === "string") {
				this.remember(`call:${block.id}`, {
					tool,
					path: fields(args).path,
				})
			}
			if (!this.inWindow) continue
			const canonical = JSON.stringify(args ?? null, canonicalOrder)
			const key = JSON.stringify([
				this.state.get("turn"),
				tool,
				Bun.SHA256.hash(canonical, "hex"),
			])
			const repeated = this.remember(key, true)
			if (this.ref) {
				if (this.evidence.full) this.evidence.tool(tool).calls++
				if (repeated === true) this.lead("repeat-call", tool)
			}
		}
	}

	private result(msg: Fields): void {
		const call =
			typeof msg.toolCallId === "string"
				? this.state.get(`call:${msg.toolCallId}`)
				: undefined
		if (call === undefined) {
			increment(this.evidence.coverage.gaps, "unlinked_result")
		}
		const { tool, path } =
			typeof call === "object"
				? call
				: { tool: label(msg.toolName), path: undefined }
		const text = body(msg)
		const size = nbytes(text)
		if (size >= largeResult) this.lead("large-result", tool)
		const error = failed(msg)
		if (error) this.lead("tool-error", tool)
		if (!this.evidence.full) return
		const stats = this.evidence.tool(tool)
		stats.results++
		if (size > stats.max_text_bytes) {
			stats.max_text_bytes = size
			stats.max_ref = this.ref
		}
		const excluded = Boolean(msg.excludeFromContext)
		if (error) stats.errors++
		else if (tool === "read" && !excluded) {
			for (const [key, kind] of readKeys(path, text, fields(msg.details))) {
				if (kind === "read") this.evidence.load(key, kind, this.ref)
				else increment((this.evidence.skillReads[key] ??= {}), kind)
			}
		}
	}

	private job(result: Fields, tool: unknown): void {
		if (!failed(result)) return
		const asyncInfo = fields(fields(result.details).async)
		const job = "jobId" in asyncInfo ? asyncInfo.jobId : result.jobId
		if (typeof job === "string") {
			if (this.failedJobs.has(job)) return
			this.failedJobs.add(job)
		}
		this.lead("job-error", label(tool))
	}

	private custom(kind: unknown, row: Row, msg: Fields): void {
		const data = fields(row.data)
		const signal = typeof kind === "string" ? signals.get(kind) : undefined
		if (signal) {
			this.lead(signal, "harness")
		} else if (kind === "tool_approval_resolved" && data.approved === false) {
			this.lead("approval-block", label(data.toolName))
		} else if (kind === "job_result") {
			this.job(fields(data.result), data.toolName)
		} else if (kind === "async-result" || msg.toolName === "wait") {
			for (const job of items(fields(msg.details).jobs)) {
				if (isObject(job)) this.job(job, job.type)
			}
		}
	}

	private correction(msg: Fields): void {
		const synthetic = Boolean(msg.synthetic)
		const steering = Boolean(msg.steering)
		if (
			msg.role === "user" &&
			(msg.attribution === null ||
				msg.attribution === undefined ||
				msg.attribution === "user") &&
			this.state.has("assistant") &&
			!synthetic &&
			(steering || correction.test(body(msg)))
		) {
			this.lead("possible-correction", "user")
		}
	}
	private observe(row: Row & { id: string }): void {
		const kind = row.type
		const msg = kind === "custom_message" ? row : fields(row.message)
		const hasCustomType = Boolean(row.customType)
		const custom = hasCustomType ? row.customType : msg.customType
		if (
			msg.role === "user" ||
			kind === "session_init" ||
			kind === "reset_boundary" ||
			custom === "skill-prompt"
		) {
			this.remember("turn", row.id)
		}
		if (msg.role === "assistant") this.assistant(msg)
		if (!this.ref) return
		if (msg.role === "toolResult") this.result(msg)
		if (typeof custom === "string" || msg.toolName === "wait") {
			this.custom(custom, row, msg)
		}
		this.correction(msg)
		if (this.evidence.full) this.evidence.delivery(row, msg, custom, this.ref)
		if (kind === "model_usage") this.model(row, label(row.purpose))
		else if (
			kind === "compaction" ||
			kind === "reset_boundary" ||
			kind === "branch_summary"
		) {
			this.lead(kind, "context")
		} else if (kind === "model_change") {
			const fallback = Boolean(row.fallback)
			if (fallback) this.lead("model-fallback", label(row.modelId))
		}
	}
}
