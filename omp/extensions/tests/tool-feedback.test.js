import assert from "node:assert/strict"
import { mkdtempSync, rmSync, utimesSync } from "node:fs"
import { tmpdir } from "node:os"
import { join } from "node:path"
import { it } from "node:test"
import { install } from "../tool-feedback.ts"

function session(dir) {
	const events = {}
	install({ on: (name, handler) => { events[name] = handler } }, dir)
	return events
}
const lookup = { toolName: "bash", input: { command: "mcp__context7_query_docs /example/lib question" } }
const quota = { ...lookup, isError: true, content: [{ type: "text", text: "Error: Monthly quota reached. You'll receive 20 bonus API requests tomorrow." }] }

it("shares a temporary cooldown only across the affected profile", t => {
	const dir = mkdtempSync(join(tmpdir(), "feedback-"))
	t.after(() => rmSync(dir, { recursive: true, force: true }))
	const worker = session(dir)
	const parent = session(dir)
	parent.tool_result({ ...quota, toolName: "read" })
	assert.equal(worker.tool_call(lookup), undefined)
	parent.tool_result({ ...quota, isError: false })
	assert.equal(worker.tool_call(lookup).block, true)
	assert.equal(worker.tool_call({ toolName: "mcp__context7_resolve_library_id" }).block, true)
	assert.equal(worker.tool_call({ toolName: "bash", input: { command: "mcp__context7_query_docs --help" } }), undefined)
	assert.equal(session(join(dir, "other")).tool_call(lookup), undefined)
	utimesSync(join(dir, "context7-quota"), 0, 0)
	assert.equal(worker.tool_call(lookup), undefined)
	parent.tool_result(quota)
	assert.equal(worker.tool_call(lookup).block, true)
})

it("offers recovery advice without changing the denial or echoing input", () => {
	const events = session("")
	const reply = events.tool_result({ ...quota, content: [{ type: "text", text: 'Tool "bash" is blocked by tool policy.' }] })
	assert.deepEqual(Object.keys(reply), ["additionalContext"])
	assert.match(reply.additionalContext, /read/)
	assert.doesNotMatch(reply.additionalContext, /example/)
	assert.equal(events.tool_result({ ...quota, content: [{ type: "text", text: "ordinary failure" }] }), undefined)
	const missing = events.tool_result({ ...quota, content: [{ type: "text", text: "bash: line 1: codegraph_explore: command not found" }] })
	assert.match(missing.additionalContext, /mcp__codegraph_explore/)
})
