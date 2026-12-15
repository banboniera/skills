import assert from "node:assert/strict"
import { describe, it } from "node:test"

import repeat from "../repeat.ts"

function session() {
	const events = new Map()
	const prompts = []
	const notices = []
	const ctx = {
		agent: { kind: "main" },
		isIdle: () => true,
		sessionManager: { getSessionId: () => "main" },
		ui: {
			notify(message) {
				notices.push(message)
			},
		},
	}
	repeat({
		on: (name, handler) => events.set(name, handler),
		registerCommand: (name, command) => events.set(name, command.handler),
		sendUserMessage: (prompt) => {
			prompts.push(prompt)
			return Promise.resolve()
		},
	})
	function emit(name, event) {
		return events.get(name)?.(event, ctx)
	}
	return {
		emit,
		notices,
		prompts,
		start: (args) => emit("repeat", args),
		stop(text, stopReason = "stop") {
			return emit("session_stop", {
				// biome-ignore lint/style/useNamingConvention: OMP event field.
				last_assistant_message: {
					content: [{ text, type: "text" }],
					role: "assistant",
					stopReason,
				},
				// biome-ignore lint/style/useNamingConvention: OMP event field.
				session_id: "main",
				signal: new AbortController().signal,
			})
		},
	}
}

const defaultLimit = 10
const readOnly = /read-only/iu

describe("/repeat [N] instruction", () => {
	it("keeps the whole goal intact and stops after ten unmet passes", async () => {
		const run = session()
		const goal =
			"Improve execution time until gains are negligible.\nKeep behavior and avoid overengineering."
		await run.start(goal)
		assert.ok(run.prompts[0].includes(goal))
		for (let i = 1; i < defaultLimit; i += 1) {
			const next = run.stop(`Pass ${i}/10 unmet: benchmark improved by 5%`)
			assert.equal(next.decision, "block")
			assert.ok(next.reason.includes(goal))
		}
		assert.equal(
			run.stop("Pass 10/10 unmet: benchmark improved by 4%"),
			undefined,
		)
		assert.ok(run.notices.at(-1).includes("10"))
	})
	it("treats a leading number as a ceiling, not a required count", async () => {
		const run = session()
		const goal = "until /docs passes -- keep max 5 examples"
		await run.start(`3 ${goal}`)
		assert.ok(run.prompts[0].includes(goal))
		const next = run.stop("Pass 1/3 unmet: two broken links remain")
		assert.ok(next.reason.includes(goal))
		assert.equal(run.stop("Pass 2/3 done: all links passed"), undefined)
		assert.deepEqual(run.notices, [])
	})
	it("enforces a one-pass limit even if the goal is unmet", async () => {
		const run = session()
		await run.start("1 Fix the failing test")
		assert.equal(run.stop("Pass 1/1 unmet: one failure"), undefined)
		assert.equal(run.notices.length, 1)
	})
	it("continues when a progress summary ends with the current unmet result", async () => {
		const run = session()
		await run.start("3 Fix failures")
		const next = run.stop("Fixed two tests.\nPass 1/3 unmet: one failure\n")
		assert.equal(next.decision, "block")
		assert.ok(next.reason.includes("Pass 2/3 unmet:"))
	})
	it("preserves the current pass through compaction", async () => {
		const run = session()
		await run.start("3 Fix the failing tests")
		const next = run.stop("Pass 1/3 unmet: two tests failed")
		const summary = run.emit("session.compacting", { sessionId: "main" })
		assert.ok(summary.context.includes(next.reason))
	})
})

describe("/repeat convergence", () => {
	it("requires a fresh clean pass after simplifying, even if checks pass", async () => {
		const run = session()
		await run.start("3 simplify the parser")
		run.emit("tool_result", { input: {}, isError: false, toolName: "edit" })
		const next = run.stop("Pass 1/3 done: removed duplicate logic, tests green")
		assert.equal(next.decision, "block")
		assert.ok(next.reason.includes("Pass 2/3"))
		run.emit("tool_result", {
			input: { path: "agent://peer" },
			isError: false,
			toolName: "write",
		})
		assert.equal(
			run.stop("Pass 2/3 done: only cosmetic changes remain"),
			undefined,
		)
		assert.deepEqual(run.notices, [])
	})
	it("recovers a missing verdict without spending a work pass", async () => {
		const run = session()
		await run.start("2 improve readability")
		const review = run.stop("Removed two wrappers. All checks passed.")
		assert.equal(review.decision, "block")
		assert.match(review.reason, readOnly)
		assert.deepEqual(run.emit("session.compacting", { sessionId: "main" }), {
			context: [review.reason],
		})
		const next = run.stop("Pass 1/2 unmet: simplified two call sites")
		assert.ok(next.reason.includes("Pass 2/2"))
		assert.equal(run.stop("Pass 2/2 done: no worthwhile changes"), undefined)
		assert.deepEqual(run.notices, [])
	})
	it("stops a blocked pass even after edits", async () => {
		const run = session()
		await run.start("3 simplify the parser")
		run.emit("tool_result", { input: {}, isError: false, toolName: "edit" })
		assert.equal(run.stop("Pass 1/3 blocked: approval needed"), undefined)
		assert.deepEqual(run.notices, [])
	})
	it("allows an objective goal to finish in the pass that fixes it", async () => {
		const run = session()
		await run.start("3 Fix the failing test")
		run.emit("tool_result", { input: {}, isError: false, toolName: "edit" })
		assert.equal(run.stop("Pass 1/3 done: test passed"), undefined)
		assert.deepEqual(run.notices, [])
	})
	it("respects the ceiling even after a productive last pass", async () => {
		const run = session()
		await run.start("1 simplify the parser")
		run.emit("tool_result", {
			input: { path: "parser.ts" },
			isError: false,
			toolName: "write",
		})
		assert.equal(run.stop("Pass 1/1 done: merged duplicate parsers"), undefined)
		assert.equal(run.notices.length, 1)
	})
})

describe("/repeat boundaries", () => {
	for (const args of [
		"",
		"2",
		"0 go",
		"-1 go",
		"1.5 go",
		"9007199254740992 go",
		"/repeat go",
		"2 /repeat go",
	]) {
		it(`rejects '${args}' before starting work`, async () => {
			const run = session()
			await run.start(args)
			assert.deepEqual(run.prompts, [])
			assert.equal(run.notices.length, 1)
		})
	}
	for (const text of [
		"Summary without a verdict.",
		"Pass 1/3 done:",
		"Pass 1/3 unmet: ",
		"Pass 2/3 unmet: stale result",
		"Pass 1/3 unmet: one failure\nStop.",
	]) {
		it(`requests at most one read-only correction for '${text}'`, async () => {
			const run = session()
			await run.start("3 Fix failures")
			assert.match(run.stop(text).reason, readOnly)
			assert.equal(run.stop(text), undefined)
			assert.equal(run.notices.length, 1)
			assert.equal(run.stop("Pass 1/3 unmet: one failure"), undefined)
		})
	}
	for (const reason of ["aborted", "error", "length"]) {
		it(`stops on ${reason}`, async () => {
			const run = session()
			await run.start("3 Fix failures")
			assert.equal(run.stop("Pass 1/3 unmet: one failure", reason), undefined)
		})
	}
	for (const name of [
		"input",
		"session_clear",
		"session_switch",
		"session_branch",
		"session_tree",
		"session_shutdown",
	]) {
		it(`disarms the loop on ${name}`, async () => {
			const run = session()
			await run.start("3 Fix failures")
			run.emit(name, { text: "stop" })
			assert.equal(run.stop("Pass 1/3 unmet: one failure"), undefined)
		})
	}
})
