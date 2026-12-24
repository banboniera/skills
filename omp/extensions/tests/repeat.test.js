import { describe, expect, it } from "bun:test"

import repeat from "../repeat.ts"

const session = () => {
	const events = new Map()
	/** @type {string[]} */
	const prompts = []
	/** @type {string[]} */
	const notices = []
	let idle = true
	const ctx = {
		agent: { kind: "main" },
		isIdle: () => idle,
		// After /clear or /fresh, this ID differs from the one in stop events.
		sessionManager: { getSessionId: () => "transcript" },
		ui: {
			/** @param {string} message */
			notify(message) {
				notices.push(message)
			},
		},
	}
	repeat({
		on: (name, handler) => events.set(name, handler),
		registerCommand: (name, command) => events.set(name, command.handler),
		sendUserMessage: async (prompt) => {
			if (typeof prompt !== "string") throw new TypeError("Expected text")
			prompts.push(prompt)
		},
	})
	/**
	 * @param {string} name
	 * @param {unknown} event
	 */
	const emit = (name, event) => events.get(name)?.(event, ctx)
	return {
		emit,
		notices,
		prompts,
		/** @param {string} args */
		start: async (args) => emit("repeat", args),
		/** @param {string} text */
		steer(text) {
			idle = false
			emit("input", { text })
		},
		/** @param {string} text */
		stop(text, stopReason = "stop") {
			return emit("session_stop", {
				last_assistant_message: {
					content: [{ text, type: "text" }],
					role: "assistant",
					stopReason,
				},
				session_id: "provider",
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
		expect(run.prompts[0]).toContain(goal)
		for (let i = 1; i < defaultLimit; i += 1) {
			const next = run.stop(`Pass ${i}/10 unmet: benchmark improved by 5%`)
			expect(next.decision).toBe("block")
			expect(next.reason).toContain(goal)
		}
		expect(
			run.stop("Pass 10/10 unmet: benchmark improved by 4%"),
		).toBeUndefined()
		expect(run.notices.at(-1)).toContain("10")
	})

	it("treats a leading number as a ceiling, not a required count", async () => {
		const run = session()
		const goal = "until /docs passes -- keep max 5 examples"
		await run.start(`3 ${goal}`)
		expect(run.prompts[0]).toContain(goal)
		const next = run.stop("Pass 1/3 unmet: two broken links remain")
		expect(next.reason).toContain(goal)
		expect(run.stop("Pass 2/3 done: all links passed")).toBeUndefined()
		expect(run.notices).toStrictEqual([])
	})

	it("enforces a one-pass limit even if the goal is unmet", async () => {
		const run = session()
		await run.start("1 Fix the failing test")
		expect(run.stop("Pass 1/1 unmet: one failure")).toBeUndefined()
		expect(run.notices).toHaveLength(1)
	})

	it("continues when a progress summary ends with the current unmet result", async () => {
		const run = session()
		await run.start("3 Fix failures")
		const next = run.stop("Fixed two tests.\nPass 1/3 unmet: one failure\n")
		expect(next.decision).toBe("block")
		expect(next.reason).toContain("Pass 2/3 unmet:")
	})

	it("preserves the current pass through compaction", async () => {
		const run = session()
		await run.start("3 Fix the failing tests")
		const next = run.stop("Pass 1/3 unmet: two tests failed")
		const summary = run.emit("session.compacting", { sessionId: "provider" })
		expect(summary.context).toContain(next.reason)
	})
})

describe("/repeat convergence", () => {
	it("requires a fresh clean pass after simplifying, even if checks pass", async () => {
		const run = session()
		await run.start("3 simplify the parser")
		run.emit("tool_result", { input: {}, isError: false, toolName: "edit" })
		const next = run.stop("Pass 1/3 done: removed duplicate logic, tests green")
		expect(next.decision).toBe("block")
		expect(next.reason).toContain("Pass 2/3")
		run.emit("tool_result", {
			input: { path: "agent://peer" },
			isError: false,
			toolName: "write",
		})
		expect(
			run.stop("Pass 2/3 done: only cosmetic changes remain"),
		).toBeUndefined()
		expect(run.notices).toStrictEqual([])
	})

	it("recovers a missing verdict without spending a work pass", async () => {
		const run = session()
		await run.start("2 improve readability")
		const review = run.stop("Removed two wrappers. All checks passed.")
		expect(review.decision).toBe("block")
		expect(review.reason).toMatch(readOnly)
		expect(
			run.emit("session.compacting", { sessionId: "provider" }),
		).toStrictEqual({
			context: [review.reason],
		})
		const next = run.stop("Pass 1/2 unmet: simplified two call sites")
		expect(next.reason).toContain("Pass 2/2")
		expect(run.stop("Pass 2/2 done: no worthwhile changes")).toBeUndefined()
		expect(run.notices).toStrictEqual([])
	})

	it("stops a blocked pass even after edits", async () => {
		const run = session()
		await run.start("3 simplify the parser")
		run.emit("tool_result", { input: {}, isError: false, toolName: "edit" })
		expect(run.stop("Pass 1/3 blocked: approval needed")).toBeUndefined()
		expect(run.notices).toStrictEqual([])
	})

	it("allows an objective goal to finish in the pass that fixes it", async () => {
		const run = session()
		await run.start("3 Fix the failing test")
		run.emit("tool_result", { input: {}, isError: false, toolName: "edit" })
		expect(run.stop("Pass 1/3 done: test passed")).toBeUndefined()
		expect(run.notices).toStrictEqual([])
	})

	it("respects the ceiling even after a productive last pass", async () => {
		const run = session()
		await run.start("1 simplify the parser")
		run.emit("tool_result", {
			input: { path: "parser.ts" },
			isError: false,
			toolName: "write",
		})
		expect(run.stop("Pass 1/1 done: merged duplicate parsers")).toBeUndefined()
		expect(run.notices).toHaveLength(1)
	})
})

describe("/repeat steering", () => {
	it("continues after coordination and scope updates during a pass", async () => {
		const run = session()
		await run.start("3 simplify the parser")
		run.steer("Coordinate changes with the other sessions.")
		run.steer("Include the lexer if needed.")
		const next = run.stop("Pass 1/3 unmet: simplified parsing; review remains")
		expect(next.decision).toBe("block")
		expect(next.reason).toContain("simplify the parser")
		expect(next.reason).toContain("Pass 2/3")
		expect(run.stop("Pass 2/3 done: no worthwhile changes")).toBeUndefined()
	})

	it("retains edits across steering and resets verdict recovery next pass", async () => {
		const run = session()
		await run.start("3 simplify the parser")
		run.emit("tool_result", { input: {}, isError: false, toolName: "edit" })
		run.steer("Use the existing test suite.")
		expect(run.stop("Pass 1/3 done: tests pass").reason).toContain("Pass 2/3")
		expect(run.stop("No more improvements.").reason).toMatch(readOnly)
		expect(run.stop("Pass 2/3 done: full review was clean")).toBeUndefined()
	})

	it.each(["stop", "Please stop repeating.", "cancel", "abort"])(
		"honors '%s' even if a pending verdict asks for another pass",
		async (text) => {
			const run = session()
			await run.start("3 Fix failures")
			run.steer(text)
			expect(run.stop("Pass 1/3 unmet: one failure")).toBeUndefined()
		},
	)

	it("does not demand a verdict after the user switches tasks", async () => {
		const run = session()
		await run.start("3 Fix failures")
		run.steer("Instead, explain the configuration.")
		expect(run.stop("The configuration sets the timeout.")).toBeUndefined()
		expect(run.stop("Pass 1/3 unmet: old result")).toBeUndefined()
	})

	it("continues after steering while idle awaiting a background job", async () => {
		const run = session()
		await run.start("3 simplify the parser")
		run.emit("agent_end", { awaitingAsyncWork: true, willContinue: true })
		run.emit("input", { text: "Coordinate with the other sessions." })
		run.emit("agent_start", {})
		const next = run.stop("Pass 1/3 unmet: verified the first simplification")
		expect(next.reason).toContain("Pass 2/3")
	})

	it("does not resume after a paused job ends without waking the agent", async () => {
		const run = session()
		await run.start("3 simplify the parser")
		run.emit("agent_end", { awaitingAsyncWork: true, willContinue: true })
		run.emit("agent_end", {})
		run.emit("input", { text: "Explain the configuration." })
		expect(run.stop("Pass 1/3 unmet: old result")).toBeUndefined()
	})

	it("does not resume interrupted work on the next idle input", async () => {
		const run = session()
		await run.start("3 Fix failures")
		run.emit("input", { text: "Explain the configuration." })
		expect(run.stop("Pass 1/3 unmet: old result")).toBeUndefined()
	})
})

describe("/repeat boundaries", () => {
	it.each([
		"",
		"2",
		"0 go",
		"-1 go",
		"1.5 go",
		"9007199254740992 go",
		"/repeat go",
		"2 /repeat go",
	])("rejects '%s' before starting work", async (args) => {
		const run = session()
		await run.start(args)
		expect(run.prompts).toStrictEqual([])
		expect(run.notices).toHaveLength(1)
	})

	it.each([
		"Summary without a verdict.",
		"Pass 1/3 done:",
		"Pass 1/3 unmet: ",
		"Pass 2/3 unmet: stale result",
		"Pass 1/3 unmet: one failure\nStop.",
	])("requests at most one read-only correction for '%s'", async (text) => {
		const run = session()
		await run.start("3 Fix failures")
		expect(run.stop(text).reason).toMatch(readOnly)
		expect(run.stop(text)).toBeUndefined()
		expect(run.notices).toHaveLength(1)
		expect(run.stop("Pass 1/3 unmet: one failure")).toBeUndefined()
	})

	it.each(["aborted", "error", "length"])("stops on %s", async (reason) => {
		const run = session()
		await run.start("3 Fix failures")
		expect(run.stop("Pass 1/3 unmet: one failure", reason)).toBeUndefined()
	})

	it.each([
		"session_clear",
		"session_switch",
		"session_branch",
		"session_tree",
		"session_shutdown",
	])("disarms the loop on %s", async (name) => {
		const run = session()
		await run.start("3 Fix failures")
		run.emit(name, { text: "stop" })
		expect(run.stop("Pass 1/3 unmet: one failure")).toBeUndefined()
	})
})
