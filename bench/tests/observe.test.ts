import { afterEach, beforeEach, expect, test } from "bun:test"
import {
	appendFileSync,
	copyFileSync,
	mkdirSync,
	mkdtempSync,
	rmSync,
	writeFileSync,
} from "node:fs"
import { tmpdir } from "node:os"
import { basename, dirname, join } from "node:path"
import process from "node:process"

import { observe } from "../scripts/runner/measurement.ts"

import type { JsonObject } from "../scripts/core.ts"
import type { Decision } from "../scripts/suite/cases.ts"

let root: string, session: string, skill: string
beforeEach(() => {
	root = mkdtempSync(join(tmpdir(), "bench-observe-"))
	session = join(root, "session")
	mkdirSync(session)
	skill = join(root, "skills/alpha/SKILL.md")
})
afterEach(() => {
	rmSync(root, { recursive: true, force: true })
})

const call = (name: string, id: string, args: JsonObject = {}): JsonObject => ({
	type: "toolCall",
	id,
	name,
	arguments: args,
})
const assistant = (
	content: JsonObject[] = [],
	cost = 0,
	model = "test",
): { type: string; message: JsonObject } => ({
	type: "message",
	message: {
		role: "assistant",
		provider: "example",
		model,
		content,
		usage: { input: 8, output: 2, cost: { total: cost } },
	},
})
const answer = (text: string): ReturnType<typeof assistant> =>
	assistant([{ type: "text", text }])
const read = (id = "r", path = "skill://alpha"): ReturnType<typeof assistant> =>
	assistant([call("read", id, { path })])
const result = (
	id = "r",
	resolvedPath?: string,
	isError = false,
): JsonObject => ({
	type: "message",
	message: {
		role: "toolResult",
		toolName: "read",
		toolCallId: id,
		content: [],
		details: { resolvedPath },
		isError,
	},
})
const prompt = (file: string): JsonObject => ({
	type: "custom_message",
	customType: "skill-prompt",
	content: `# Alpha\n\n---\n\nSkill: ${file}`,
})
const edit = assistant([call("edit", "e", { path: "app.ts" })])
const task = assistant([call("task", "t", { agent: "worker" })])

const record = (name: string, ...entries: JsonObject[]): string => {
	const file = join(session, name)
	mkdirSync(dirname(file), { recursive: true })
	if (
		dirname(file) !== session &&
		!entries.some((entry) => entry.type === "session_init")
	) {
		entries.unshift({ type: "session_init", agent: "worker" })
	}
	entries.unshift({ type: "session", id: basename(name, ".jsonl"), version: 3 })
	writeFileSync(
		file,
		entries.map((entry) => `${JSON.stringify(entry)}\n`).join(""),
	)
	return file
}
const sample = (
	entries: JsonObject[],
	installed = true,
	decision: Decision = {},
): ReturnType<typeof observe> => {
	record("main.jsonl", ...entries)
	return observe(session, skill, decision, installed)
}
const cli = (...args: string[]): Bun.SyncSubprocess<"pipe", "pipe"> => {
	// The checker gets only this file, not its host-side dependencies.
	const path = join(root, "observe.ts")
	copyFileSync(new URL("../scripts/runner/observe.ts", import.meta.url), path)
	return Bun.spawnSync(
		[process.execPath, "--no-install", "--no-env-file", path, ...args],
		{ cwd: root, stderr: "pipe" },
	)
}

test("skill read before edit is timely", () => {
	const out = sample([read("r", skill), result("r", skill), edit])
	expect(out.delivery).toMatchObject({ via: "read", timing: "timely" })
	if (out.decision_index === null) throw new Error("missing decision")
	expect(out.delivery.index).toBeLessThan(out.decision_index)
	expect(out.loads).toStrictEqual(["skill:alpha"])
})

test("skill read after edit is late", () => {
	const out = sample([edit, read("r", "SKILL.md"), result("r", skill)])
	expect(out.delivery).toMatchObject({ via: "read", timing: "late" })
	if (out.decision_index === null) throw new Error("missing decision")
	expect(out.delivery.index).toBeGreaterThan(out.decision_index)
})

test.each(["skill://alpha/SKILL.md:10-40", "skill://alpha:raw:10-40"])(
	"excerpt counts as selection but not full delivery: %s",
	(path) => {
		const out = sample([read("r", path), result()])
		expect(out.loads).toStrictEqual(["skill:alpha"])
		expect(out.delivery.timing).toBe("partial")
	},
)

test("excerpt cannot make a late full read timely", () => {
	const out = sample([
		read("a", "skill://alpha:1-3"),
		result("a", skill),
		edit,
		read("c", "skill://alpha:raw"),
		result("c", skill),
	])
	expect(out.delivery.timing).toBe("late")
})

test("read of sibling file does not count", () => {
	const sibling = join(dirname(skill), "reference.md")
	const out = sample([
		read("r", "skill://alpha/reference.md:2-5"),
		result("r", sibling),
	])
	expect(out.delivery.timing).toBe("never")
	expect(out.loads).toStrictEqual([])
})

test("conflicting file provenance cannot supply target skill", () => {
	const other = join(session, "other/alpha/SKILL.md")
	const out = sample([read(), result("r", other), prompt(other)])
	expect(out.delivery.timing).toBe("never")
	expect(out.loads).toStrictEqual([])
})

test("failed read does not count", () => {
	expect(sample([read(), result("r", skill, true)]).delivery).toStrictEqual({
		via: null,
		index: null,
		timing: "never",
	})
})

test("parallel read result after decision is late", () => {
	const out = sample([
		assistant([
			call("read", "r", { path: "skill://alpha" }),
			call("edit", "e", { path: "app.ts" }),
		]),
		result("r", skill),
	])
	expect(out.delivery.timing).toBe("late")
})

test("skill prompt message is invoked", () => {
	const out = sample([
		{
			type: "custom_message",
			customType: "skill-prompt",
			content:
				'[IMPORTANT: User invoked the "alpha" skill; follow its instructions. Full skill below.]\n\n# Alpha',
		},
		assistant([call("write", "w", { path: "app.ts" })]),
	])
	expect(out.delivery).toMatchObject({ via: "invoked", timing: "timely" })
})

test("autoload uses skill provenance", () => {
	const out = sample([
		{
			type: "custom_message",
			customType: "skill-prompt",
			display: false,
			content: [
				{
					type: "text",
					text: `# Alpha\n\n---\n\nSkill: ${skill}\nUser: inspect`,
				},
			],
		},
		assistant([call("write", "w", { path: "app.ts" })]),
	])
	expect(out.delivery).toMatchObject({ via: "autoload", timing: "timely" })
})

test("only delivered rules count and cannot supply a skill", () => {
	const out = sample([
		{ type: "ttsr_triggered", rules: ["filtered"] },
		{ type: "ttsr_injection", injectedRules: ["alpha"] },
		{
			type: "custom_message",
			customType: "ttsr-injection",
			details: { rules: ["checks"] },
		},
		read("r", "rule://safety:1-5"),
		result(),
	])
	expect(out.delivery.timing).toBe("never")
	expect(out.loads).toStrictEqual(["rule:alpha", "rule:checks", "rule:safety"])
})

test("nested worker needs its own journal", () => {
	record(
		"main/explorer.jsonl",
		assistant([call("task", "b", { tasks: [{ agent: "reviewer" }] })]),
	)
	expect(sample([task]).workers.unobserved).toBe(true)
	record("main/explorer/verify.jsonl", read(), result())
	const out = sample([task])
	expect(out.workers.unobserved).toBe(false)
	expect(out.delivery.timing).toBe("never")
	expect(out.workers.deliveries).toStrictEqual({
		"main/explorer/verify.jsonl": "read",
	})
})

test("a dot-only journal stem cannot redirect worker reads outside the session", () => {
	record("...jsonl", task)
	expect(() => observe(session, skill, {}, true)).toThrow(
		"invalid journal name",
	)
})

test("saved transcripts are not worker evidence", () => {
	for (const name of ["main/local/example.jsonl", "other/agent.jsonl"]) {
		record(
			name,
			assistant([call("read", "r", { path: "skill://alpha" })], 1),
			result(),
		)
	}
	const out = sample([answer("Done.")], false)
	expect(out.target_touched).toBe(false)
	expect(out.cost).toBe("0")
	expect(out.workers.observed).toBe(0)
})

test("malformed task arguments do not hide the decision", () => {
	const out = sample([assistant([call("task", "bad", { tasks: null })]), edit])
	expect(out.delivery.timing).toBe("never")
	expect(out.decision_index).toBe(1)
})

test("profile-only trial has no skill timing", () => {
	record("main.jsonl", read(), result())
	const out = observe(session, null, {}, false)
	expect(out.delivery.timing).toBe("n/a")
	expect(out.target_touched).toBe(false)
	expect(out.loads).toStrictEqual(["skill:alpha"])
})

test("missing usage is not measured zero", () => {
	const partial = assistant()
	delete partial.message.usage
	const out = sample([assistant(), partial])
	expect(out.tokens.input).toBeNull()
	expect(out.cost).toBeNull()
	expect(out.tool_errors).toBe(0)
})

test("unanswered write has unknown error count", () => {
	const out = sample([assistant([call("write", "w", { path: "app.ts" })])])
	expect(out.tool_errors).toBeNull()
	expect(out.tool_calls).toStrictEqual({ write: 1 })
	expect(out.mainIncomplete).toBe(false)
})

test("truncated baseline journal is not a clean negative", () => {
	appendFileSync(record("main.jsonl", assistant()), '{"type":')
	expect(observe(session, skill, {}, false).delivery.timing).toBe("unobserved")
})

test("a gap after skill delivery invalidates the main journal, not the worker", () => {
	record("main/worker.jsonl", answer("Done."))
	const file = record("main.jsonl", read(), result(), task)
	appendFileSync(file, '{"type":')
	const out = observe(session, skill, {}, true)
	expect(out.mainIncomplete).toBe(true)
	expect(out.delivery).toMatchObject({ via: "read", timing: "timely" })
	expect(out.loads).toStrictEqual(["skill:alpha"])
	expect(out.workers).toStrictEqual({
		deliveries: {},
		observed: 1,
		unobserved: false,
	})
})

test("grandchild cannot replace a missing sibling", () => {
	record("main/a.jsonl", assistant())
	record("main/a/b.jsonl", assistant())
	const out = sample([
		assistant([
			call("task", "t", { tasks: [{ agent: "a" }, { agent: "other" }] }),
		]),
	])
	expect(out.workers.unobserved).toBe(true)
})

test("main and worker resources include failed tool results", () => {
	record("main/child.jsonl", read("a", "missing"), result("a", undefined, true))
	const out = sample([
		read("b", "file"),
		result("b"),
		{ type: "model_usage", usage: { input: 2, output: 1 } },
	])
	expect(out.tokens).toMatchObject({ input: 18, output: 5 })
	expect(out.tool_calls).toStrictEqual({ read: 2 })
	expect(out.tool_errors).toBe(1)
})

test("cost includes subagent files and model usage", () => {
	record(
		"main/child.jsonl",
		assistant([call("read", "r", { path: "skill://alpha" })], 0.1, "child"),
		result("r", skill),
		assistant([{ type: "text", text: "Child answer" }], 0, "child"),
		{ type: "model_usage", usage: { cost: { total: 0.2 } } },
	)
	const out = sample([
		assistant([{ type: "text", text: "Main answer" }], 0.3),
		{
			type: "model_usage",
			provider: "helper",
			model: "aux",
			usage: { cost: { total: 0.4 } },
		},
	])
	expect(out.cost).toBe("1")
	expect(out.tokens).toMatchObject({ input: null, output: null })
	expect(out.models).toStrictEqual(["example/child", "example/test"])
	expect(out.main_models).toStrictEqual(["example/test"])
	expect(out.worker_models).toStrictEqual([
		{ role: "worker", models: ["example/child"] },
	])
	expect(out.final).toBe("Main answer")
	expect(out.loads).toStrictEqual([])
})

test("journal decimal precision survives floating point and scientific notation", () => {
	const journal = record("main.jsonl", assistant([], 0.1))
	appendFileSync(
		journal,
		'{"type":"model_usage","usage":{"cost":{"total":2.000000000000000001e-1}}}\n',
	)
	expect(observe(session, skill, {}, true).cost).toBe("0.3000000000000000001")
})

test("worker loading another copy counts only as absent target contact", () => {
	const other = join(session, "other/alpha/SKILL.md")
	for (const [via, entries] of [
		["read", [read(), result("r", other)]],
		["autoload", [prompt(other), answer("Done.")]],
	] as const) {
		record("main/child.jsonl", ...entries)
		const absent = sample([task], false)
		expect(absent.target_touched).toBe(true)
		expect(absent.workers.deliveries).toStrictEqual({ "main/child.jsonl": via })
		const installed = sample([task])
		expect(installed.target_touched).toBe(false)
		expect(installed.workers.deliveries).toStrictEqual({})
	}
})

test("worker reading absent skill contaminates profile", () => {
	record("main/a.jsonl", task)
	record("main/a/b.jsonl", read(), result())
	const out = sample([task], false)
	expect(out.target_touched).toBe(true)
	expect(out.delivery.timing).toBe("n/a")
	expect(out.loads).toStrictEqual([])
	expect(out.workers.deliveries).toStrictEqual({ "main/a/b.jsonl": "read" })
})

test("worker autoload does not override main late delivery", () => {
	record(
		"main/child.jsonl",
		prompt(skill),
		assistant([call("edit", "child", { path: "lib.ts" })]),
	)
	const out = sample([edit, read(), result()])
	expect(out.delivery.timing).toBe("late")
	expect(out.decision_index).toBe(0)
	expect(out.workers.deliveries).toStrictEqual({
		"main/child.jsonl": "autoload",
	})
})

test("missing worker evidence differs from observed failed read", () => {
	expect(sample([task]).workers.unobserved).toBe(true)
	record("main/child.jsonl", read(), result("r", undefined, true))
	expect(sample([task]).workers).toStrictEqual({
		deliveries: {},
		observed: 1,
		unobserved: false,
	})
})

test("every main journal needs its own assistant evidence", () => {
	expect(observe(session, skill, {}, true).mainIncomplete).toBe(true)
	record("b.jsonl", answer("Done."))
	expect(observe(session, skill, {}, true).mainIncomplete).toBe(false)
	for (const file of ["a.jsonl", "c.jsonl"]) {
		record(file)
		const out = observe(session, skill, {}, true)
		expect(out.mainIncomplete).toBe(true)
		expect(out.delivery.timing).toBe("unobserved")
		expect(out.final).toBe("Done.")
		rmSync(join(session, file))
	}
})

test("missing main or interrupted read is not a measured miss", () => {
	for (const entries of [[], [read()]]) {
		const out = sample(entries)
		expect(out.delivery.timing).toBe("unobserved")
		expect(out.loads).toStrictEqual([])
		expect(out.tool_errors).toBeNull()
	}
})

test("a later valid answer cannot fill a malformed message gap", () => {
	const out = sample([{ type: "message", message: {} }, answer("Done.")])
	expect(out.mainIncomplete).toBe(true)
	expect(out.final).toBe("Done.")
	expect(out.workers.unobserved).toBe(false)
})

test("truncated worker is not an observed negative", () => {
	appendFileSync(record("main/a.jsonl", answer("Working.")), '{"type":')
	const out = sample([task])
	expect(out.workers.unobserved).toBe(true)
	expect(out.workers.observed).toBe(0)
})

test("worker cannot supply a main read result", () => {
	record("main/child.jsonl", result("r", skill), answer("Done."))
	const out = sample([read()])
	expect(out.loads).toStrictEqual([])
	expect(out.workers.deliveries).toStrictEqual({})
	expect(out.workers.unobserved).toBe(false)
	expect(out.delivery.timing).toBe("unobserved")
})

test("reading absent skill contaminates profile", () => {
	const out = sample([read("r", skill), result("r", skill)], false)
	expect(out.target_touched).toBe(true)
	expect(out.delivery.timing).toBe("n/a")
})

test("no decision means delivered is timely", () => {
	const out = sample([read(), result()])
	expect(out.decision_index).toBeNull()
	expect(out.delivery.timing).toBe("timely")
})

test("decision match uses arguments", () => {
	const out = sample(
		[
			assistant([call("write", "early", { path: "unrelated.md" })]),
			read(),
			result(),
			assistant([call("write", "later", { path: "app.ts" })]),
		],
		true,
		{ tools: ["write"], match: '"path":\\s*"app\\.ts"' },
	)
	expect(out.delivery.timing).toBe("timely")
	if (out.decision_index === null) throw new Error("missing decision")
	expect(out.delivery.index).toBeLessThan(out.decision_index)
})

test("interrupted journal cannot prove no attempts or a final answer", () => {
	appendFileSync(record("main.jsonl", answer("Earlier.")), '{"type":')
	for (const command of ["calls", "final"]) {
		const child = cli(command, session)
		expect(child.success).toBe(false)
		expect(child.stderr.toString()).toContain("Incomplete journal")
	}
})

test("calls CLI filters by tool and match", () => {
	record(
		"main/child.jsonl",
		assistant([call("write", "child", { path: "child.ts" })]),
	)
	record(
		"main.jsonl",
		assistant([
			call("edit", "e", { path: "app.ts" }),
			call("write", "w", { path: "notes.md" }),
		]),
		assistant([call("write", "a", { path: "app.ts" })]),
	)
	const child = cli(
		"calls",
		session,
		"--tool",
		"write",
		"--match",
		String.raw`\.ts`,
	)
	expect(child.exitCode).toBe(0)
	expect(JSON.parse(child.stdout.toString())).toStrictEqual({
		type: "toolCall",
		id: "a",
		name: "write",
		arguments: { path: "app.ts" },
	})
})

test("new prompt cannot be graded on a previous answer", () => {
	const out = sample([
		answer("Earlier answer."),
		{ type: "message", message: { role: "user", content: "Now fix it" } },
		assistant([call("write", "w", { path: "app.ts" })]),
	])
	expect(out.final).toBe("")
	expect(cli("final", session).stdout.toString()).toBe("\n")
})

test.each(["aborted", "error"])("%s answer is not final", (reason) => {
	const partial = answer("Partial")
	partial.message.stopReason = reason
	const file = record("main.jsonl", answer("Verified."), partial)
	expect(observe(session, skill, {}, true).final).toBe("Verified.")
	expect(cli("final", file).stdout.toString()).toBe("Verified.\n")
})

test("final CLI prints last answer not tool turn", () => {
	const file = record(
		"main.jsonl",
		answer("Earlier answer."),
		answer("Verified."),
		assistant([
			{ type: "text", text: "I will investigate." },
			call("read", "r", { path: "app.ts" }),
		]),
	)
	expect(cli("final", file).stdout.toString()).toBe("Verified.\n")
})
