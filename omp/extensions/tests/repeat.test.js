import { describe, expect, it } from "bun:test"

import repeat from "../repeat.ts"

/** @param {unknown[]} branch Session entries, shared by processes that open the same session. */
const session = (branch = []) => {
	const events = new Map()
	/** @type {string[]} */
	const prompts = []
	/** @type {string[]} */
	const notices = []
	let idle = true
	const ctx = {
		agent: { kind: "main" },
		isIdle: () => idle,
		sessionManager: { getBranch: () => branch },
		ui: {
			/** @param {string} message */
			notify(message) {
				notices.push(message)
			},
		},
	}
	repeat({
		appendEntry: (customType, data) => {
			branch.push({ customType, data: structuredClone(data), type: "custom" })
		},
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
	const emit = (name, event = {}) => events.get(name)?.(event, ctx)
	return {
		emit,
		notices,
		prompts,
		/** @param {string} args */
		start: async (args) => emit("repeat", args),
		/** @param {string} text */
		steer(text) {
			idle = false
			emit("input", { source: "interactive", text })
			idle = true
		},
		/** @param {string} text */
		say(text) {
			emit("input", { source: "interactive", text })
		},
		/**
		 * Ends a turn. Like the host, skips `session_stop` for aborted turns.
		 *
		 * @param {string} text
		 */
		stop(text, stopReason = "stop") {
			const result =
				stopReason === "aborted"
					? undefined
					: emit("session_stop", {
							last_assistant_message: {
								content: [{ text, type: "text" }],
								role: "assistant",
								stopReason,
							},
						})
			emit("agent_end", { willContinue: Boolean(result) })
			return result
		},
		/** Runs one tool, `edit` by default. */
		work(toolName = "edit", input = {}) {
			emit("tool_result", { input, isError: false, toolName })
		},
	}
}

describe("/repeat [N] instruction", () => {
	it("keeps going without a limit until the goal is met", async () => {
		const run = session()
		const goal = "Fix every failing test.\nKeep behavior."
		await run.start(goal)
		expect(run.prompts[0]).toContain(goal)
		for (let i = 2; i < 40; i += 1) {
			run.work("bash")
			const next = run.stop("Fixed another test.")
			expect(next.decision).toBe("block")
			expect(next.reason).toContain(goal)
			expect(next.reason).toContain(`(pass ${i})`)
		}
		run.work("bash")
		expect(run.stop("Report.\nGoal met: all tests pass")).toBeUndefined()
		expect(run.stop("Anything else.")).toBeUndefined()
		expect(run.notices).toStrictEqual([])
	})

	it.each([
		"",
		"Summary without a verdict.",
		"Goal met:",
		"Pass 1/3 unmet: one failure",
		"Goal met: tests pass\nOne more thing.",
	])("continues after '%s'", async (text) => {
		const run = session()
		await run.start("Fix failures")
		run.work()
		expect(run.stop(text).decision).toBe("block")
	})

	it("continues when the output limit cuts a turn off", async () => {
		const run = session()
		await run.start("Fix failures")
		run.work()
		expect(run.stop("Half a sen", "length").decision).toBe("block")
	})

	it("stops at an explicit limit", async () => {
		const run = session()
		await run.start("2 Fix failures")
		run.work()
		expect(run.stop("One left.").reason).toContain("(pass 2 of 2)")
		run.work()
		expect(run.stop("One left.")).toBeUndefined()
		expect(run.notices).toHaveLength(1)
	})

	it("accepts a formatted final line", async () => {
		const run = session()
		await run.start("Fix failures")
		run.work()
		expect(run.stop("**Goal met:** all tests pass")).toBeUndefined()
	})

	it("keeps the current pass through compaction", async () => {
		const run = session()
		await run.start("Fix failures")
		run.work()
		const next = run.stop("Two left.")
		expect(run.emit("session.compacting").context).toContain(next.reason)
	})

	it.each(["", "2", "0 go", "-1 go", "1.5 go", "/repeat go", "2 /repeat go"])(
		"rejects '%s' before starting work",
		async (args) => {
			const run = session()
			await run.start(args)
			expect(run.prompts).toStrictEqual([])
			expect(run.notices).toHaveLength(1)
		},
	)
})

describe("/repeat convergence", () => {
	it.each([
		["edit", {}],
		["ast_edit", {}],
		["write", { path: "parser.ts" }],
	])("requires a clean pass after %s", async (tool, input) => {
		const run = session()
		await run.start("simplify the parser")
		run.work(tool, input)
		const next = run.stop("Goal met: tests pass")
		expect(next.decision).toBe("block")
		expect(next.reason).toContain("(pass 2)")
		run.work("write", { path: "agent://peer" })
		expect(run.stop("Goal met: nothing worthwhile left")).toBeUndefined()
	})

	it("pauses when turns end twice without any work", async () => {
		const run = session()
		await run.start("Fix failures")
		expect(run.stop("Continuing.").reason).toContain("(pass 1)")
		expect(run.stop("Continuing.")).toBeUndefined()
		expect(run.notices).toHaveLength(1)
		await run.start("")
		expect(run.prompts).toHaveLength(2)
		expect(run.stop("Continuing.").decision).toBe("block")
	})
})

describe("/repeat and the user", () => {
	it("keeps working after steering and questions", async () => {
		const run = session()
		await run.start("simplify the parser")
		run.work()
		run.steer("Why did you merge those?")
		expect(run.stop("Because they were identical.").decision).toBe("block")
		run.steer("Include the lexer.")
		expect(run.stop("Will do.").reason).toContain("simplify the parser")
	})

	it.each(["stop", "Please stop repeating.", "cancel", "abort"])(
		"ends on '%s'",
		async (text) => {
			const run = session()
			await run.start("Fix failures")
			run.work()
			run.steer(text)
			expect(run.stop("One left.")).toBeUndefined()
			await run.start("")
			expect(run.prompts).toHaveLength(1)
		},
	)

	it("ends when the user replaced the task", async () => {
		const run = session()
		await run.start("Fix failures")
		expect(run.stop("Goal dropped: explained the config")).toBeUndefined()
		run.say("continue")
		expect(run.stop("Sure.")).toBeUndefined()
	})

	it("resumes a blocked run with the user's answer", async () => {
		const run = session()
		await run.start("Fix failures")
		run.work()
		expect(run.stop("Goal blocked: need the API key")).toBeUndefined()
		run.say("It's in the vault now.")
		run.work()
		expect(run.stop("One left.").decision).toBe("block")
	})

	it.each(["aborted", "error"])(
		"pauses on %s until asked to go on",
		async (reason) => {
			const run = session()
			await run.start("Fix failures")
			run.work()
			expect(run.stop("", reason)).toBeUndefined()
			run.say("Explain the configuration.")
			expect(run.stop("It sets the timeout.")).toBeUndefined()
			run.say("proceed")
			run.work()
			expect(run.stop("One left.").decision).toBe("block")
		},
	)

	it("keeps going after a message sent while a background job runs", async () => {
		const run = session()
		await run.start("Fix failures")
		run.work()
		run.emit("agent_end", { awaitingAsyncWork: true, willContinue: true })
		run.say("Coordinate with the other sessions.")
		expect(run.stop("Verified.").decision).toBe("block")
	})
})

/** Starts a run, finishes one pass, then exits mid-turn. */
const exited = async () => {
	/** @type {unknown[]} */
	const branch = []
	const first = session(branch)
	await first.start("20 simplify the parser")
	first.work()
	first.stop("Merged two helpers.")
	first.emit("session_shutdown")
	first.emit("agent_end", {})
	const second = session(branch)
	second.emit("session_start")
	return second
}

describe("/repeat across processes", () => {
	it("continues where it was after a restart", async () => {
		const run = await exited()
		run.work("bash")
		const next = run.stop("Checked the lexer.")
		expect(next.reason).toContain("simplify the parser")
		expect(next.reason).toContain("(pass 3 of 20)")
	})

	it("doesn't trust 'met' for the pass the restart interrupted", async () => {
		const run = await exited()
		expect(run.stop("Goal met: nothing left").decision).toBe("block")
	})

	it.each([
		["continue", true],
		["Explain the configuration.", false],
	])("after reopening, '%s' resumes: %s", async (text, resumes) => {
		const run = await exited()
		run.say(text)
		run.work()
		expect(Boolean(run.stop("Done with that."))).toBe(resumes)
	})

	it("follows the branch the user moves to", async () => {
		/** @type {unknown[]} */
		const branch = []
		const run = session(branch)
		await run.start("Fix failures")
		branch.length = 0
		run.emit("session_tree")
		run.work()
		expect(run.stop("One left.")).toBeUndefined()
	})

	it("ends on /clear", async () => {
		const run = session()
		await run.start("Fix failures")
		run.emit("session_clear")
		run.work()
		expect(run.stop("One left.")).toBeUndefined()
	})
})
