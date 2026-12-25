import { expect, onTestFinished, test } from "bun:test"
import { mkdtempSync, rmSync, utimesSync } from "node:fs"
import { tmpdir } from "node:os"
import { join } from "node:path"

import { install } from "../tool-feedback.ts"

/** @param {string} marker */
const session = (marker) => {
	const events = new Map()
	install({ on: (name, handler) => events.set(name, handler) }, marker)
	return {
		tool_call: events.get("tool_call"),
		tool_result: events.get("tool_result"),
	}
}
const lookup = { toolName: "mcp__context7_query_docs" }
const quota = {
	...lookup,
	content: [
		{
			type: "text",
			text: "Error: Monthly quota reached. You'll receive 20 bonus API requests tomorrow.",
		},
	],
}

test("shares a temporary Context7 cooldown across sessions", async () => {
	const dir = mkdtempSync(join(tmpdir(), "feedback-"))
	onTestFinished(() => rmSync(dir, { recursive: true, force: true }))
	const marker = join(dir, "missing", "quota")
	const worker = session(marker)
	const parent = session(marker)

	await parent.tool_result({ ...quota, toolName: "read" })
	await parent.tool_result({
		...lookup,
		content: [{ type: "text", text: "ordinary failure" }],
	})
	expect(worker.tool_call(lookup)).toBeUndefined()

	const reply = await parent.tool_result(quota)
	expect(Object.keys(reply)).toStrictEqual(["additionalContext"])
	expect(worker.tool_call(lookup).block).toBe(true)
	expect(
		worker.tool_call({ toolName: "mcp__context7_resolve_library_id" }).block,
	).toBe(true)
	expect(worker.tool_call({ toolName: "bash" })).toBeUndefined()

	utimesSync(marker, 0, 0)
	expect(worker.tool_call(lookup)).toBeUndefined()
	await parent.tool_result(quota)
	expect(worker.tool_call(lookup).block).toBe(true)
})
