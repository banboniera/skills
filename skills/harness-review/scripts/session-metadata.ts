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

export const body = (msg: Fields): string => {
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
	Buffer.byteLength(text.replaceAll(/[\uD800-\uDFFF]/gu, "?"))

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
		"advisor",
	]) {
		if (typeof row[key] === "boolean") info[key] = row[key]
	}
	for (const key of ["modelRole", "perCallThinkingLevel"]) {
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

type ReadKind = "read" | "uri" | "path" | "uri_range" | "path_range"
const readEvents = function* (
	target: string,
	resolved: unknown,
): Generator<[string, ReadKind]> {
	if (target.startsWith("rule://")) {
		yield [`rule:${label(target.slice("rule://".length))}`, "read"]
		return
	}
	const uri = target.startsWith("skill://")
	if (!uri && !target.includes("/SKILL.md")) return
	// Strip selectors first: :L10-L40 can look like a skill ID.
	const base = target.replace(/:raw$/u, "")
	const plain = base.replace(selector, "")
	const path = plain.replace(/:raw$/u, "")
	if (!uri && !path.endsWith("/SKILL.md")) return
	const key = uri
		? uriKey(path, resolved)
		: `skill:${label(basename(dirname(path)))}`
	if (!key) return
	if (plain === target) yield [key, "read"]
	yield [key, `${uri ? "uri" : "path"}${plain === base ? "" : "_range"}`]
}

export const readKeys = function* (
	path: unknown,
	text: string,
	details: Fields,
): Generator<[string, ReadKind]> {
	if (
		typeof path !== "string" ||
		/^(?:\[Skills\]|\[Rules\]|Available skills:|Available rules:)/u.test(text)
	) {
		return
	}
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
		yield* readEvents(target, resolved)
	}
}

export const skillPrompt = (
	msg: Fields,
): [string, "invoked" | "autoload"] | undefined => {
	const text = body(msg)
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

export const failed = (result: Fields): boolean => {
	const details = fields(result.details)
	const code = "exitCode" in details ? details.exitCode : result.exitCode
	return (
		result.isError === true ||
		(Number.isInteger(code) && code !== 0) ||
		result.status === "failed"
	)
}
