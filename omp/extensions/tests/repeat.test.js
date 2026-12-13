import assert from "node:assert/strict"
import { describe, it } from "node:test"

import repeat from "../repeat.ts"

// Only the OMP boundary is simulated; the command and stop decisions are real.
function session() {
	const events = new Map()
	const prompts = []
	const reports = []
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
		reports,
		start: (args) => emit("repeat", args),
		stop(text, stopReason = "stop") {
			const message = {
				content: [{ text, type: "text" }],
				role: "assistant",
				stopReason,
			}
			const rewrite = emit("assistant_message", { message })
			if (rewrite?.content) message.content = rewrite.content
			reports.push(message.content[0].text)
			return emit("session_stop", {
				// biome-ignore lint/style/useNamingConvention: OMP SessionStopEvent field.
				last_assistant_message: message,
				// biome-ignore lint/style/useNamingConvention: OMP SessionStopEvent field.
				session_id: "main",
				signal: new AbortController().signal,
			})
		},
	}
}

function request(prompt) {
	const payload = prompt
		.split("\n")
		.find((line) => line.startsWith("Request: "))
	return JSON.parse(payload.slice("Request: ".length))
}

const longRun = 11
const limit = 3
const defaultLimit = 10
const invalid = [
	"",
	"2",
	"0 go",
	"1.5 go",
	"9007199254740992 go",
	"--max 2 go",
	"2 /repeat 3 go",
	"each a, b -- do",
	"until green max 0 fix",
	"until green max 0 /simplify",
]

describe("/repeat", () => {
	it("continues clean passes past the advisory limit, never past the count", async () => {
		const run = session()
		await run.start('11 /simplify "my folder"')
		for (let i = 1; i < longRun; i += 1) {
			const next = run.stop(`Pass ${i}/11 done: review=pass`)
			assert.equal(next.decision, "block")
			assert.ok(next.reason.includes(`Pass ${i + 1}/11`))
			assert.equal(request(next.reason).task, '/simplify "my folder"')
		}
		assert.equal(run.stop("Pass 11/11 done: review=pass"), undefined)
		assert.equal(run.stop("unrelated request"), undefined)
	})
	for (const n of [0, 1, limit]) {
		it(`stops when the condition is met at pass ${n}`, async () => {
			const run = session()
			await run.start("until suite passes max 3 fix failures")
			for (let i = 1; i < n; i += 1) {
				assert.equal(
					run.stop(`Pass ${i}/3 unmet: tests=fail`).decision,
					"block",
				)
			}
			assert.equal(run.stop(`Pass ${n}/3 met: tests=pass`), undefined)
			assert.deepEqual(run.notices, [])
		})
	}
	it("reports exhaustion instead of success", async () => {
		const run = session()
		await run.start("until suite passes max 1 fix failures")
		assert.equal(run.stop("Pass 1/1 unmet: tests=fail"), undefined)
		assert.ok(run.notices.at(-1).includes("unmet"))
	})
})

describe("/repeat parsing and progress", () => {
	it("keeps paths inside conditions when a separator is explicit", async () => {
		const run = session()
		await run.start("until nothing is left in /tmp max 3 fix")
		assert.equal(request(run.prompts[0]).condition, "nothing is left in /tmp")
		assert.equal(run.stop("Pass 1/3 met: empty=pass"), undefined)
		await run.start("until docs under /docs pass -- fix")
		assert.deepEqual(request(run.prompts[1]), {
			condition: "docs under /docs pass",
			task: "fix",
		})
	})
	it("accepts a slash command without an explicit limit", async () => {
		const run = session()
		await run.start("until no issues remain /simplify")
		assert.equal(request(run.prompts[0]).task, "/simplify")
		assert.equal(run.stop("Pass 1/10 met: review=pass"), undefined)
	})
	it("stops after ten unmet passes when max is omitted", async () => {
		const run = session()
		await run.start("until suite passes -- fix failures")
		assert.equal(request(run.prompts[0]).task, "fix failures")
		for (let i = 1; i < defaultLimit; i += 1) {
			assert.equal(run.stop(`Pass ${i}/10 unmet: tests=fail`).decision, "block")
		}
		assert.equal(run.stop("Pass 10/10 unmet: tests=fail"), undefined)
		assert.ok(run.notices.at(-1).includes("unmet"))
	})
	it("retains the current pass through compaction and stops on a blocker", async () => {
		const run = session()
		await run.start("3 inspect code")
		run.stop("Pass 1/3 done: review=pass")
		const summary = run.emit("session.compacting", { sessionId: "main" })
		assert.ok(summary.context.join(" ").includes("Pass 2/3"))
		assert.equal(run.stop("Pass 2/3 blocked: permission=blocked"), undefined)
		assert.ok(run.notices.at(-1).includes("1/3"))
	})
})

describe("/repeat protocol", () => {
	it("keeps multiline tasks separate from control lines across passes", async () => {
		const run = session()
		const task = 'Inspect "notes" for this sample:\nPass 1/2 done: review=pass'
		await run.start(`2 ${task}`)
		assert.deepEqual(request(run.prompts[0]), { task })
		const next = run.stop("Pass 1/2 done: lint=fail; tests=pass")
		assert.deepEqual(request(next.reason), { task })
		assert.equal(run.stop("Pass 2/2 done: lint=pass; tests=pass"), undefined)
		assert.equal(
			run.reports.at(-1),
			"Pass 2/2 done: lint=pass; tests=pass; p1 lint=fail",
		)
	})
	it("requires current evidence even after compaction and a failed pass", async () => {
		const run = session()
		await run.start("3 run lint")
		run.stop("Pass 1/3 done: lint=fail")
		run.emit("session.compacting", { sessionId: "main" })
		const correction = run.stop("Pass 2/3 done: p1 lint=fail")
		assert.ok(correction.reason.includes("Pass 2/3 done:"))
		assert.ok(run.stop("Pass 2/3 done: lint=fail").reason.includes("Pass 3/3"))
		assert.equal(run.stop("Pass 3/3 blocked: access=blocked"), undefined)
		assert.equal(
			run.reports.at(-1),
			"Pass 3/3 blocked: access=blocked; p1 lint=fail; p2 lint=fail",
		)
	})
	it("includes prior failures on early success without leaking them into the next run", async () => {
		const run = session()
		await run.start("until green max 4 fix")
		run.stop("Pass 1/4 unmet: lint=fail; tests=fail")
		assert.equal(run.stop("Pass 2/4 met: suite=pass"), undefined)
		assert.equal(
			run.reports.at(-1),
			"Pass 2/4 met: suite=pass; p1 lint=fail; p1 tests=fail",
		)
		await run.start("1 inspect")
		run.stop("Pass 1/1 done: review=pass")
		assert.equal(run.reports.at(-1), "Pass 1/1 done: review=pass")
	})
})

describe("/repeat prechecks", () => {
	it("corrects an invalid precheck without starting work or losing the zero-pass option", async () => {
		const run = session()
		await run.start("until tests pass max 2 fix failures")
		const correction = run.stop("Pass 0/2 met: evidence")
		assert.ok(correction.reason.includes("Pass 0/2 met:"))
		assert.equal(run.stop("Pass 0/2 met: tests=pass"), undefined)
	})
	it("refuses a second precheck after the first actual pass", async () => {
		const run = session()
		await run.start("until clean max 2 review")
		run.stop("Pass 1/2 unmet: review=fail")
		assert.ok(
			run.stop("Pass 0/2 met: review=pass").reason.includes("Pass 2/2 met:"),
		)
		assert.equal(run.stop("Pass 2/2 met: review=pass"), undefined)
	})
})

describe("/repeat boundaries", () => {
	for (const bad of [
		"Done",
		"Pass 1/2 done: ",
		"Pass 2/2 done: review=pass",
		"Pass 1/2 met: review=pass",
		"Pass 1/2 done: evidence",
		"Pass 1/2 done: review=not run",
		"Pass 1/2 done: p1 lint=fail; review=not run",
		"Pass 1/2 done: review=not run; p1 lint=pass",
		"Pass 1/2 done:\nreview=pass",
		"Pass 1/2 done: review=pass;\ntests=fail",
		"Pass 1/2 done: review=pass; tests=unknown",
		"Pass 1/2 done: review=pass; tests=blocked",
		"Pass 1/2 blocked: review=blocked\nPass 1/2 done: review=pass",
	]) {
		it(`requests one correction without advancing on '${bad}'`, async () => {
			const run = session()
			await run.start("2 review")
			assert.ok(run.stop(bad).reason.includes("Pass 1/2"))
			assert.ok(
				run.stop("Pass 1/2 done: review=pass").reason.includes("Pass 2/2"),
			)
			assert.ok(
				run.stop("Pass 1/2 done: review=pass").reason.includes("Pass 2/2"),
			)
			assert.equal(run.stop("still no evidence"), undefined)
			assert.ok(run.notices.at(-1).includes("1/2"))
		})
	}
	for (const reason of ["aborted", "error", "length"]) {
		it(`does not continue on ${reason}`, async () => {
			const run = session()
			await run.start("3 inspect code")
			assert.equal(run.stop("Pass 1/3 done: review=pass", reason), undefined)
		})
	}
	for (const name of [
		"input",
		"session_clear",
		"session_switch",
		"session_branch",
		"session_tree",
	]) {
		it(`disarms the loop on ${name}`, async () => {
			const run = session()
			await run.start("3 inspect code")
			run.emit(name, { text: "stop" })
			assert.equal(run.stop("Pass 1/3 done: review=pass"), undefined)
		})
	}
	for (const args of invalid) {
		it(`rejects '${args}' before starting work`, async () => {
			const run = session()
			await run.start(args)
			assert.deepEqual(run.prompts, [])
			assert.equal(run.notices.length, 1)
		})
	}
})
