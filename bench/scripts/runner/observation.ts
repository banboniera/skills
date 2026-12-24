import { basename, dirname } from "node:path"

import {
	answer,
	calls,
	entries,
	matches,
	optionalRecord,
	record,
	text,
} from "./observe.ts"
import { Resources } from "./resources.ts"

import type { JsonObject, Timing, Via } from "../core.ts"
import type { Decision } from "../suite/cases.ts"
import type { ToolCall } from "./observe.ts"
import type { Usage } from "./resources.ts"

const invoked = /^\[IMPORTANT: User invoked the "(?<name>[^"\n]+)" skill;/u
const autoloaded = /\n---\n\nSkill: (?<file>[^\n]+)(?=\n+(?:User: |$)|$)/u

const names = (value: unknown): string[] => {
	if (
		!Array.isArray(value) ||
		!value.every((name) => typeof name === "string")
	) {
		throw new Error("expected a list of names")
	}
	return value
}

export type Workers = {
	deliveries: Record<string, Via>
	observed: number
	unobserved: boolean
}
type Exposure = {
	via: Via
	index: number
}
const defaultTools = ["edit", "write", "ast_edit"]

type Pending = Map<string, string | null>

/** Metrics saved in `result.json`. */
export type TrialMetrics = Usage & {
	final: string
	decision_index: number | null
	delivery: { via: Via | null; index: number | null; timing: Timing }
	loads: string[]
	workers: Workers
	target_touched: boolean
}
export type Measurement = TrialMetrics & { mainIncomplete: boolean }

/**
 * One agent's journals. The main agent has a decision; a worker has none, so
 * its loads and final answer are not recorded.
 */
export class Observation {
	// The first full delivery of an installed skill, else the latest contact.
	public exposure: Exposure | null = null
	public agent = ""
	public incomplete = false
	public tasks = 0
	private readonly resources = new Resources()
	private readonly skillFile: string | null
	private readonly installed: boolean
	private readonly decision: { tools: string[]; match: RegExp | null } | null
	private readonly skill: string | null
	private index = 0
	private decisionIndex: number | null = null
	private readonly loads = new Set<string>()
	private final = ""
	public constructor(
		skillFile: string | null,
		decision: Decision | null,
		installed: boolean,
	) {
		this.skillFile = skillFile
		this.decision = decision && {
			tools: decision.tools ?? defaultTools,
			// eslint-disable-next-line require-unicode-regexp -- suite authors' patterns keep non-Unicode RegExp semantics
			match: decision.match ? new RegExp(decision.match) : null,
		}
		this.installed = installed
		this.skill = skillFile ? basename(dirname(skillFile)) : null
	}

	public journal(file: string): void {
		let assistantSeen = false
		this.tasks = 0
		const pending: Pending = new Map()
		for (const entry of entries(file)) {
			if (!entry) this.incomplete = true
			else if (entry.type === "model_usage") this.resources.bill(entry.usage)
			else if (entry.type === "message") {
				const message = record(entry.message)
				if (message.role === "assistant") assistantSeen = true
				this.message(message, pending)
			} else if (entry.type === "session_init" && !this.decision) {
				const hasAgent = Boolean(entry.agent)
				if (!hasAgent) continue
				if (typeof entry.agent !== "string") {
					throw new TypeError("invalid worker role")
				}
				this.agent = entry.agent
			} else if (entry.type === "ttsr_injection") {
				this.rules(entry.injectedRules)
			} else if (entry.type === "custom_message") {
				const excluded = Boolean(entry.excludeFromContext)
				if (excluded) continue
				if (entry.customType === "ttsr-injection") {
					this.rules(optionalRecord(entry.details)?.rules)
				} else if (entry.customType === "skill-prompt") this.skillPrompt(entry)
			}
		}
		if (pending.size > 0) this.resources.toolErrors = null
		if (!assistantSeen) this.incomplete = true
		for (const path of pending.values()) {
			if (path !== null) this.incomplete = true
		}
	}

	public absorb(child: Observation): void {
		this.resources.absorb(child.resources, child.agent)
	}
	public result(workers: Workers): Measurement {
		// Resources of an unobserved session or worker are unknown, not zero.
		const known = !this.incomplete && !workers.unobserved
		const delivery = this.delivered()
		return {
			...this.resources.result(known),
			mainIncomplete: this.incomplete,
			final: this.final,
			decision_index: this.decisionIndex,
			delivery: {
				via: delivery?.via ?? null,
				index: delivery?.index ?? null,
				timing: this.timing(delivery),
			},
			loads: [...this.loads].sort(),
			workers,
			target_touched:
				!this.installed &&
				(this.exposure !== null || Object.keys(workers.deliveries).length > 0),
		}
	}

	private delivered(): Exposure | null {
		return this.installed && this.exposure?.via !== "partial"
			? this.exposure
			: null
	}

	private loaded(name: string, via: Via, index: number, eligible = true): void {
		if (!eligible && name === this.skill && this.installed) return
		if (this.decision) this.loads.add(`skill:${name}`)
		if (name === this.skill && !this.delivered()) this.exposure = { via, index }
	}

	private call(call: ToolCall, pending: Pending): void {
		if (typeof call.id !== "string") throw new TypeError("missing tool call id")
		const index = this.index++
		const { name, arguments: args } = call
		this.resources.toolCalls.set(
			name,
			(this.resources.toolCalls.get(name) ?? 0) + 1,
		)
		if (
			this.decision &&
			this.decisionIndex === null &&
			matches(call, this.decision.tools, this.decision.match)
		) {
			this.decisionIndex = index
		}
		pending.set(
			call.id,
			name === "read" && typeof args.path === "string" ? args.path : null,
		)
		if (name === "task") {
			this.tasks += Array.isArray(args.tasks) ? args.tasks.length : 1
		}
	}

	private read(message: JsonObject, pending: Pending): void {
		if (typeof message.toolCallId !== "string") {
			throw new TypeError("missing tool result id")
		}
		const path = pending.get(message.toolCallId)
		pending.delete(message.toolCallId)
		const failed = Boolean(message.isError)
		if (path === null || path === undefined || failed) return
		const index = this.index++
		const file = optionalRecord(message.details)?.resolvedPath ?? null
		if (file !== null && typeof file !== "string") {
			throw new Error("invalid resolved path")
		}
		this.readPath(path, index, file)
	}
	private readPath(path: string, index: number, file: string | null): void {
		const [scheme, ref] = path.split("://", 2)
		const head = ref?.split(":", 1)[0]
		const via = /:-?\d+[^/]*$/u.test(path) ? "partial" : "read"
		if (scheme === "rule" && head) this.loads.add(`rule:${head}`)
		else if (file && file === this.skillFile && this.skill) {
			this.loaded(this.skill, via, index)
		} else if (
			!file &&
			scheme === "skill" &&
			head &&
			(!head.includes("/") || head.endsWith("/SKILL.md"))
		) {
			this.loaded(head.replace(/\/SKILL\.md$/u, ""), via, index)
		} else if (file && basename(file) === "SKILL.md") {
			this.loaded(basename(dirname(file)), via, index, false)
		}
	}

	private skillPrompt(entry: JsonObject): void {
		const content = text(entry.content)
		const name = invoked.exec(content)?.groups?.name
		if (name) this.loaded(name, "invoked", this.index++)
		else {
			const file = autoloaded.exec(content)?.groups?.file
			if (file && basename(file) === "SKILL.md") {
				this.loaded(
					basename(dirname(file)),
					"autoload",
					this.index++,
					file === this.skillFile,
				)
			}
		}
	}

	private message(message: JsonObject, pending: Pending): void {
		if (typeof message.role !== "string" || !message.role) {
			this.incomplete = true
		} else if (message.role === "assistant") {
			this.resources.bill(message.usage)
			const hasIdentity = Boolean(message.provider) && Boolean(message.model)
			if (hasIdentity) {
				if (
					typeof message.provider !== "string" ||
					typeof message.model !== "string"
				) {
					throw new TypeError("invalid model identity")
				}
				this.resources.models.add(`${message.provider}/${message.model}`)
			}
			for (const call of calls(message)) this.call(call, pending)
		} else if (message.role === "toolResult") {
			this.resources.toolResult(message.isError)
			this.read(message, pending)
		}
		if (this.decision) this.final = answer(message, this.final)
	}

	private rules(rules: unknown = []): void {
		this.index++
		if (this.decision) {
			for (const name of names(rules)) this.loads.add(`rule:${name}`)
		}
	}

	private timing(delivery: Exposure | null): Timing {
		if (this.skill && this.incomplete && !delivery) return "unobserved"
		if (!this.skill || !this.installed) return "n/a"
		if (!delivery) return this.exposure ? "partial" : "never"
		return this.decisionIndex === null || delivery.index < this.decisionIndex
			? "timely"
			: "late"
	}
}
