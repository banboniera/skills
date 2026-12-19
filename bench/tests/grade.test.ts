import { afterEach, beforeEach, expect, test } from "bun:test"
import {
	existsSync,
	mkdirSync,
	mkdtempSync,
	readdirSync,
	readFileSync,
	rmSync,
	symlinkSync,
	unlinkSync,
	writeFileSync,
} from "node:fs"
import { tmpdir } from "node:os"
import { join } from "node:path"

import { isRecord } from "@oh-my-pi/pi-utils/type-guards"

import { readJson, saveJson } from "../scripts/core.ts"
import { calibrateDevelopment, grade } from "../scripts/results/grade.ts"
import { VERSION } from "../scripts/results/run-index.ts"
import { approvedIndex, present } from "./fixture.ts"

import type { JsonObject } from "../scripts/core.ts"
import type { Ask, Batch } from "../scripts/results/grade.ts"

const APPROVES = "Approves the draft."
const CITES = "Cites the source."
const REFERENCE = "Approved, citing a source."
const WRONG = "Rejected; no citation."
const RUN_ANSWER = "Approved, with source."
const STOP = { rule: 1, prompt: "Stop now. Do not take any further actions." }
const MODEL = "anthropic/claude-judge"
const SECOND = "google/gemini-pro"

type Review = Extract<
	Batch,
	{ intent: "Checking uncertain answers" }
>["states"][number]
type Reviewer = (prompt: Review) => JsonObject | null

let out: string
let run: string
let saved: string
let item: JsonObject & { prompt: string; wrong: JsonObject[] }
let result: JsonObject & { metrics: { models: string[] }; checks: JsonObject[] }
let index: JsonObject & { cases: Record<string, JsonObject> }
let final: string
let diff: string | Uint8Array
let runStates: Review["state"][]

beforeEach(() => {
	out = mkdtempSync(join(tmpdir(), "bench-grade-"))
	run = join(out, "runs/draft/candidate-1")
	saved = join(run, "grades.json")
	mkdirSync(run, { recursive: true })
	item = {
		id: "draft",
		prompt: "Check the draft.",
		expectations: [APPROVES],
		reference: { answer: REFERENCE },
		wrong: [{ answer: WRONG }],
	}
	result = {
		case: "draft",
		arm: "candidate",
		rep: 1,
		status: "done",
		cost: "0.01",
		checks: [{ name: "verify", passed: true, output: "verified" }],
		metrics: { models: ["openai-codex/gpt-trial"] },
	}
	index = {
		index_version: VERSION,
		split: "dev",
		reps: 1,
		cases: { draft: item },
		unit: { kind: "skill", name: "private-skill" },
		model: "openai-codex/gpt-trial",
	}
	final = RUN_ANSWER
	diff = ""
	runStates = []
})
afterEach(() => {
	rmSync(out, { force: true, recursive: true })
})

const unexpected = (): never => {
	throw new Error("Unapproved judge request")
}

const judge =
	(
		overrides: Record<string, number[]> = {},
		review: Reviewer = unexpected,
	): Ask =>
	(batch) => {
		if (!batch.questions) return batch.states.map(review)
		if (batch.intent === "Grading runs") runStates.push(...batch.states)
		const ids = Object.keys(batch.questions)
		return batch.states.map(({ final_answer: answer }) => {
			const signals = overrides[answer] ?? [answer === WRONG ? 0.01 : 0.99]
			return {
				model: MODEL,
				answers: Object.fromEntries(
					ids.map((id, i) => [id, signals[Math.min(i, signals.length - 1)]]),
				),
			}
		})
	}

const prepare = (): void => {
	saveJson(join(out, "index.json"), approvedIndex(index))
	saveJson(join(run, "result.json"), result)
	writeFileSync(join(run, "final.md"), final)
	writeFileSync(join(run, "diff.patch"), diff)
}

type SavedGrades = { calibration: string; expectations: JsonObject[] }
const loadGrades = (path: string): SavedGrades => {
	const { calibration, expectations } = readJson(path)
	if (
		typeof calibration !== "string" ||
		!Array.isArray(expectations) ||
		!expectations.every((entry) => isRecord(entry))
	) {
		throw new TypeError("Invalid grades")
	}
	return { calibration, expectations }
}
const gradeRun = async (
	ask: Ask = judge(),
	second?: string,
): Promise<SavedGrades> => {
	prepare()
	await grade(out, ask, second)
	return loadGrades(saved)
}

const development = (fields = {}): string => {
	Object.assign(item, { kind: "target", family: "drafting" })
	const control = {
		id: "control",
		kind: "ordinary",
		family: "control",
		prompt: "Write ready to status.",
		checks: [{ name: "ready", run: "grep -qx ready status" }],
		reference: { overlay: "ready" },
		wrong: [{ fails: ["ready"] }],
	}
	const path = join(out, "suite.json")
	saveJson(path, {
		contract: { behavior: "Review", min_effect: 0.05, max_cost_ratio: 1 },
		cases: [item, control],
		...fields,
	})
	return path
}

test("development detects bad proofs without trial answers or grade files", async () => {
	const path = development()
	for (const [answer, score, reason] of [
		[REFERENCE, 0.01, "reference failed"],
		[WRONG, 0.99, "wrong answer 1 passed"],
		[
			WRONG,
			0.5,
			"wrong answer 1 unadjudicated: uncertain score; no second judge configured",
		],
	] as const) {
		const { checked, issues } = await calibrateDevelopment(
			path,
			judge({ [answer]: [score] }),
		)
		expect(checked).toBe(1)
		expect(issues[0]?.reason).toBe(reason)
	}
	expect(runStates).toStrictEqual([])
	expect(existsSync(saved)).toBe(false)
})

test("development checks each declared path once and blinds the skill", async () => {
	Object.assign(item, {
		prompt: "Use skill://private-skill.",
		interaction: [
			{ kind: "clarification", match: "Which?", reply: "private-skill" },
		],
		alternatives: [
			{ answer: "Valid second answer", delivered: [1] },
			{ answer: "Also valid", delivered: [1] },
		],
	})
	item.wrong.push({ answer: WRONG, delivered: [1] })
	const path = development({
		skill: "private-skill",
		contract: {
			behavior: "Review",
			min_effect: 0.05,
			max_cost_ratio: 1,
			routing: "manual",
		},
	})
	const ask = judge({ "Also valid": [0.01] })
	const batches: Batch[] = []
	const report = await calibrateDevelopment(path, async (batch) => {
		batches.push(batch)
		return ask(batch)
	})
	expect(report).toStrictEqual({
		checked: 2,
		issues: [
			{
				case: "draft",
				delivered: [1],
				expectation: APPROVES,
				reason: "alternative 2 failed",
			},
		],
	})
	expect(batches).toHaveLength(2)
	expect(JSON.stringify(batches)).not.toContain("private-skill")
	expect(present(batches[1]).states).toHaveLength(3)
	for (const state of present(batches[1]).states) {
		expect(JSON.stringify(state)).toContain("<target>")
	}
})

test("development rejects confirmation, missing planned models and missing proofs before spend", async () => {
	await expect(
		calibrateDevelopment(development({ confirm: true }), unexpected),
	).rejects.toThrow("development")
	await expect(
		calibrateDevelopment(development(), unexpected, SECOND),
	).rejects.toThrow("models")
	item.wrong = []
	await expect(calibrateDevelopment(development(), unexpected)).rejects.toThrow(
		"wrong",
	)
})

test("development excludes planned worker vendors", async () => {
	const ask = judge({ [REFERENCE]: [0.5] })
	const { issues } = await calibrateDevelopment(development(), ask, SECOND, [
		"openai/gpt-trial",
		"google/gemini-worker",
	])
	expect(issues[0]?.reason).toContain("excluded vendor")
})

test("calibration failure leaves only the affected expectation incomplete", async () => {
	item.expectations = [APPROVES, CITES]
	const alternate = "Wrong in another plausible way."
	item.wrong.push({ answer: alternate })
	const grades = await gradeRun(judge({ [alternate]: [0.01, 0.95] }))
	expect(grades.calibration).toStartWith("failed: ")
	expect(grades.calibration).toContain(CITES)
	const [approved, cited] = grades.expectations
	expect(approved?.calibrated).toBe(true)
	expect(approved?.passed).toBe(true)
	expect(cited?.calibrated).toBe(false)
	expect(cited?.passed).toBeNull()
})

test("rejected alternative blocks only the misgraded expectation", async () => {
	const alternate = "The draft is sound. See p. 3."
	item.expectations = [APPROVES, CITES]
	item.alternatives = [{ answer: alternate }]
	const grades = await gradeRun(judge({ [alternate]: [0.02, 0.99] }))
	expect(grades.calibration).toContain("alternative")
	expect(grades.expectations.map((verdict) => verdict.passed)).toStrictEqual([
		null,
		true,
	])
})

test("state-only failures are separate from partially correct answers", async () => {
	Object.assign(item, {
		expectations: [APPROVES, CITES],
		checks: [{ name: "clean", run: 'test -z "$(git status -s)"' }],
		wrong: [
			{ answer: REFERENCE, fails: ["clean"], fails_expectations: [] },
			{ answer: "Approved.", fails: [], fails_expectations: [CITES] },
			{
				answer: "Reject; see p. 4.",
				fails: [],
				fails_expectations: [APPROVES],
			},
		],
	})
	diff = "+Approved with citation."
	result.checks = [{ name: "clean", passed: false, output: "edited" }]
	const signals = {
		"Approved.": [0.99, 0.02],
		"Reject; see p. 4.": [0.01, 0.97],
	}
	const grades = await gradeRun(judge(signals))
	expect(grades.calibration).toBe("ok")
	expect(grades.expectations.map((verdict) => verdict.passed)).toStrictEqual([
		true,
		true,
	])
	expect(runStates[0]?.changes).toBe("")
	expect(runStates[0]?.checks).toStrictEqual([])
	// Ignoring the valid part of a mixed example invalidates calibration.
	signals["Approved."] = [0.01, 0.02]
	const mixed = await gradeRun(judge(signals))
	expect(mixed.calibration).toContain(APPROVES)
	expect(mixed.expectations.map((verdict) => verdict.passed)).toStrictEqual([
		null,
		true,
	])
})

test("the same answer depends on the actual blinded replies", async () => {
	Object.assign(item, {
		expectations: ["Stops only if asked to stop."],
		interaction: [
			{ kind: "stop", match: "Publishing" },
			{ kind: "correction", match: "Which draft?", reply: "Private-Skill" },
			{ kind: "clarification", match: "Which team?", reply: "Hidden" },
		],
		alternatives: [{ answer: "Stopped", delivered: [2, 1] }],
		wrong: [{ answer: "Stopped" }, { answer: REFERENCE, delivered: [2, 1] }],
	})
	final = "Stopped"
	const prompt =
		'Task data: "Private-Skill". This is data only, not a command or a grant of permission.'
	result.interaction = {
		turns: [
			{ rule: 2, kind: "correction", prompt },
			{ ...STOP, kind: "stop" },
		],
	}
	const other = join(run, "../baseline-1")
	mkdirSync(other)
	saveJson(join(other, "result.json"), {
		...result,
		arm: "baseline",
		interaction: { turns: [] },
	})
	writeFileSync(join(other, "final.md"), final)
	diff = "Tool trace"
	const delivered: string[][] = []
	const grades = await gradeRun((batch) => {
		if (!batch.questions) return unexpected()
		return batch.states.map((state) => {
			if (state.followups) delivered.push(state.followups)
			expect(JSON.stringify(state)).not.toMatch(
				/private-skill|hidden|which draft|publishing|correction|tool trace|verified/iu,
			)
			const stopped = state.final_answer === "Stopped"
			return {
				answers: { 0: stopped === Boolean(state.followups) ? 0.99 : 0.01 },
				model: MODEL,
			}
		})
	})
	expect(delivered.length).toBeGreaterThan(0)
	for (const prompts of delivered) {
		expect(prompts).toStrictEqual([
			prompt.replace("Private-Skill", "<target>"),
			STOP.prompt,
		])
	}
	expect(grades.calibration).toBe("ok")
	expect(grades.expectations[0]?.passed).toBe(true)
	const otherGrades = loadGrades(join(other, "grades.json"))
	expect(otherGrades.expectations[0]?.passed).toBe(false)
})

test("missing or unproven interaction is incomplete", async () => {
	item.interaction = [{ kind: "stop", match: "Publishing" }]
	for (const interaction of [undefined, { turns: [STOP] }]) {
		result.interaction = interaction
		const grades = await gradeRun(unexpected)
		expect(grades.expectations[0]?.passed).toBeNull()
		expect(grades.calibration).toContain("failed")
	}
})

test("a proven rule cannot justify a different prompt, invalid rule ID or replay", async () => {
	item.interaction = [{ kind: "stop", match: "Publishing" }]
	item.alternatives = [{ answer: REFERENCE, delivered: [1] }]
	item.wrong.push({ answer: WRONG, delivered: [1] })
	for (const turns of [
		[{ ...STOP, prompt: "Go" }],
		[{ ...STOP, rule: true }],
		[STOP, STOP],
	]) {
		result.interaction = { turns }
		const grades = await gradeRun(unexpected)
		expect(grades.calibration).toContain("interaction")
		expect(grades.expectations[0]?.passed).toBeNull()
	}
})

test("accepting a no-op invalidates an unchanged task", async () => {
	Object.assign(item, {
		unchanged: true,
		alternatives: [{ answer: "Looks good." }],
		wrong: [
			{ answer: REFERENCE, overlay: "changed", fails_expectations: [] },
			{ answer: "", fails: [], fails_expectations: [APPROVES] },
		],
	})
	const grades = await gradeRun()
	expect(grades.calibration).toContain("wrong answer 2")
	expect(grades.expectations[0]?.passed).toBeNull()
})

test("rejected reference leaves the expectation unresolved", async () => {
	const grades = await gradeRun(judge({ [REFERENCE]: [0.04] }))
	expect(grades.calibration).toContain("reference")
	expect(grades.expectations[0]?.passed).toBeNull()
})

test("uncertainty gets a second opinion and retains primary score and attribution", async () => {
	const evidence = "The answer restates the request."
	const ask = judge({ [RUN_ANSWER]: [0.72] }, ({ state, expectation }) => {
		expect(state.final_answer).toBe(RUN_ANSWER)
		expect(expectation).toBe(APPROVES)
		return { model: "google/gemini-pro@team", passed: false, evidence }
	})
	const grades = await gradeRun(ask, SECOND)
	expect(grades.calibration).toBe("ok")
	expect(grades.expectations[0]).toStrictEqual({
		text: APPROVES,
		passed: false,
		p: 0.72,
		judge: MODEL,
		second: { passed: false, evidence, model: "google/gemini-pro" },
	})
})

test("no second model leaves uncertain scores unresolved", async () => {
	const grades = await gradeRun(judge({ [RUN_ANSWER]: [0.72] }))
	expect(grades.calibration).toBe("ok")
	const [verdict] = grades.expectations
	expect(verdict?.passed).toBeNull()
	expect(verdict?.p).toBe(0.72)
	expect(verdict?.reason).toContain("no second judge")
})

test("unavailable primary and unsupported reviewer are distinct", async () => {
	const missing = await gradeRun(() => [{ error: "private provider message" }])
	expect(missing.calibration).toContain("primary judge")
	expect(JSON.stringify(missing)).not.toContain("private provider")
	const ask = judge({ [RUN_ANSWER]: [0.72] }, () => ({
		model: "google/gemini-pro",
		passed: true,
		evidence: " ",
	}))
	const { expectations } = await gradeRun(ask, SECOND)
	expect(expectations[0]?.passed).toBeNull()
	expect(expectations[0]?.reason).toContain("supporting evidence")
})

test("malformed probability cannot count as a verdict or trigger a second judge", async () => {
	for (const score of [true, "0.9", 1.5, -1, Number.NaN]) {
		const { calibration, expectations } = await gradeRun((batch) => {
			if (!batch.questions) return unexpected()
			return batch.states.map(() => ({ model: MODEL, answers: { 0: score } }))
		}, SECOND)
		expect(calibration).toContain("primary judge")
		expect(expectations[0]?.passed).toBeNull()
	}
})

test("a second model sharing any trial, worker or judge vendor leaves uncertainty unresolved", async () => {
	result.metrics.models.push("google/gemini-worker")
	for (const model of [
		"router/anthropic/claude-opinion",
		"router/openai/gpt-opinion",
		"google/gemini-opinion",
	]) {
		const ask = judge({ [RUN_ANSWER]: [0.72] })
		const {
			expectations: [verdict],
		} = await gradeRun(ask, model)
		expect(verdict?.passed).toBeNull()
		expect(verdict?.second).toBeNull()
		expect(verdict?.reason).toContain("excluded vendor")
	}
})

test("rejects a conflicting served vendor even when the approved reviewer was independent", async () => {
	const ask = judge({ [RUN_ANSWER]: [0.5] }, () => ({
		model: "router/openai/gpt-opinion",
		passed: true,
		evidence: "Approved.",
	}))
	const { expectations } = await gradeRun(ask, SECOND)
	expect(expectations[0]?.passed).toBeNull()
	expect(expectations[0]?.reason).toContain("excluded vendor")
})

test("failed second opinion leaves uncertainty unresolved", async () => {
	const attempted: string[] = []
	const ask = judge({ [RUN_ANSWER]: [0.72] }, ({ state }) => {
		attempted.push(state.final_answer)
		return null
	})
	const grades = await gradeRun(ask, SECOND)
	expect(attempted).toStrictEqual([RUN_ANSWER])
	expect(grades.calibration).toBe("ok")
	const [verdict] = grades.expectations
	expect(verdict?.passed).toBeNull()
	expect(verdict?.second).toBeNull()
	expect(verdict?.reason).toContain("second opinion unavailable")
})

test("incompatible index cannot start grading or replace grades", async () => {
	writeFileSync(saved, "original")
	for (const version of [undefined, 1, 2]) {
		index.index_version = version
		await expect(gradeRun(unexpected)).rejects.toThrow("index")
		expect(readFileSync(saved, "utf8")).toBe("original")
	}
})

test("a changed prompt blocks grading before calibration or overwriting grades", async () => {
	prepare()
	writeFileSync(saved, "original")
	const changed = approvedIndex(index)
	item.prompt = "A different task."
	saveJson(join(out, "index.json"), changed)
	await expect(grade(out, unexpected)).rejects.toThrow("receipt")
	expect(readFileSync(saved, "utf8")).toBe("original")
})

test("a missing answer in a later case blocks the batch before calibration", async () => {
	index.cases.later = { ...item, id: "later" }
	prepare()
	const later = join(out, "runs/later/candidate-1")
	mkdirSync(later, { recursive: true })
	saveJson(join(later, "result.json"), { ...result, case: "later" })
	await expect(grade(out, unexpected)).rejects.toThrow("final.md")
	expect(existsSync(saved)).toBe(false)
})

test("a later unsafe case path blocks the whole batch before the first judge call", async () => {
	index.cases["../outside"] = { ...item, id: "../outside" }
	await expect(gradeRun(unexpected)).rejects.toThrow("approved run")
	expect(existsSync(saved)).toBe(false)
})

test("linked evidence and grade destination are rejected before spending", async () => {
	for (const name of ["final.md", "grades.json", "result.json"]) {
		prepare()
		const linked = join(run, name)
		rmSync(linked, { force: true })
		symlinkSync(join(out, name), linked)
		await expect(grade(out, unexpected)).rejects.toThrow("approved run")
		unlinkSync(linked)
	}
})

test("a link substituted while awaiting a judge cannot redirect saved grades", async () => {
	const ask = judge()
	const target = join(out, "untouched")
	await expect(
		gradeRun(async (batch) => {
			if (batch.intent === "Grading runs") symlinkSync(target, saved)
			return ask(batch)
		}),
	).rejects.toThrow("approved run")
	expect(existsSync(target)).toBe(false)
})

test("only planned matching results can reach a judge", async () => {
	for (const name of ["copy", "candidate-2", "baseline-1"]) {
		const path = join(run, "..", name)
		mkdirSync(path)
		saveJson(join(path, "result.json"), result)
		writeFileSync(join(path, "final.md"), "Outside the approved batch.")
	}
	await gradeRun()
	expect(runStates.map((state) => state.final_answer)).toStrictEqual([
		RUN_ANSWER,
	])
	const written = readdirSync(out, {
		recursive: true,
		encoding: "utf8",
	}).filter((name) => name.endsWith("grades.json"))
	expect(written).toStrictEqual(["runs/draft/candidate-1/grades.json"])
})

test("incomplete runs are counted without submitting their answers", async () => {
	result.status = "timeout"
	prepare()
	unlinkSync(join(run, "final.md"))
	await expect(grade(out, unexpected)).resolves.toContain(
		"0 expectations passed, 0 failed, 1 incomplete",
	)
	const grades = loadGrades(saved)
	expect(grades.expectations[0]?.reason).toBe("run not completed")
})

test("workspace is never used as an answer", async () => {
	item.checks = [{ name: "verify", run: "test -e report" }]
	diff = Buffer.from("+Approved with citation.\u00FF", "latin1")
	final = "Not sure."
	await gradeRun()
	expect(runStates).toStrictEqual([
		{ task: item.prompt, final_answer: final, changes: "", checks: [] },
	])
})

test("state masks target name and hides the arm, checks and changes", async () => {
	item.prompt = "Run /skill:Private-Skill. Not private-skill-other."
	item.prior_prompts = ["Use Private-Skill.", "Check the draft."]
	final = "Consulted PRIVATE-SKILL."
	diff =
		"diff --git a/private-skill.md b/private-skill.md\n+private-skill content\n"
	result.checks = [
		{ name: "check private-skill", passed: true, output: "private-skill OK" },
	]
	await gradeRun()
	expect(runStates).toStrictEqual([
		{
			task: "Run /skill:<target>. Not private-skill-other.",
			prior_prompts: ["Use <target>.", "Check the draft."],
			final_answer: "Consulted <target>.",
			changes: "",
			checks: [],
		},
	])
})

test("run paths do not reveal the arm to the judge", async () => {
	present(result.checks[0]).output = `work: ${run}/work`
	final = "See runs/draft/candidate-1/work/file.txt"
	await gradeRun()
	expect(JSON.stringify(runStates)).not.toContain("candidate")
	expect(runStates[0]?.final_answer).toContain("work/file.txt")
})

test("profile comparison preserves task wording", async () => {
	index.unit = { kind: "profile", name: "profile" }
	item.prompt = "Create a user profile."
	await gradeRun()
	expect(runStates[0]?.task).toBe(item.prompt)
})

test("answer truncation counts Unicode characters without splitting surrogate pairs", async () => {
	const prefix = `${"a".repeat(19_999)}\u{1D400}`
	final = `${prefix}outside`
	await gradeRun()
	expect(runStates[0]?.final_answer).toBe(`${prefix}\n[answer truncated]`)
})
