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

import type { JsonObject } from "../core.ts"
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
	deliveries: Record<string, string>
	observed: number
	unobserved: boolean
}
type Delivery = {
	via: string
	index: number
}

type Pending = Map<string, string | null>

export type Measurement = Usage & {
	mainIncomplete: boolean
	final: string
	decision_index: number | null
	delivery: { via: string | null; index: number | null; timing: string }
	loads: string[]
	workers: Workers
	target_touched: boolean
}

export class Observation {
	public delivery: Delivery | null = null
	public partial = false
	public contact: string | null = null
	public agent = ""
	public incomplete = false
	public tasks = 0
	private readonly resources = new Resources()
	private readonly skillFile: string | null
	private readonly installed: boolean
	private readonly decision: JsonObject | null
	private readonly skill: string | null
	private readonly tools: string[]
	private readonly match: RegExp | null
	private index = 0
	private decisionIndex: number | null = null
	private readonly loads = new Set<string>()
	private final = ""
	public constructor(
		skillFile: string | null,
		decision: JsonObject | null,
		installed: boolean,
	) {
		this.skillFile = skillFile
		this.decision = decision
		this.installed = installed
		this.skill = skillFile ? basename(dirname(skillFile)) : null
		this.tools =
			decision?.tools === null || decision?.tools === undefined
				? ["edit", "write", "ast_edit"]
				: names(decision.tools)
		if (
			decision?.match !== null &&
			decision?.match !== undefined &&
			typeof decision.match !== "string"
		) {
			throw new Error("invalid decision pattern")
		}
		// eslint-disable-next-line require-unicode-regexp -- suite authors' patterns keep non-Unicode RegExp semantics
		this.match = decision?.match ? new RegExp(decision.match) : null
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
		return {
			...this.resources.result(known),
			mainIncomplete: this.incomplete,
			final: this.final,
			decision_index: this.decisionIndex,
			delivery: {
				via: this.delivery?.via ?? null,
				index: this.delivery?.index ?? null,
				timing: this.timing(),
			},
			loads: [...this.loads].sort(),
			workers,
			target_touched:
				this.contact !== null ||
				(!this.installed && Object.keys(workers.deliveries).length > 0),
		}
	}

	private loaded(
		name: string,
		via: string,
		index: number,
		eligible = true,
	): void {
		if (!eligible && name === this.skill && this.installed) return
		if (this.decision) this.loads.add(`skill:${name}`)
		if (!this.delivery && name === this.skill) {
			if (!this.installed) this.contact = via
			else if (via === "partial") this.partial = true
			else this.delivery = { via, index }
		}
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
			matches(call, this.tools, this.match)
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
		let hadCalls = false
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
			for (const call of calls(message)) {
				hadCalls = true
				this.call(call, pending)
			}
		} else if (message.role === "toolResult") {
			this.resources.toolResult(message.isError)
			this.read(message, pending)
		}
		if (this.decision) this.final = answer(message, this.final, hadCalls)
	}

	private rules(rules: unknown = []): void {
		this.index++
		if (this.decision) {
			for (const name of names(rules)) this.loads.add(`rule:${name}`)
		}
	}

	private timing(): string {
		if (this.skill && this.incomplete && !this.delivery) return "unobserved"
		if (!this.skill || !this.installed) return "n/a"
		if (!this.delivery) return this.partial ? "partial" : "never"
		return this.decisionIndex === null ||
			this.delivery.index < this.decisionIndex
			? "timely"
			: "late"
	}
}
