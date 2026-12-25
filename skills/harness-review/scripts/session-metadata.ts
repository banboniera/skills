// Project journal entries onto a bounded vocabulary of observable metadata.
import { basename, dirname } from "node:path"

import { isObject } from "./session-journal.ts"

import type { Fields, Row } from "./session-journal.ts"

export const label = (value: unknown): string =>
	typeof value === "string" &&
	/^[a-zA-Z0-9_][a-zA-Z0-9_.:+-]{0,95}$/u.test(value) &&
	!/^(?:sk-|ghp_|github_pat_)/u.test(value)
		? value
		: "?"

export const fields = (value: unknown): Fields => (isObject(value) ? value : {})

export const items = (value: unknown): unknown[] =>
	Array.isArray(value) ? value : []

export const labels = (value: unknown): string[] =>
	[...new Set(items(value).map((item) => label(item)))].sort()

const body = (msg: Fields): string => {
	if (typeof msg.content === "string") return msg.content
	const parts: string[] = []
	for (const block of items(msg.content)) {
		if (
			isObject(block) &&
			block.type === "text" &&
			typeof block.text === "string"
		) {
			parts.push(block.text)
		}
	}
	return parts.join("\n")
}

export const nbytes = (text: string): number =>
	// Escaped, unpaired surrogates count as one replacement byte.
	Buffer.byteLength(
		text.isWellFormed() ? text : text.replaceAll(/[\uD800-\uDFFF]/gu, "?"),
	)

export type Context = Record<string, string | boolean | number | string[]>
export const context = (row: Row): Context => {
	const prompt = row.systemPrompt
	const text =
		typeof prompt === "string"
			? prompt
			: items(prompt)
					.filter((part) => typeof part === "string")
					.join("\n")
	const listing = /<skills>(?<skills>.*?)<\/skills>/su.exec(text)?.groups
		?.skills
	const info: Context = { agent: label(row.agent) }
	for (const key of [
		"readOnly",
		"restrictToolNames",
		"readSummarize",
		"perCallModel",
	]) {
		if (typeof row[key] === "boolean") info[key] = row[key]
	}
	for (const key of ["modelRole", "perCallThinkingLevel", "advisor"]) {
		const present = Boolean(row[key])
		if (present) info[key] = label(row[key])
	}
	for (const [key, name] of [
		["tools", "tools"],
		["mountedTools", "mounted"],
		["skills", "skills"],
		["hiddenSkills", "hidden_skills"],
	] as const) {
		if (key in row) info[name] = labels(row[key])
	}
	if (text) info.base_prompt_bytes = nbytes(text)
	if (listing !== undefined) {
		info.listed_skills = labels(
			Array.from(
				listing.matchAll(/^- (?<name>[^:\n]+):/gmu),
				(match) => match.groups?.name,
			),
		)
	}
	return info
}

const line = String.raw`(?:-\d+|L?\d+(?:(?:-|\.\.)(?:L?\d+)?|\+L?\d+)?)`
const selector = new RegExp(`:${line}(?:,:?${line})*$`, "u")

const uriKey = (path: string, resolved: unknown): string | undefined => {
	const head = path.slice("skill://".length).replace(/\/SKILL\.md$/u, "")
	if (!head || /:-?\d|:raw|\?/u.test(head)) return undefined
	const parts = head.split("/")
	if (
		parts.length > 1 &&
		(parts.length !== 2 ||
			typeof resolved !== "string" ||
			basename(resolved) !== "SKILL.md")
	) {
		return undefined
	}
	return `skill:${parts.map((item) => label(item)).join("/")}`
}

export type ReadKind = "read" | `${"uri" | "path"}${"" | "_raw" | "_range"}`
const readEvent = (
	target: string,
	resolved: unknown,
): [string, ReadKind] | undefined => {
	if (target.startsWith("rule://")) {
		return [`rule:${label(target.slice("rule://".length))}`, "read"]
	}
	const uri = target.startsWith("skill://")
	if (!uri && !target.includes("/SKILL.md")) return undefined
	// Strip selectors first: :L10-L40 can look like a skill ID.
	const base = target.replace(/:raw$/u, "")
	const plain = base.replace(selector, "")
	const path = plain.replace(/:raw$/u, "")
	if (!uri && !path.endsWith("/SKILL.md")) return undefined
	const key = uri
		? uriKey(path, resolved)
		: `skill:${label(basename(dirname(path)))}`
	if (!key) return undefined
	const kind = uri ? "uri" : "path"
	if (plain !== base) return [key, `${kind}_range`]
	if (plain !== target) return [key, `${kind}_raw`]
	return [key, kind]
}

export const readKeys = function* (
	path: unknown,
	details: Fields,
): Generator<[string, ReadKind]> {
	if (typeof path !== "string") return
	const paths = path
		.split(";")
		.map((part) => part.trim())
		.filter(Boolean)
	const resolved = paths.length === 1 ? details.resolvedPath : undefined
	const displayed = items(details.displayReadTargets)
	let linked: Set<string> | undefined
	if (paths.length > 1 && !Bun.deepEquals(paths, displayed)) {
		// Partial results need a link per target, still in request order.
		linked = new Set()
		const links = items(details.displayReadTargetLinks)
		for (const [index, target] of displayed.entries()) {
			const hasLink = Boolean(links[index])
			if (hasLink && typeof target === "string") linked.add(target)
		}
	}
	const notes = items(details.notes)
	for (const target of paths) {
		if (linked && !linked.has(target)) continue
		const prefix = `Could not read ${target}:`
		if (
			notes.some(
				(note) =>
					typeof note === "string" &&
					(note === prefix || note.startsWith(`${prefix} `)),
			)
		) {
			continue
		}
		const event = readEvent(target, resolved)
		if (event) yield event
	}
}

type Skill = [string, "invoked" | "autoload"]
const skillPrompt = (msg: Fields, text: string): Skill | undefined => {
	const invoked = /^\[IMPORTANT: User invoked the "(?<name>[^"]+)" skill/u.exec(
		text,
	)?.groups?.name
	if (invoked) return [label(invoked), "invoked"]
	const auto = /^Skill: .+[/\\](?<name>[^/\\]+)[/\\]SKILL\.md$/mu.exec(text)
		?.groups?.name
	if (auto) return [label(auto), "autoload"]
	const { name } = fields(msg.details)
	const named = Boolean(name)
	if (msg.customType === "skill-prompt" && named) {
		return [label(name), msg.attribution === "user" ? "invoked" : "autoload"]
	}
	return undefined
}

const canonicalOrder = (_key: string, value: unknown): unknown => {
	if (!isObject(value)) return value
	const keys = Object.keys(value)
	if (keys.length < 2) return value
	keys.sort()
	return Object.fromEntries(keys.map((key) => [key, value[key]]))
}

type Call = {
	tool: string
	id: string | undefined
	path?: string
	digest?: string
}

const calls = (msg: Fields, inWindow: boolean, full: boolean): Call[] => {
	const found: Call[] = []
	for (const block of items(msg.content)) {
		if (!isObject(block) || block.type !== "toolCall") continue
		const id = typeof block.id === "string" ? block.id : undefined
		if (!inWindow && id === undefined) continue
		const tool = label(block.name)
		const call: Call = { tool, id }
		if (full && tool === "read") {
			const { path } = fields(block.arguments)
			if (typeof path === "string") call.path = path
		}
		if (inWindow) {
			const canonical = JSON.stringify(block.arguments ?? null, canonicalOrder)
			call.digest = Bun.SHA256.hash(canonical, "hex")
		}
		found.push(call)
	}
	return found
}

const correction =
	/(?:^\s*(?:no|stop|wrong|actually)|(?<![\p{L}\p{N}_])(?:i (?:asked|said|told you|meant)|you (?:missed|forgot|ignored)|not what i|don't do that|do not do that))(?![\p{L}\p{N}_])/imu
const listingPrefix =
	/^(?:\[Skills\]|\[Rules\]|Available skills:|Available rules:)/u

export type Event = {
	row: Row & { id: string }
	msg: Fields
	custom: unknown
	calls?: Call[]
	skill?: Skill
	context?: Context
	correction?: boolean
	resultBytes?: number
	listing?: boolean
}

const consumeText = (result: Event, full: boolean): void => {
	const { msg, custom } = result
	const { role } = msg
	const synthetic = Boolean(msg.synthetic)
	const excluded = Boolean(msg.excludeFromContext)
	const delivery =
		full &&
		!excluded &&
		(role === "developer" || custom === "skill-prompt" || synthetic)
	const user =
		role === "user" &&
		!synthetic &&
		(msg.attribution === null ||
			msg.attribution === undefined ||
			msg.attribution === "user")
	const text = delivery || user || role === "toolResult" ? body(msg) : ""
	if (delivery) {
		const skill = skillPrompt(msg, text)
		if (skill) result.skill = skill
	}
	if (user) result.correction = Boolean(msg.steering) || correction.test(text)
	if (role === "toolResult") {
		result.resultBytes = nbytes(text)
		result.listing = full && listingPrefix.test(text)
	}
	msg.content = undefined
}

// Consume text before buffering the journal. Attribution and counting still
// depend on branch ancestry and copy detection during replay.
export const projectEvent = (
	row: Event["row"],
	inWindow: boolean,
	full: boolean,
): Event => {
	const msg = row.type === "custom_message" ? row : fields(row.message)
	const hasCustomType = Boolean(row.customType)
	const custom = hasCustomType ? row.customType : msg.customType
	const { role } = msg
	const result: Event = { row, msg, custom }
	if (role === "assistant") result.calls = calls(msg, inWindow, full)
	if (inWindow) {
		consumeText(result, full)
		if (row.type === "session_init") {
			if (full) result.context = context(row)
			row.systemPrompt = undefined
		}
	} else {
		// Ancestors only supply turn boundaries, assistant presence and call links.
		result.row = { type: row.type, id: row.id }
		result.msg = { role }
	}
	return result
}
