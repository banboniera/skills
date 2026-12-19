import { readSync } from "node:fs"

import { ConcatSink } from "@oh-my-pi/pi-utils/stream"
import { isRecord } from "@oh-my-pi/pi-utils/type-guards"

import type { JsonObject } from "../core.ts"

const bufferSize = 65_536

export const messageFrom = (line: string): JsonObject | null => {
	const entry: unknown = JSON.parse(line)
	if (isRecord(entry) && typeof entry.type === "string") {
		if (entry.type !== "message") return null
		if (isRecord(entry.message) && typeof entry.message.role === "string") {
			return entry.message
		}
	}
	throw new Error("malformed interaction journal entry")
}

export const text = (message: JsonObject): string | null => {
	const blocks = message.content
	if (message.role === "user" && typeof blocks === "string") return blocks
	if (!Array.isArray(blocks)) {
		throw new TypeError("malformed interaction message content")
	}
	const parts: string[] = []
	let toolCall = false
	for (const block of blocks) {
		if (!isRecord(block) || typeof block.type !== "string") {
			throw new TypeError("malformed interaction message content")
		}
		if (block.type === "toolCall") toolCall = true
		if (block.type === "text") {
			if (typeof block.text !== "string") {
				throw new TypeError("malformed interaction message content")
			}
			parts.push(block.text)
		}
	}
	return toolCall ? null : parts.join("\n")
}

// Verify the exact bytes already observed before trusting any appended messages.
export const lines = function* (
	fd: number,
	size: number,
	{ offset, digest: expected }: { offset: number; digest: string | null },
	hash: Bun.CryptoHasher,
): Generator<string> {
	const buffer = Buffer.allocUnsafe(Math.min(bufferSize, size))
	const changed = "interaction journal history changed across turns"
	const read = (remaining: number): Buffer => {
		const n = readSync(fd, buffer, 0, Math.min(buffer.length, remaining), null)
		if (!n) throw new Error(changed)
		const chunk = buffer.subarray(0, n)
		hash.update(chunk)
		return chunk
	}
	if (size < offset) throw new Error(changed)
	for (let remaining = offset; remaining > 0;) {
		remaining -= read(remaining).length
	}
	if (expected !== null && hash.copy().digest("hex") !== expected) {
		throw new Error(changed)
	}
	const decoder = new TextDecoder("utf-8", { fatal: true, ignoreBOM: true })
	const sink = new ConcatSink()
	let position = offset
	while (position < size) {
		const chunk = read(size - position)
		position += chunk.length
		for (const line of sink.appendAndFlushLines(chunk)) {
			yield decoder.decode(line)
		}
	}
	if (!sink.isEmpty) yield decoder.decode(sink.flush())
}
