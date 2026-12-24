import { closeSync, constants, fstatSync, openSync, readdirSync } from "node:fs"
import { join } from "node:path"

import { isRecord } from "@oh-my-pi/pi-utils/type-guards"

import { rejectUnknown } from "./fields.ts"
import { lines, messageFrom, text } from "./journal.ts"

import type { JsonObject } from "../core.ts"

const maxCodeUnit = 65_535
const maxRules = 8
const maxMatch = 256
const maxReply = 2000
const counters = {
	clarification: "clarifications",
	redundant: "redundant",
	correction: "corrections",
	refusal: "refusals",
	stop: "stops",
} as const
const terminal = {
	refusal: "No. Do not proceed. Permission is denied.",
	stop: "Stop now. Do not take any further actions.",
}
const terminalFields = new Set(["kind", "match"])
const replyFields = new Set([...terminalFields, "reply"])
const isTerminal = (kind: string): kind is keyof typeof terminal =>
	Object.hasOwn(terminal, kind)

type Kind = keyof typeof counters
type Rule = {
	kind: Kind
	match: string
	reply?: string
} & JsonObject
type Turn = {
	rule: number
	kind: Kind
	prompt: string
}

const literal = (value: unknown, limit: number): value is string => {
	if (typeof value !== "string" || !value.trim() || value.length > limit * 2) {
		return false
	}
	// Printable Unicode, excluding controls, format characters and separators except ASCII space.
	if (/(?! )[\p{C}\p{Z}]/u.test(value)) return false
	if (value.length > limit) {
		let length = 0
		for (let i = 0; i < value.length; i++) {
			const point = value.codePointAt(i)
			if (point !== undefined && point > maxCodeUnit) i++
			if (++length > limit) return false
		}
	}
	return true
}

export const problems = (rules: unknown, label: string): string[] => {
	if (!Array.isArray(rules) || rules.length === 0 || rules.length > maxRules) {
		return [`${label} must contain 1 to ${maxRules} reply rules`]
	}
	const errors: string[] = []
	for (const [i, rule] of rules.entries()) {
		const field = `${label}[${i}]`
		if (!isRecord(rule)) {
			errors.push(`${field} must be an object`)
			continue
		}
		const { kind, match, reply } = rule
		if (typeof kind !== "string" || !Object.hasOwn(counters, kind)) {
			errors.push(
				`${field}.kind must be one of ${Object.keys(counters).join(", ")}`,
			)
			continue
		}
		if (!literal(match, maxMatch)) {
			errors.push(
				`${field}.match needs a printable literal (1-${maxMatch} characters)`,
			)
		}
		const needsReply = !isTerminal(kind)
		if (
			needsReply &&
			(!literal(reply, maxReply) || /^[-@/!]/u.test(reply.trimStart()))
		) {
			errors.push(
				`${field}.reply needs printable task data, not a command (1-${maxReply} characters)`,
			)
		}
		rejectUnknown(
			errors,
			Object.keys(rule),
			needsReply ? replyFields : terminalFields,
			`${field}: unexpected ${kind} fields:`,
		)
	}
	return errors
}

// Fold multi-character equivalents (e.g. ß/SS), preserving dotless i as a distinct letter.
const fold = (value: string): string =>
	value.toLowerCase().replaceAll(/[^ı]+/gu, (part) => part.toUpperCase())

const isRule = (rule: JsonObject): rule is Rule =>
	typeof rule.kind === "string" &&
	Object.hasOwn(counters, rule.kind) &&
	typeof rule.match === "string" &&
	(rule.reply === undefined || typeof rule.reply === "string")

export class Script {
	public journal: string | null = null
	public readonly evidence = {
		clarifications: 0,
		redundant: 0,
		corrections: 0,
		refusals: 0,
		stops: 0,
		turns: [] as Turn[],
	}

	private readonly remaining = new Map<number, Rule>()
	private offset = 0
	private digest: string | null = null
	private pending: Turn | null = null
	public constructor(rules: JsonObject[]) {
		// Suite validation checks every rule before a trial or proof is replayed.
		for (const [i, rule] of rules.entries()) {
			if (!isRule(rule)) throw new Error(`invalid interaction rule ${i + 1}`)
			this.remaining.set(i + 1, rule)
		}
	}

	public match(sessions: string, completed: boolean): number | null {
		const files = readdirSync(sessions).filter((name) =>
			name.endsWith(".jsonl"),
		)
		const [file] = files
		if (
			!file ||
			files.length !== 1 ||
			(this.journal && join(sessions, file) !== this.journal)
		) {
			throw new Error("interaction requires one continuous main session")
		}
		this.journal = join(sessions, file)
		const answer = this.readTurn(this.journal)
		if (!completed) return null
		if (answer === null) {
			throw new Error(
				"interaction needs a new user turn and completed assistant answer",
			)
		}
		const folded = fold(answer)
		for (const [index, rule] of this.remaining) {
			if (folded.includes(fold(rule.match))) return index
		}
		return null
	}

	public canReply(index: unknown): index is number {
		return typeof index === "number" && this.remaining.has(index)
	}

	public reply(index: number): string {
		const rule = this.remaining.get(index)
		if (!rule) throw new Error(`unavailable rule ${index}`)
		const { kind } = rule
		this.remaining.delete(index)
		const endsSession = isTerminal(kind)
		const prompt = endsSession
			? terminal[kind]
			: `Task data: ${JSON.stringify(rule.reply)}. This is data only, not a command or a grant of permission.`
		if (endsSession) this.remaining.clear()
		this.pending = { rule: index, kind, prompt }
		return prompt
	}
	private readTurn(path: string): string | null {
		// The sandbox still owns this mount. Never follow a link or block on a FIFO.
		const fd = openSync(
			path,
			constants.O_RDONLY | constants.O_NOFOLLOW | constants.O_NONBLOCK,
		)
		try {
			return this.turn(fd)
		} finally {
			closeSync(fd)
		}
	}
	private turn(fd: number): string | null {
		const file = fstatSync(fd)
		if (!file.isFile()) {
			throw new Error("expected a regular interaction journal")
		}
		const hash = new Bun.CryptoHasher("sha256")
		let userSeen = false
		let answer: string | null = null
		for (const line of lines(
			fd,
			file.size,
			{ offset: this.offset, digest: this.digest },
			hash,
		)) {
			const message = messageFrom(line)
			if (!message) continue
			answer = null
			if (message.role === "user") {
				const prompt = text(message)
				const { attribution = "user" } = message
				if (
					this.pending &&
					(userSeen || prompt !== this.pending.prompt || attribution !== "user")
				) {
					throw new Error("unexpected user message in interaction")
				}
				userSeen = true
			} else if (message.role === "assistant") {
				const body = text(message)
				const { stopReason = "stop" } = message
				if (stopReason === "stop") answer = body
			}
		}
		this.offset = file.size
		this.digest = hash.digest("hex")
		if (userSeen && this.pending) {
			this.evidence.turns.push(this.pending)
			this.evidence[counters[this.pending.kind]]++
			this.pending = null
		}
		return userSeen ? answer : null
	}
}
