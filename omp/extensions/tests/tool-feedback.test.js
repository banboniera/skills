import { expect, onTestFinished, test } from "bun:test"
import { mkdtempSync, rmSync, utimesSync } from "node:fs"
import { tmpdir } from "node:os"
import { join } from "node:path"

import { install } from "../tool-feedback.ts"

/** @param {string} dir */
const session = (dir) => {
	const events = new Map()
	install({ on: (name, handler) => events.set(name, handler) }, dir)
	return {
		tool_call: events.get("tool_call"),
		tool_result: events.get("tool_result"),
	}
}
const lookup = {
	toolName: "bash",
	input: { command: "mcp__context7_query_docs /example/lib question" },
}
const quota = {
	...lookup,
	isError: true,
	content: [
		{
			type: "text",
			text: "Error: Monthly quota reached. You'll receive 20 bonus API requests tomorrow.",
		},
	],
}

test("shares a temporary cooldown only across the affected profile", () => {
	const dir = mkdtempSync(join(tmpdir(), "feedback-"))
	onTestFinished(() => rmSync(dir, { recursive: true, force: true }))
	const worker = session(dir)
	const parent = session(dir)
	parent.tool_result({ ...quota, toolName: "read" })
	expect(worker.tool_call(lookup)).toBeUndefined()
	parent.tool_result({ ...quota, isError: false })
	expect(worker.tool_call(lookup).block).toBe(true)
	expect(
		worker.tool_call({ toolName: "mcp__context7_resolve_library_id" }).block,
	).toBe(true)
	expect(
		worker.tool_call({
			toolName: "bash",
			input: { command: "mcp__context7_query_docs --help" },
		}),
	).toBeUndefined()
	expect(session(join(dir, "other")).tool_call(lookup)).toBeUndefined()
	utimesSync(join(dir, "context7-quota"), 0, 0)
	expect(worker.tool_call(lookup)).toBeUndefined()
	parent.tool_result(quota)
	expect(worker.tool_call(lookup).block).toBe(true)
})

test("offers recovery advice without changing the denial or echoing input", () => {
	const events = session("")
	const reply = events.tool_result({
		...quota,
		content: [{ type: "text", text: 'Tool "bash" is blocked by tool policy.' }],
	})
	expect(Object.keys(reply)).toStrictEqual(["additionalContext"])
	expect(reply.additionalContext).toContain("read")
	expect(reply.additionalContext).not.toContain("example")
	expect(
		events.tool_result({
			...quota,
			content: [{ type: "text", text: "ordinary failure" }],
		}),
	).toBeUndefined()
	const missing = events.tool_result({
		...quota,
		content: [
			{
				type: "text",
				text: "bash: line 1: codegraph_explore: command not found",
			},
		],
	})
	expect(missing.additionalContext).toContain("mcp__codegraph_explore")
})
