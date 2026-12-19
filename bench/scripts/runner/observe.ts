// The sandbox runs the calls and final commands from this read-only file without local dependencies.
import { closeSync, openSync, readdirSync, readSync, statSync } from "node:fs"
import { join } from "node:path"
import { parseArgs } from "node:util"

import type { JsonObject } from "../core.ts"

// Keep the journal's exact decimal text without changing tool arguments named "total".
export const amounts = new WeakMap<object, string>()
const rememberAmount = function (
	this: object,
	key: string,
	value: unknown,
	context?: { source?: string },
): unknown {
	if (key === "total" && typeof value === "number" && context?.source) {
		amounts.set(this, context.source)
	}
	return value
}

const BUFFER_SIZE = 65_536
const lines = function* (file: string): Generator<string> {
	const fd = openSync(file, "r")
	try {
		const buffer = Buffer.allocUnsafe(BUFFER_SIZE)
		const decoder = new TextDecoder("utf-8", { fatal: true, ignoreBOM: true })
		let partial = ""
		for (;;) {
			const n = readSync(fd, buffer, 0, buffer.length, null)
			if (!n) break
			const data = decoder.decode(buffer.subarray(0, n), { stream: true })
			let start = 0
			for (
				let end = data.indexOf("\n");
				end !== -1;
				end = data.indexOf("\n", start)
			) {
				yield partial + data.slice(start, end)
				partial = ""
				start = end + 1
			}
			partial += data.slice(start)
		}
		partial += decoder.decode()
		if (partial) yield partial
	} finally {
		closeSync(fd)
	}
}

const isObject = (value: unknown): value is JsonObject =>
	typeof value === "object" && value !== null && !Array.isArray(value)
export const record = (value: unknown): JsonObject => {
	if (!isObject(value)) {
		throw new Error("malformed journal object")
	}
	return value
}

export const optionalRecord = (value: unknown): JsonObject | null =>
	value === null || value === undefined ? null : record(value)

const parseEntry = (line: string): JsonObject | null => {
	try {
		const entry: unknown = JSON.parse(
			line,
			import.meta.main ? undefined : rememberAmount,
		)
		return isObject(entry) && typeof entry.type === "string" ? entry : null
	} catch (error) {
		if (!(error instanceof SyntaxError)) throw error
		// An interrupted append is a gap, not evidence of no delivery.
		return null
	}
}

export const entries = function* (file: string): Generator<JsonObject | null> {
	for (const line of lines(file)) yield parseEntry(line)
}

export const mainFiles = (session: string, directoryOnly = false): string[] => {
	const stat = statSync(session, { throwIfNoEntry: false })
	if (!stat) return []
	if (stat.isFile()) return directoryOnly ? [] : [session]
	const files = readdirSync(session, { withFileTypes: true })
		.filter((file) => file.isFile() && file.name.endsWith(".jsonl"))
		.map((file) => join(session, file.name))
	files.sort()
	return files
}

const messages = function* (session: string): Generator<JsonObject> {
	for (const file of mainFiles(session)) {
		for (const entry of entries(file)) {
			if (!entry) throw new Error(`Incomplete journal: ${file}`)
			if (entry.type === "message") yield record(entry.message)
		}
	}
}

export const text = (content: unknown): string => {
	if (typeof content === "string") return content
	if (!Array.isArray(content)) throw new TypeError("malformed message content")
	const parts: string[] = []
	for (const block of content) {
		if (block === null) throw new TypeError("malformed text block")
		if (!isObject(block) || block.type !== "text") continue
		if (typeof block.text !== "string") {
			throw new TypeError("malformed text block")
		}
		parts.push(block.text)
	}
	return parts.join("\n")
}

export type ToolCall = {
	id?: unknown
	name: string
	arguments: JsonObject
}

const isToolCall = (block: JsonObject): block is ToolCall =>
	typeof block.name === "string" && isObject(block.arguments)
export const calls = function* (message: JsonObject): Generator<ToolCall> {
	if (!Array.isArray(message.content)) {
		throw new TypeError("malformed assistant content")
	}
	for (const block of message.content) {
		if (!isObject(block) || typeof block.type !== "string") {
			throw new TypeError("malformed assistant block")
		}
		if (block.type !== "toolCall") continue
		if (typeof block.name !== "string") {
			throw new TypeError("malformed tool call")
		}
		if (!isToolCall(block)) throw new Error("malformed journal object")
		yield block
	}
}

// Measurement already visited every call; the standalone checker only needs the first.
export const answer = (
	message: JsonObject,
	previous: string,
	hadCalls?: boolean,
): string => {
	if (message.role === "user") return ""
	if (
		message.role !== "assistant" ||
		(hadCalls ?? !calls(message).next().done) ||
		message.stopReason === "aborted" ||
		message.stopReason === "error"
	) {
		return previous
	}
	return text(message.content).trim() || previous
}

export const matches = (
	call: ToolCall,
	tools: string[] | undefined,
	match: RegExp | null,
): boolean => {
	if (tools && !tools.includes(call.name)) return false
	if (!match) return true
	// Match the single-line JSON representation with spaces after separators.
	const args = JSON.stringify(call.arguments, null, 1)
		.replaceAll(/,\n +/gu, ", ")
		.replaceAll(/\n */gu, "")
	return match.test(args)
}

const cli = (): void => {
	const { positionals, values } = parseArgs({
		options: { tool: { type: "string" }, match: { type: "string" } },
		allowPositionals: true,
	})
	const [command, session] = positionals
	if (
		positionals.length !== 2 ||
		session === undefined ||
		!(
			command === "calls" ||
			(command === "final" && Object.keys(values).length === 0)
		)
	) {
		throw new SyntaxError(
			"usage: observe.ts calls SESSION [--tool NAME] [--match REGEX] | final SESSION",
		)
	}
	if (command === "calls") {
		const tools = values.tool === undefined ? undefined : [values.tool]
		// eslint-disable-next-line require-unicode-regexp -- --match patterns keep non-Unicode RegExp semantics
		const pattern = values.match === undefined ? null : new RegExp(values.match)
		for (const message of messages(session)) {
			if (message.role !== "assistant") continue
			for (const call of calls(message)) {
				if (matches(call, tools, pattern)) console.log(JSON.stringify(call))
			}
		}
	} else {
		let final = ""
		for (const message of messages(session)) final = answer(message, final)
		console.log(final)
	}
}

if (import.meta.main) {
	try {
		cli()
	} catch (error) {
		console.error(Error.isError(error) ? error.message : error)
		process.exitCode =
			error instanceof SyntaxError || error instanceof TypeError ? 2 : 1
	}
}
