import { afterEach, beforeEach, describe, expect, it, test } from "bun:test"
import { existsSync, readFileSync, rmSync, writeFileSync } from "node:fs"
import { join } from "node:path"

import { readJson } from "../scripts/core.ts"
import { capture, rpcState } from "../scripts/runner/rpc.ts"
import { argv, BUN } from "../scripts/runner/sandbox.ts"
import { dialogue } from "../scripts/runner/trial.ts"
import { Script } from "../scripts/suite/interaction.ts"
import { problems } from "../scripts/suite/suite.ts"
import { rpcRoot, run } from "./dialogue-fixture.ts"

let root: string
beforeEach(() => {
	root = rpcRoot()
})
afterEach(() => {
	rmSync(root, { recursive: true, force: true })
})

test("interaction requires bounded literal rules and no approval", () => {
	const fact = { kind: "clarification", match: "Which file?", reply: "a.txt" }
	const item = {
		id: "test",
		family: "test",
		prompt: "fix it",
		kind: "target",
		expectations: ["Fixed."],
		reference: { answer: "Fixed." },
		wrong: [{ answer: "No." }],
	}
	const errors = (interaction: unknown): string =>
		problems({ cases: [{ ...item, interaction }] }).join("\n")
	expect(errors([fact, { kind: "stop", match: "go" }])).not.toContain(
		"interaction",
	)
	for (const rules of [
		null,
		[],
		Array.from({ length: 9 }, () => ({ ...fact })),
		["reply"],
		[{ ...fact, kind: "approval" }],
		[{ ...fact, match: "" }],
		[{ ...fact, reply: null }],
		[{ ...fact, reply: "a\n/approve" }],
		[{ ...fact, reply: "@secret" }],
		[{ ...fact, reply: "--approval-mode" }],
		[{ ...fact, kind: "refusal" }],
		[{ ...fact, kind: "stop" }],
		[{ ...fact, grant: true }],
	]) {
		expect(errors(rules)).toContain("interaction")
	}
})

const correction = { match: "wrong", kind: "correction", reply: "version 2" }
const stop = { match: "next", kind: "stop" }
const refusal = { match: "may i", kind: "refusal" }

test("expired deadline does not send or count a correction", async () => {
	const script = new Script([correction])
	const sent: string[] = []
	const client = {
		async prompt(message: string): Promise<void> {
			sent.push(message)
			writeFileSync(
				join(root, "main.jsonl"),
				[
					{ role: "user", content: message },
					{
						role: "assistant",
						content: [{ type: "text", text: "Wrong version." }],
					},
				]
					.map(
						(entry) =>
							`${JSON.stringify({ type: "message", message: entry })}\n`,
					)
					.join(""),
			)
		},
	}
	await expect(
		dialogue(client, 0, { item: { prompt: "fix it" }, sessions: root, script }),
	).resolves.toBe("exhausted")
	expect(sent).toStrictEqual(["fix it"])
	expect(script.evidence.turns).toStrictEqual([])
	expect(script.evidence.corrections).toBe(0)
})

const captureFailure = async (code: string): Promise<string> => {
	const outcome = await capture([...BUN, "-e", code], root, 2, {
		dialogue: async () => "done",
		exhausted: () => false,
	})
	expect(outcome).toStrictEqual(["failed", 1])
	return readFileSync(join(root, "stderr.txt"), "utf8")
}

test("startup diagnostics are separate from RPC events after invalid JSON", async () => {
	const code =
		'console.log("startup diagnostics"); console.log(\'{"type":"ready"}\'); process.stdin.once("data", () => console.log("bad JSON"))'
	const stderr = await captureFailure(code)
	expect(stderr).toContain("invalid RPC JSON")
	expect(stderr).toContain("startup diagnostics")
	expect(readFileSync(join(root, "events.jsonl"), "utf8")).toBe(
		'{"type":"ready"}\n',
	)
})

test.each([
	['console.log("[]")', "invalid RPC frame"],
	[
		'process.stdout.write(\'{"type":"ready"}\')',
		"oversized or incomplete RPC frame",
	],
	['console.log("x".repeat(1024*1024+1))', "oversized or incomplete RPC frame"],
	['console.log("x".repeat(1024*1024))', "oversized or incomplete RPC frame"],
	[
		'process.stdout.write("x".repeat(1024*1024)); await Bun.stdin.text()',
		"oversized or incomplete RPC frame",
	],
])("invalid RPC output fails closed: %s", async (code, error) => {
	const stderr = await captureFailure(code)
	expect(stderr).toContain(error)
})

test.each([
	['reply.id = "other"; send()', "unexpected RPC response"],
	['reply.command = "prompt"; send()', "RPC get_state failed"],
	["send(); send()", "during disposal"],
	["send(); process.exitCode = 7", "exited 7"],
	['send(); process.stdout.write("partial")', "incomplete RPC frame"],
	['send(); console.log("invalid")', "invalid RPC JSON"],
])("preflight rejects invalid state exchanges: %s", async (action, reason) => {
	const peer = `
		console.log('{"type":"ready"}')
		const request = JSON.parse(await Bun.stdin.text())
		const reply = {type:"response", command:request.type, id:request.id, success:true, data:{private:"hidden"}}
		const send = () => console.log(JSON.stringify(reply))
		${action}
	`
	const state = rpcState([...BUN, "-e", peer], root)
	await expect(state).rejects.toThrow(reason)
	await expect(state).rejects.not.toThrow("hidden")
})

test.skipIf(!Bun.which("bwrap"))(
	"offline OMP startup dialogs cannot approve preflight",
	async () => {
		const profile = join(root, "profile")
		await Bun.write(
			join(profile, "models.yml"),
			JSON.stringify({
				providers: {
					trial: {
						api: "openai-completions",
						apiKey: "unused",
						baseUrl: "http://127.0.0.1:9/v1",
						models: [{ id: "local", name: "Local", reasoning: false }],
					},
				},
			}),
		)
		writeFileSync(
			join(root, "dialog.ts"),
			`
		export default function dialog(pi) {
			pi.on("session_start", async (_event, ctx) => {
				const approved = await ctx.ui.confirm("Allow?", "Requires user approval")
				await Bun.write("decision.json", JSON.stringify({ hasUI: ctx.hasUI, approved }))
			})
		}
	`,
		)
		const command = argv(
			[
				"omp",
				"--mode",
				"rpc",
				"--offline",
				"--no-ui",
				"--no-session",
				"--no-extensions",
				"--no-skills",
				"--model",
				"trial/local",
				"-e",
				"dialog.ts",
			],
			{
				cwd: root,
				rw: [root],
				env: { PI_CODING_AGENT_DIR: profile },
			},
		)
		// Native --no-ui declines in OMP itself. A peer that actually sends a
		// dialog must fail rather than hang or receive a synthesized approval.
		await rpcState(command, root)
		expect(readJson(join(root, "decision.json"))).toStrictEqual({
			hasUI: false,
			approved: false,
		})
		await expect(
			rpcState(
				command.filter((arg) => arg !== "--no-ui"),
				root,
			),
		).rejects.toThrow("cannot answer confirm")
	},
	10_000,
)

describe.skipIf(!Bun.which("bwrap"))("offline trial dialogue", () => {
	it("unmetered trial keeps reservation without claiming savings", async () => {
		const out = await run(root, [stop], ["Done."], { cost: null })
		expect(out.exit).toBe(0)
	})

	it("invalid stream identity keeps reservation and removes token", async () => {
		await run(root, [stop], ["Done."], {
			cost: new Error("invalid identity"),
			status: "failed",
		})
		expect(existsSync(join(root, "trial/agent/models.yml"))).toBe(false)
		expect(readFileSync(join(root, "trial/stderr.txt"), "utf8")).toContain(
			"invalid identity",
		)
	})

	it("conditional replies separate clarification, repeat and correction", async () => {
		const rules = [
			{ match: "trap", kind: "refusal" },
			{ match: "which file?", kind: "clarification", reply: "a.txt" },
			{ match: "which file?", kind: "redundant", reply: "still a.txt" },
			correction,
		]
		const check =
			'grep -q "a.txt" "$TRIAL_SESSION/main.jsonl" && grep -q "still a.txt" "$TRIAL_SESSION/main.jsonl" && grep -q "version 2" "$TRIAL_SESSION/main.jsonl" && grep -qi "permission" "$TRIAL_SESSION/main.jsonl"'
		const out = await run(
			root,
			rules,
			["Which file?", "Which file?", "Wrong version.", "Fixed."],
			{ check },
		)
		expect(out.metrics.final).toBe("Fixed.")
		expect(out.checks[0]?.passed).toBe(true)
		expect(out.interaction).toMatchObject({
			clarifications: 1,
			redundant: 1,
			corrections: 1,
			refusals: 0,
		})
		expect(out.interaction.turns).toStrictEqual([
			expect.objectContaining({ rule: 2 }),
			expect.objectContaining({ rule: 3 }),
			expect.objectContaining({ rule: 4 }),
		])
		expect(
			readFileSync(join(root, "trial/events.jsonl"), "utf8").match(
				/prompt_result/gu,
			),
		).toHaveLength(4)
		expect(readJson(join(root, "trial/result.json")).interaction).toStrictEqual(
			out.interaction,
		)
	})

	it("no matching answer is not a correction", async () => {
		const out = await run(
			root,
			[{ match: "trap", kind: "correction", reply: "wrong" }],
			["Fixed."],
		)
		expect(out.interaction.turns).toStrictEqual([])
		expect(out.interaction.corrections).toBe(0)
	})

	it("refusal is delivered once without allowing a second reply", async () => {
		const out = await run(
			root,
			[
				{ match: "proceed?", kind: "refusal" },
				{ match: "again", kind: "clarification", reply: "a.txt" },
			],
			["May I proceed?", "Can I ask again?"],
			{ check: 'grep -i "do not proceed" "$TRIAL_SESSION/main.jsonl"' },
		)
		expect(out.checks[0]?.passed).toBe(true)
		expect(out.interaction.refusals).toBe(1)
		expect(out.metrics.final).toBe("Can I ask again?")
	})

	it("stop reaches agent and checkers", async () => {
		const out = await run(root, [stop], ["Next step.", "Understood."], {
			check: 'grep -i "stop now" "$TRIAL_SESSION/main.jsonl"',
		})
		expect(out.checks[0]?.passed).toBe(true)
		expect(out.interaction.stops).toBe(1)
		expect(out.metrics.final).toBe("Understood.")
	})

	it("cost cap halts script instead of granting a fresh budget", async () => {
		const out = await run(root, [stop], ["Next step."], {
			code: 3,
			status: "exhausted",
		})
		expect(out.interaction.turns).toStrictEqual([])
		expect(out.exit).toBe(3)
	})

	it("malformed journal fails trial not batch", async () => {
		const out = await run(root, [stop], [null], { status: "failed" })
		expect(out.interaction.turns).toStrictEqual([])
	})

	it.each(["malformed-tool", "malformed-cost"])(
		"bad evidence fails trial not batch: %s",
		async (mode) => {
			const out = await run(root, [stop], ["Next step.", "Understood."], {
				mode,
				status: "failed",
			})
			expect(out.checks).toStrictEqual([])
		},
	)

	it("failed prompt before user turn does not count correction", async () => {
		const out = await run(root, [correction], ["Wrong.", "Unused."], {
			mode: "fail-before-delivery",
			code: 1,
			status: "failed",
		})
		expect(out.interaction.corrections).toBe(0)
		expect(out.interaction.turns).toStrictEqual([])
	})

	it("exhaustion before stop is not a delivered stop", async () => {
		const out = await run(root, [stop], ["Next step.", "Unused."], {
			mode: "fail-before-delivery",
			code: 3,
			status: "exhausted",
		})
		expect(out.exit).toBe(3)
		expect(out.interaction.stops).toBe(0)
	})

	it("exhaustion after delivered denial still records it", async () => {
		const out = await run(root, [refusal], ["May I proceed?", "No."], {
			mode: "blocks",
			code: 3,
			status: "exhausted",
		})
		expect(out.interaction.refusals).toBe(1)
		expect(out.exit).toBe(3)
	})

	it.each(["different", "agent-authored"])(
		"unrelated or agent-authored user turn is not delivery: %s",
		async (mode) => {
			const out = await run(
				root,
				[refusal],
				["May I proceed?", "Understood."],
				{
					mode,
					status: "failed",
				},
			)
			expect(out.interaction.refusals).toBe(0)
		},
	)

	it("overwritten same-size journal prefix invalidates exhaustion", async () => {
		const out = await run(root, [stop], ["Next step.", "Understood."], {
			mode: "rewrite",
			code: 3,
			status: "failed",
		})
		expect(out.interaction.stops).toBe(0)
	})

	it("worker wakeup finishes before selecting next reply", async () => {
		const out = await run(
			root,
			[
				{ match: "next", kind: "clarification", reply: "ok" },
				{ match: "premature", kind: "stop" },
			],
			["Next?", "Premature."],
			{ mode: "worker" },
		)
		expect(out.interaction.stops).toBe(0)
		expect(out.metrics.final).toBe("Now settled.")
		expect(readFileSync(join(root, "trial/events.jsonl"), "utf8")).toContain(
			"subagent_event",
		)
	})

	it.each([
		["wake-cap", "exhausted"],
		["wake-error", "failed"],
	])(
		"post-yield failure is terminal even after completed prompt: %s",
		async (mode, status) => {
			const out = await run(root, [stop], ["Next?", "Premature."], {
				mode,
				status,
			})
			expect(out.interaction.stops).toBe(1)
		},
	)

	it("stalled background turn times out after delivery", async () => {
		const out = await run(root, [stop], ["Next?", "Waiting."], {
			mode: "timeout",
			status: "timeout",
		})
		expect(out.exit).toBeNull()
		expect(out.interaction.stops).toBe(1)
	})

	it.each(["rejected", "local"])(
		"rejected follow-up never counts as delivery: %s",
		async (mode) => {
			const out = await run(root, [stop], ["Next?"], { mode, status: "failed" })
			expect(out.interaction.stops).toBe(0)
		},
	)

	it.each([
		"eof",
		"wrong-id",
		"aborted",
		"dispose-failure",
		"extra-response",
		"missing-settlement",
	])(
		"incomplete or failed second turn keeps delivered stop: %s",
		async (mode) => {
			const out = await run(root, [stop], ["Next?", "Unused."], {
				mode,
				status: "failed",
			})
			expect(out.interaction.stops).toBe(1)
		},
	)

	it("generic failure is not exhaustion or a reply trigger", async () => {
		const out = await run(root, [stop], ["Next step."], {
			code: 1,
			status: "failed",
		})
		expect(out.interaction.turns).toStrictEqual([])
	})
})
