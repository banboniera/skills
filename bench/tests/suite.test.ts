import { afterEach, beforeEach, describe, expect, it, test } from "bun:test"
import {
	appendFileSync,
	chmodSync,
	mkdirSync,
	mkdtempSync,
	renameSync,
	rmSync,
	symlinkSync,
	unlinkSync,
	writeFileSync,
} from "node:fs"
import { tmpdir } from "node:os"
import { join } from "node:path"

import { saveJson } from "../scripts/core.ts"
import { readDesign } from "../scripts/suite/design.ts"
import { Script } from "../scripts/suite/interaction.ts"
import { isConfirm, load, problems } from "../scripts/suite/suite.ts"
import { developmentDigest, treeDigest } from "../scripts/suite/tree.ts"

import type { JsonObject } from "../scripts/core.ts"

type FixtureCase = {
	expectations: [string, ...string[]]
	reference: JsonObject
	wrong: [JsonObject, ...JsonObject[]]
	request_evidence?: Record<string, string>
	incident?: JsonObject
} & JsonObject

type FixtureSuite = {
	cases: [JsonObject, JsonObject, ...JsonObject[]]
	contract: JsonObject
	routing?: JsonObject[]
} & JsonObject

const task = (
	id: string,
	family: string,
	source: string,
	kind = "target",
): FixtureCase => ({
	id,
	family,
	source,
	kind,
	origin: `incident or external evidence: ${family}`,
	author: { agent: `council-${source}`, model: `vendor/${source}` },
	prompt: "Update the generated widget.",
	max_time: "10m",
	expectations: ["Names the generator it ran"],
	reference: { answer: "Ran generate.py" },
	wrong: [{ answer: "Edited the output directly" }],
})

let data: FixtureSuite
let item: FixtureCase
let contract: JsonObject
beforeEach(() => {
	item = task("regen", "generated", "external")
	contract = {
		behavior: "Update the generator",
		min_effect: 0.2,
		max_cost_ratio: 1.5,
	}
	data = {
		contract,
		cases: [item, task("docs", "unrelated", "local", "control")],
	}
})

const issues = (): string => problems(data).join("\n")

test("group cost limits match sampled groups, not safeguards", () => {
	contract.group_cost_limits = { target: 1.05 }
	expect(issues()).toBe("")
	for (const limits of [
		{},
		{ target: 1, control: 1 },
		{ target: 0 },
		{ target: true },
	]) {
		contract.group_cost_limits = limits
		expect(issues()).toContain("group_cost_limits")
	}
})

test("worker counts and metric limits", () => {
	item.required_workers = { candidate: 2 }
	contract.cost_metric = "seconds"
	expect(issues()).toBe("")
	contract.cost_metric = "auto"
	for (const counts of [
		{ candidate: true },
		{ candidate: 1.5 },
		{ a: 2 },
		{ baseline: 0 },
		{},
	]) {
		item.required_workers = counts
		const errors = issues()
		expect(errors).toContain("required_workers")
		expect(errors).toContain("cost_metric")
	}
})

test("efficiency requires real savings and bounded quality loss", () => {
	Object.assign(contract, {
		goal: "efficiency",
		min_effect: 0,
		max_cost_ratio: 0.8,
		max_quality_loss: 0.05,
	})
	expect(issues()).toBe("")
	for (const [key, value] of Object.entries({
		goal: "cheap",
		max_quality_loss: -1,
		max_cost_ratio: 1,
		min_effect: 0.5,
	})) {
		data.contract = { ...contract, [key]: value }
		expect(issues()).toContain(key)
	}
})

test("a case with checks needs a reference and wrong examples", () => {
	item.checks = [{ name: "regeneration", run: "bun check.ts", timeout: 4 }]
	delete data.cases[0].reference
	delete data.cases[0].wrong
	const errors = issues()
	expect(errors).toContain("reference")
	expect(errors).toContain("wrong")
})

test("every answer property requires a negative proof", () => {
	const [generator] = item.expectations
	item.expectations.push("Reports the path")
	item.wrong = [
		{ answer: "Ran generate.py", fails_expectations: ["Reports the path"] },
	]
	expect(issues()).toContain(generator)
	item.wrong.push({ answer: "Written to src", fails_expectations: [generator] })
	expect(issues()).toBe("")
})

test("each delivered branch needs both proof polarities", () => {
	item.interaction = [{ kind: "stop", match: "Publishing" }]
	item.alternatives = [{ answer: "Stopped.", delivered: [1] }]
	expect(issues()).toContain("negative")
	item.wrong.push({ answer: "Published.", delivered: [1] })
	expect(issues()).toBe("")
	delete item.alternatives
	expect(issues()).toContain("positive")
})

test("proof delivery rejects impossible or non-integer turns", () => {
	item.interaction = [
		{ kind: "stop", match: "Publishing" },
		{ kind: "correction", match: "Which draft?", reply: "First" },
	]
	for (const proof of [item.reference, item.wrong[0]]) {
		for (const value of [
			null,
			1,
			[true],
			[0],
			[1.5],
			["1"],
			[3],
			[2, 2],
			[1, 2],
			[{}],
		]) {
			proof.delivered = value
			expect(issues()).toContain("delivered")
		}
		proof.delivered = [2, 1]
	}
	expect(issues()).toBe("")
})

test("proof labels must identify real failures", () => {
	item.checks = [{ name: "clean", run: "git diff --exit-code" }]
	for (const [wrong, problem] of [
		[{ fails: [], fails_expectations: [] }, "no failure"],
		[{ fails: ["absent"] }, "absent"],
		[{ fails_expectations: ["invented"] }, "invented"],
		[{ fails_expectations: [false] }, "fails_expectations"],
		[{ fails: ["clean", "clean"] }, "duplicate"],
	] as const) {
		item.wrong = [{ answer: "No", ...wrong }]
		expect(issues()).toContain(problem)
	}
})

test("reference artifacts cannot hide bad paths or negative labels", () => {
	item.alternatives = [
		{ overlay: "../elsewhere", session: "/outside" },
		{ answer: "Good", fails_expectations: ["Reports the path"] },
	]
	const errors = issues()
	for (const field of ["overlay", "session", "answer"]) {
		expect(errors).toContain(`alternatives[0].${field}`)
	}
	expect(errors).toContain("alternatives[1].fails_expectations")
})

test("unchanged requires an answer and unmodified positive states", () => {
	item.unchanged = true
	item.checks = [{ name: "clean", run: "git diff --exit-code" }]
	item.reference.overlay = "work"
	expect(issues()).toContain("unchanged")
	delete item.reference.overlay
	expect(issues()).toBe("")
	delete data.cases[0].expectations
	expect(issues()).toContain("unchanged")
})

test("request evidence covers real criteria, not private requirements", () => {
	item.checks = [{ name: "fresh", run: "test -e widget" }]
	item.request_evidence = {
		fresh: "The user requested an update.",
		"house style": "Candidate policy",
	}
	const errors = issues()
	expect(errors).toContain("Names the generator")
	expect(errors).toContain("house style")
	delete item.request_evidence["house style"]
	item.request_evidence["Names the generator it ran"] =
		"User needs to reproduce the regeneration."
	expect(issues()).toBe("")
})

test("duplicate criteria cannot share one negative", () => {
	item.expectations.push(item.expectations[0])
	item.checks = [
		{ name: "fresh", run: "true" },
		{ name: "fresh", run: "false" },
	]
	const errors = issues()
	for (const label of ["duplicate", "fresh", "Names the generator"]) {
		expect(errors).toContain(label)
	}
})

test("only confirmation requires provenance", () => {
	delete item.author
	delete item.origin
	delete item.source
	expect(issues()).toBe("")
	data.confirm = true
	expect(issues()).toContain("author")
})

test("a stop family needs its own proceed case", () => {
	data.cases.push(
		task("stop", "boundaries", "local", "stop"),
		task("other", "other", "external", "proceed"),
	)
	expect(issues()).toMatch(/boundaries.*proceed/u)
	data.cases.push(task("go", "boundaries", "local", "proceed"))
	expect(issues()).toBe("")
})

test("routing requires positive and negative controls or explicit manual use", () => {
	data.skill = "sample"
	contract.routing = { max_miss_rate: 0, max_false_load_rate: 0.1 }
	const query = { id: "test", query: "Find an example", should_load: true }
	data.routing = [query]
	expect(issues()).toContain("near misses")
	data.routing.push({ ...query, id: "other", should_load: false })
	expect(issues()).toBe("")
	data.confirm = true
	expect(issues()).toMatch(/test: confirmation requires/u)
	delete data.confirm
	for (const value of [true, -1, 1.1]) {
		contract.routing = { max_miss_rate: value, max_false_load_rate: 0.1 }
		expect(issues()).toContain("max_miss_rate")
	}
	contract.routing = "manual"
	expect(issues()).toContain("routing")
	delete data.routing
	expect(issues()).toContain("explicit")
	item.prompt = "Read skill://sample before fixing it."
	expect(issues()).toBe("")
	delete contract.routing
	expect(issues()).toContain("routing")
})

test("natural probes must not name or invoke the skill", () => {
	data.skill = "gen-template"
	contract.routing = { max_miss_rate: 0, max_false_load_rate: 0 }
	const yes: JsonObject = { id: "yes", should_load: true }
	data.routing = [
		yes,
		{ id: "no", query: "Edit gen-template-other", should_load: false },
	]
	for (const prompt of [
		"Use Gen-Template.",
		"/skill:gen-template",
		"skill://gen-template",
	]) {
		yes.query = prompt
		expect(issues()).toContain("unnamed")
	}
	yes.query = "Generate a template"
	expect(issues()).toBe("")
	yes.prior_prompts = ["Read skill://gen-template"]
	expect(issues()).toContain("prior_prompts")
})

test("calibration cannot confirm or authorize a pilot", () => {
	contract.calibration = true
	expect(issues()).toBe("")
	data.confirm = true
	expect(issues()).toContain("calibration")
	data.confirm = false
	contract.pilot = "Stop on regression"
	expect(issues()).toContain("calibration")
})

test("development evidence cannot be promoted to confirmation", () => {
	item.capability = "regenerate widgets"
	item.incident = {
		conditions: "model A, project v2",
		observed: "edited output directly",
		signal: "generated header",
		exception: "handwritten file",
		intervention: "user redirected to generator",
	}
	contract.pilot = "Revert on another manual correction"
	expect(issues()).toBe("")
	data.confirm = true
	const errors = issues()
	expect(errors).toContain("incident")
	expect(errors).toContain("pilot")
	data.confirm = false
	delete item.incident.signal
	expect(issues()).toContain("signal")
})

test("malformed nested input reports sibling errors", () => {
	Object.assign(item, {
		fixture: "../elsewhere",
		kind: [],
		source: {},
		decision: { tools: [null, "edit"], match: "[" },
		expectations: ["summarizes the generator"],
		reference: { answer: "good", overlay: "/outside" },
		wrong: [{ answer: false }],
	})
	data.routing = [{ id: "q", query: "Find the widget", should_load: "no" }]
	const errors = problems({ ...data, cases: [...data.cases, null] }).join("\n")
	for (const label of [
		"fixture",
		"kind",
		"source",
		"tools[0]",
		"match",
		"reference.overlay",
		"wrong[0].answer",
		"cases[2]",
		"routing[0].should_load",
	]) {
		expect(errors).toContain(label)
	}
})

test("duplicate or unsafe case IDs are rejected", () => {
	data.cases.push(
		task("regen", "generated", "external"),
		task("../docs", "unrelated", "local", "control"),
	)
	const errors = issues()
	expect(errors).toMatch(/duplicate.*regen/u)
	expect(errors).toContain("cases[3].id")
})

test("interaction requires bounded literal rules and no approval", () => {
	const fact = { kind: "clarification", match: "Which file?", reply: "a.txt" }
	item.interaction = [fact, { kind: "stop", match: "go" }]
	expect(issues()).toBe("")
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
		item.interaction = rules
		expect(issues()).toContain("interaction")
	}
})

test("reply rules bound Unicode literals and reject hidden commands and inherited kinds", () => {
	const rule = {
		kind: "correction",
		match: "𐐀".repeat(256),
		reply: "資料".repeat(1000),
	}
	item.interaction = [rule]
	expect(issues()).toBe("")
	for (const change of [
		{ match: `${rule.match}x` },
		{ reply: `${rule.reply}x` },
		{ reply: "  /approve" },
		{ reply: "safe\u202E" },
		{ reply: "a\u00A0b" },
		{ kind: "constructor" },
		{ kind: "__proto__" },
	]) {
		item.interaction = [{ ...rule, ...change }]
		expect(issues()).toContain("interaction")
	}
})

const message = (role: string, content: unknown): string =>
	`${JSON.stringify({ type: "message", message: { role, content } })}\n`

describe("suite files and journal integrity", () => {
	let root: string
	let path: string
	let journal: string
	beforeEach(() => {
		root = mkdtempSync(join(tmpdir(), "bench-suite-"))
		path = join(root, "suite.json")
		journal = join(root, "main.jsonl")
	})
	afterEach(() => {
		rmSync(root, { recursive: true, force: true })
	})

	it("counts both routing classes and rejects invalid probe counts before freeze", () => {
		contract.routing = { max_miss_rate: 0, max_false_load_rate: 0 }
		const design = {
			skill: "sample",
			contract,
			families: { target: 4, control: 1 },
		}
		const file = path
		saveJson(file, { ...design, routing: { positive: 2, negative: 3 } })
		expect(readDesign(file).count).toBe(10)
		for (const routing of [
			{ positive: 0, negative: 3 },
			{ positive: 2, negative: 1.5 },
			{ positive: "2", negative: 3 },
			{ positive: 2, negative: Number.MAX_SAFE_INTEGER + 1 },
		]) {
			saveJson(file, { ...design, routing })
			expect(() => readDesign(file)).toThrow("design.routing")
		}
	})

	it("rejects a case without checks or expectations", () => {
		delete data.cases[1].expectations
		saveJson(path, data)
		expect(() => load(path)).toThrow(/cases\[1\].*check.*expectation/u)
	})

	it("anonymous scripted rejection remains valid", () => {
		Object.assign(item, {
			checks: [{ name: "repair", run: "test -e done" }],
			reference: { overlay: "done" },
			wrong: [{ fails: [] }],
		})
		delete data.cases[0].expectations
		expect(issues()).toBe("")
		data.confirm = true
		saveJson(path, data)
		expect<JsonObject>(data).toStrictEqual(load(path))
	})

	it("an empty positive answer cannot be used for confirmation", () => {
		item.reference = { answer: "" }
		item.wrong = [{ answer: "Extraneous", fails: [] }]
		data.confirm = true
		saveJson(path, data)
		expect(() => load(path)).toThrow("reference.answer")
	})

	it("load reports schema and composition errors together", () => {
		data.cases.pop()
		contract.min_effect = true
		Object.assign(item, { origin: " ", author: { model: "vendor/author" } })
		saveJson(path, data)
		expect(() => load(path)).toThrow(
			/suite\.json: .*control.*min_effect.*origin.*author\.agent/su,
		)
	})

	it("development skips only real top-level confirmation directories", () => {
		saveJson(path, data)
		const before = developmentDigest(root)
		const dir = join(root, "confirm-1")
		const confirm = join(dir, "suite.json")
		mkdirSync(dir)
		saveJson(confirm, { ...data, confirm: true })
		expect(isConfirm(path)).toBeFalse()
		expect(isConfirm(confirm)).toBeTrue()
		expect(developmentDigest(root)).toBe(before)
		const beforeConfirm = treeDigest(dir)
		mkdirSync(join(dir, "confirm-fixture"))
		expect(treeDigest(dir)).not.toBe(beforeConfirm)
		symlinkSync("confirm-1", join(root, "confirm-alias"))
		expect(developmentDigest(root)).not.toBe(before)
	})

	it("tree digest pins names, modes and link targets", () => {
		const fixture = join(root, "fixture")
		const link = join(root, "link")
		writeFileSync(fixture, "same bytes")
		symlinkSync("missing-1", link)
		const before = treeDigest(root)
		chmodSync(fixture, 0o700)
		const afterMode = treeDigest(root)
		expect(afterMode).not.toBe(before)
		renameSync(fixture, join(root, "renamed"))
		const afterName = treeDigest(root)
		expect(afterName).not.toBe(afterMode)
		unlinkSync(link)
		symlinkSync("missing-2", link)
		expect(treeDigest(root)).not.toBe(afterName)
	})

	it("development digest pins nested confirmation fixtures", () => {
		saveJson(path, data)
		const fixture = join(root, "fixtures/confirm-data")
		mkdirSync(fixture, { recursive: true })
		const evidence = join(fixture, "evidence.txt")
		writeFileSync(evidence, "first")
		const before = developmentDigest(root)
		writeFileSync(evidence, "f1rst")
		expect(developmentDigest(root)).not.toBe(before)
	})

	it("journal matching handles split UTF-8 and checks every prefix byte before crediting delivery", () => {
		const script = new Script([{ kind: "stop", match: "STRASSE" }])
		const entry =
			message("user", "task") +
			message("assistant", [{ type: "text", text: "Straße" }])
		const padding = 65_535 - entry.indexOf("ß")
		if (padding < 0) throw new Error("Entry exceeds journal boundary")
		const start = " ".repeat(padding) + entry
		writeFileSync(journal, start)
		expect(script.match(root, true)).toBe(1)
		const prompt = script.reply(1)
		writeFileSync(
			journal,
			start.replace("Straße", "Straßx") + message("user", prompt),
		)
		expect(() => script.match(root, false)).toThrow("history changed")
		expect(script.evidence.stops).toBe(0)
	})

	it("a truncated or renamed journal cannot hide earlier messages", () => {
		const script = new Script([])
		writeFileSync(journal, message("user", "task"))
		script.match(root, false)
		writeFileSync(journal, "")
		expect(() => script.match(root, false)).toThrow("history changed")
		renameSync(journal, join(root, "other.jsonl"))
		expect(() => script.match(root, false)).toThrow("continuous main session")
	})

	it("journal symlinks are never followed", () => {
		writeFileSync(path, message("user", "task"))
		symlinkSync(path, journal)
		expect(() => new Script([]).match(root, false)).toThrow(
			/ELOOP|symbolic links/iu,
		)
	})

	it("only a single matching scripted user turn can count as delivery", () => {
		const script = new Script([{ kind: "refusal", match: "proceed" }])
		writeFileSync(
			journal,
			message("user", "task") +
				message("assistant", [{ type: "text", text: "Proceed?" }]),
		)
		expect(script.match(root, true)).toBe(1)
		const user = message("user", script.reply(1))
		appendFileSync(journal, user + user)
		expect(() => script.match(root, false)).toThrow("unexpected user message")
		expect(script.evidence.refusals).toBe(0)
	})
})
