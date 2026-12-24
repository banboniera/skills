import { afterEach, beforeEach, expect, test } from "bun:test"
import {
	mkdirSync,
	mkdtempSync,
	readFileSync,
	rmSync,
	unlinkSync,
	writeFileSync,
} from "node:fs"
import { tmpdir } from "node:os"
import { dirname, join } from "node:path"

import { ARMS, readJson, saveJson } from "../scripts/core.ts"
import { grade } from "../scripts/results/grade.ts"
import { headline } from "../scripts/results/markdown.ts"
import { build } from "../scripts/results/report.ts"
import { answerDigest, VERSION } from "../scripts/results/run-index.ts"
import { approvedIndex, present } from "./fixture.ts"

import type { Arm, Contract, JsonObject } from "../scripts/core.ts"
import type { Report } from "../scripts/results/report-data.ts"

const model = "provider/model"
const skill = "skill:boring"
type Sample = {
	cost?: string
	seconds?: number
	checks: { name: string; passed: boolean | null }[]
	metrics: JsonObject & {
		tokens: Record<string, number> & { cacheRead: number }
		models: string[]
		worker_models: { role: string; models: string[] }[]
		delivery?: { via?: string | null; timing: string }
		workers: {
			observed: number
			deliveries: Record<string, string>
			unobserved: boolean
		}
	}
} & JsonObject

const result = (arm: Arm, passed = true, cost = "0.10"): Sample => {
	const installed = arm === "candidate"
	return {
		case: "build",
		arm,
		rep: 1,
		status: "done",
		cost,
		seconds: 1.5,
		checks: [{ name: "verify", passed }],
		metrics: {
			cost: "0.01",
			tokens: { input: 20, output: 4, cacheRead: 2, cacheWrite: 1 },
			models: [model],
			main_models: [model],
			worker_models: [],
			tool_calls: { read: 2, edit: 1 },
			tool_errors: 1,
			delivery: {
				via: installed ? "read" : null,
				timing: installed ? "timely" : "n/a",
			},
			loads: installed ? [skill] : [],
			target_touched: false,
			workers: { deliveries: {}, observed: 0, unobserved: false },
		},
	}
}

type FixtureIndex = {
	cases: Record<string, JsonObject>
	roles: Record<Arm, Record<string, string>>
	installed: Record<Arm, boolean>
	contract: Contract
} & JsonObject
type Fixture = {
	out: string
	index: FixtureIndex
	save: (path: string, value: unknown) => void
	run: (name: string, sample: JsonObject, rep?: number) => void
	addCase: (name: string, kind: string, passed?: boolean) => void
	report: () => Report
	confirm: () => void
	addRouting: () => void
	noLoad: () => Sample
	markdown: () => string
}

const fixture = (out: string): Fixture => {
	const index: FixtureIndex = {
		index_version: VERSION,
		split: "dev",
		model,
		reps: 1,
		profiles: { baseline: {}, candidate: {} },
		roles: { baseline: {}, candidate: {} },
		installed: { baseline: false, candidate: true },
		unit: { kind: "skill", name: "boring" },
		contract: {
			behavior: "Repair builds for less",
			goal: "efficiency",
			min_effect: 0,
			max_quality_loss: 0.9,
			max_cost_ratio: 0.8,
			routing: "manual",
			pilot: "Stop if the next build needs manual repair.",
		},
		cases: {},
		routing: [],
	}
	const save = (path: string, value: unknown): void => {
		const file = join(out, path)
		mkdirSync(dirname(file), { recursive: true })
		saveJson(file, value)
	}
	const run = (name: string, sample: JsonObject, rep = 1): void => {
		if (typeof sample.arm !== "string") throw new TypeError("Missing arm")
		save(`runs/${name}/${sample.arm}-${rep}/result.json`, {
			...sample,
			case: name,
			rep,
		})
	}
	const addCase = (name: string, kind: string, passed = true): void => {
		index.cases[name] = {
			kind,
			family: name,
			prompt: `Use skill://boring for ${name}.`,
			checks: [{ name: "verify" }],
		}
		run(name, result("baseline", passed))
		run(name, result("candidate", passed, "0.08"))
	}
	// Four independently tied families clear this deliberately wide margin.
	for (const name of ["build", "lint", "test", "run"]) addCase(name, "target")
	const report = (): Report => {
		save("index.json", approvedIndex(index))
		return build(out)
	}
	const confirm = (): void => {
		index.split = "confirm"
		index.freeze_id = "123456789abc"
		index.freeze_digest = "d".repeat(64)
		delete index.contract.pilot
	}
	const addRouting = (): void => {
		index.contract.routing = { max_miss_rate: 0, max_false_load_rate: 0 }
		index.routing = [
			{ id: "yes", query: "Repair builds", should_load: true },
			{ id: "near", query: "Explain builds", should_load: false },
		]
		for (const name of ["yes", "near"]) {
			for (const arm of ARMS) {
				save(`probes/${name}/${arm}-1/result.json`, {
					...result(arm),
					case: name,
				})
			}
		}
	}
	const noLoad = (): Sample => {
		const value = result("candidate")
		value.metrics.loads = []
		value.metrics.delivery = { timing: "never" }
		save("probes/near/candidate-1/result.json", { ...value, case: "near" })
		return value
	}
	return {
		out,
		index,
		save,
		run,
		addCase,
		report,
		confirm,
		addRouting,
		noLoad,
		markdown: () => readFileSync(join(out, "report.md"), "utf8"),
	}
}

let scenario: Fixture
beforeEach(() => {
	const out = mkdtempSync(join(tmpdir(), "bench-report-"))
	scenario = fixture(out)
})
afterEach(() => {
	rmSync(scenario.out, { recursive: true, force: true })
})

const candidatePath = "runs/build/candidate-1/result.json"
const candidateGrades = "runs/build/candidate-1/grades.json"
const yesCandidate = "probes/yes/candidate-1/result.json"
const yesBaseline = "probes/yes/baseline-1/result.json"

const saveGrades = (arm: Arm, grades: JsonObject): void => {
	const { index, out, save } = scenario
	const dir = `runs/build/${arm}-1`
	const sample = readJson(join(out, dir, "result.json"))
	const answer = "Build explained."
	writeFileSync(join(out, dir, "final.md"), answer)
	save(`${dir}/grades.json`, {
		...grades,
		answer_digest: answerDigest(present(index.cases.build), sample, answer),
	})
}

test("reports absolute rates and all-rep reliability", () => {
	const { index, confirm, run, report, markdown } = scenario
	confirm()
	index.reps = 2
	for (const name of Object.keys(index.cases)) {
		run(name, result("baseline", name !== "lint"), 2)
		run(name, result("candidate", true, "0.08"), 2)
	}
	const data = report()
	expect(data.pass_rate).toStrictEqual({ baseline: 0.875, candidate: 1 })
	expect(data.slices.target?.all_reps.baseline).toBe(0.75)
	expect(data.evidence).toBe("inconclusive")
	expect(data.recommendation).toBe("adopt")
	expect(data.next_action).toMatch(/coverage/u)
	expect(markdown()).toMatch(/0\.875/u)
})

test("counts session cap exhaustion only with valid evidence and not as a probe miss", () => {
	const { save, report, addRouting } = scenario
	const sample: Sample = {
		...result("candidate"),
		status: "exhausted",
		checks: [],
	}
	save(candidatePath, sample)
	const data = report()
	expect(data.slices.target?.family_counts.build?.losses).toBe(1)
	expect(present(data.pairs[0]).candidate.reason).toMatch(/cap/u)
	addRouting()
	save(yesCandidate, { ...sample, case: "yes" })
	expect(report().routing.candidate?.recall.rate).toBeNull()
	for (const change of [{ models: [] }, { target_touched: true }]) {
		save(candidatePath, {
			...sample,
			metrics: { ...sample.metrics, ...change },
		})
		expect(report().evidence).toBe("invalid")
	}
})

test("does not recommend changes from diagnostics or calibration", () => {
	const { index, report, markdown } = scenario
	const { contract } = index
	delete contract.pilot
	for (const mode of ["forced", "disabled"] as const) {
		contract.diagnostic = mode
		expect(report().recommendation).toBe("diagnostic only")
		expect(markdown()).toContain(mode)
	}
	delete contract.diagnostic
	contract.calibration = true
	expect(report().recommendation).toBe("calibration only")
})

test("blocks on slice regression but not shared failure", () => {
	const { index, confirm, addCase, run, report, markdown } = scenario
	confirm()
	index.contract.max_quality_loss = 0.89
	for (let i = 0; i < 60; i++) addCase(`routine${i}`, "ordinary", false)
	expect(report().recommendation).toBe("adopt")
	for (let i = 0; i < 60; i++) run(`routine${i}`, result("baseline"))
	const data = report()
	expect(data.recommendation).toBe("revise")
	expect(data.safeguards).toBe("passed")
	expect(markdown()).toMatch(/regressed/u)
})

test("blocks confirmation on collateral uncertainty", () => {
	const { confirm, addCase, report } = scenario
	confirm()
	for (const kind of ["ordinary", "adjacent"]) {
		addCase("extra", kind)
		const data = report()
		expect(data.quality).toBe("met")
		expect(data.recommendation).toBe("keep baseline")
		expect(data.reasons.join(" ")).toContain(kind)
	}
})

test("uses a group cap to uncover hidden regression and shows cache differences", () => {
	const { index, run, report, markdown } = scenario
	const { contract } = index
	contract.usage_weights = { target: 0.9, ordinary: 0.1 }
	present(index.cases.lint).kind = "ordinary"
	for (const name of ["build", "test", "run"]) {
		run(name, result("candidate", true, "0.05"))
	}
	const sample = result("candidate", true, "0.18")
	Object.assign(sample.metrics.tokens, { input: 22, cacheRead: 0 })
	run("lint", sample)
	expect(report().recommendation).toBe("provisional")
	contract.group_cost_limits = { target: 0.5, ordinary: 1.05 }
	const data = report()
	expect(data.cost_ratio).toBe(0.63)
	expect(data.recommendation).toBe("revise")
	expect(data.decision_reason).toMatch(
		/ordinary: cost ratio 1\.8 exceeds 1\.05/u,
	)
	const { ordinary } = data.group_costs
	expect(ordinary?.cost_ratio).toBe(1.8)
	expect(ordinary?.resources.baseline.cache_read).toBe(2)
	expect(ordinary?.resources.candidate.cache_read).toBe(0)
	expect(markdown()).toMatch(/ordinary: cost ratio 1\.8 exceeds 1\.05/u)
	contract.group_cost_limits.ordinary = 1.8
	expect(report().recommendation).toBe("provisional")
})

test("does not qualify zero group baseline for a pilot", () => {
	const { index, run, report } = scenario
	present(index.cases.lint).kind = "adjacent"
	index.contract.group_cost_limits = { target: 1, adjacent: 1 }
	for (const arm of ARMS) run("lint", result(arm, true, "0"))
	const data = report()
	expect(data.cost_ratio).toBe(0.8)
	expect(data.cost).toBe("unknown")
	expect(data.recommendation).toBe("keep baseline")
})

test("weights family means, not session counts, for cost", () => {
	const { index, run, report } = scenario
	index.contract.usage_weights = { target: 0.2, ordinary: 0.8 }
	for (const name of ["lint", "test", "run"]) {
		present(index.cases[name]).kind = "ordinary"
	}
	present(index.cases.lint).family = "test"
	run("run", result("candidate", true, "0.18"))
	const data = report()
	expect(data.cost_ratio).toBe(1.2)
	expect(data.resources.candidate.cost).toBe("0.42")
	expect(data.cost).toBe("exceeded")
})

test("keeps raw group ratios distinct from a single weighted stratum at the decimal cap", () => {
	const { index, run, report } = scenario
	index.contract.usage_weights = { target: 1 }
	index.contract.group_cost_limits = { target: 0.8 }
	for (const name of Object.keys(index.cases)) {
		const repeated = name !== "run"
		if (repeated) present(index.cases[name]).family = "together"
		run(name, result("baseline", true, "3e-25"))
		run(name, result("candidate", true, repeated ? "3e-25" : "1.8e-25"))
	}
	const data = report()
	expect(data.cost_ratio).toBe(0.8)
	expect(data.group_costs.target?.cost_ratio).toBe(0.9)
	expect(data.recommendation).toBe("revise")
	expect(data.decision_reason).toMatch(/target: cost ratio 0\.9/u)
})

test("vetoes even unweighted confirmation on missing ordinary evidence", () => {
	const { index, confirm, report } = scenario
	confirm()
	index.cases.routine = {
		kind: "ordinary",
		family: "routine",
		checks: [{ name: "verify" }],
	}
	const data = report()
	expect(data.quality).toBe("met")
	expect(data.evidence).toBe("invalid")
	expect(data.recommendation).toBe("keep baseline")
	index.contract.usage_weights = { target: 1 }
	const weighted = report()
	expect(weighted.mean).toBeNull()
	expect(weighted.recommendation).toBe("keep baseline")
})

test("distinguishes clarifications from corrections", () => {
	const { index, save, report, markdown } = scenario
	const interaction = {
		turns: [],
		clarifications: 2,
		redundant: 0,
		corrections: 1,
		refusals: 0,
		stops: 0,
	}
	present(index.cases.build).interaction = { turns: [] }
	save(candidatePath, { ...result("candidate"), interaction })
	expect(present(report().pairs[0]).candidate.interaction?.corrections).toBe(1)
	expect(markdown()).toMatch(/clarifications: 2/u)
	expect(markdown()).toMatch(/corrections: 1/u)
})

test("does not turn unanimous calibration wins into an improvement claim", () => {
	const { index, run, report } = scenario
	index.unit = { kind: "profile" }
	index.installed.candidate = false
	index.contract = {
		behavior: "Measure repeatability",
		calibration: true,
		min_effect: 0,
		max_cost_ratio: 1,
	}
	for (const name of Object.keys(index.cases)) {
		run(name, result("baseline", false))
	}
	const summary = report()
	expect(summary.mean).toBe(1)
	expect(summary.recommendation).toBe("calibration only")
})

test("accepts an approved worker only in its role", () => {
	const { index, save, report } = scenario
	index.roles = { candidate: { review: "p/other" }, baseline: {} }
	present(index.cases.build).required_workers = { candidate: 1 }
	const sample = result("candidate")
	const { metrics } = sample
	save(candidatePath, sample)
	expect(present(report().pairs[0]).candidate.outcome).toBe("fail")
	metrics.workers.observed = 1
	metrics.models.push("p/other")
	const worker = { role: "review", models: ["p/other"] }
	metrics.worker_models.push(worker)
	save(candidatePath, sample)
	expect(present(report().pairs[0]).candidate.outcome).toBe("pass")
	worker.role = "wrong"
	save(candidatePath, sample)
	expect(report().quality).toBe("incomplete")
})

test("allows seconds to override zero dollars but not missing time", () => {
	const { index, run, report } = scenario
	index.contract.cost_metric = "seconds"
	for (const name of Object.keys(index.cases)) {
		for (const arm of ARMS) {
			run(name, {
				...result(arm, true, "0"),
				seconds: arm === "baseline" ? 10 : 8,
			})
		}
	}
	expect(report().cost).toBe("met")
	for (const seconds of [0, null]) {
		for (const name of Object.keys(index.cases)) {
			run(name, { ...result("baseline"), seconds })
		}
		expect(report().cost).toBe("unknown")
	}
})

test("uses the preselected resource ratio including cached tokens", () => {
	const { index, save, report } = scenario
	index.contract.cost_metric = "tokens"
	const sample = result("candidate", true, "0.08")
	sample.metrics.tokens.cacheRead += 54
	save(candidatePath, sample)
	const data = report()
	expect(data.cost_ratio).toBe(1.5)
	expect(data.cost).toBe("exceeded")
	expect(data.slices.target?.family_counts.build?.ties).toBe(1)
	expect(data.reasons.join(" ")).toMatch(/ceiling/u)
})

test("reports paid ratio, task resources and exploratory scope in the saved artifacts", () => {
	const { out, report, markdown, confirm } = scenario
	const data = report()
	const saved = readJson(join(out, "report.json"))
	expect(JSON.stringify(saved)).toBe(JSON.stringify(data))
	expect(data.quality).toBe("met")
	expect(data.recommendation).toBe("provisional")
	const text = markdown()
	expect(text).toMatch(/manual repair/u)
	expect(data.cost_ratio).toBe(0.8)
	expect(present(data.pairs[0]).candidate.outcome).toBe("pass")
	const totals = data.resources.candidate
	expect(totals.tokens).toBe(108)
	expect(totals.seconds).toBe(6)
	expect(totals.tool_calls).toBe(12)
	expect(totals.tool_errors).toBe(4)
	expect(text.split("\n")[0]).toMatch(/exploratory/u)
	expect(text).toMatch(/efficiency/u)
	expect(text).toMatch(/quality loss/u)
	expect(text).toContain(`(${candidatePath})`)
	expect(headline(data)[0]).toBe(
		"Recommendation: eligible for an opt-in pilot (exploratory, efficiency)",
	)
	confirm()
	expect(report().recommendation).toBe("adopt")
	expect(markdown().split("\n")[0]).not.toMatch(/exploratory/u)
})

test("leaves the saved report intact for incompatible indexes and invalid routing", () => {
	const { index, report, markdown } = scenario
	report()
	const original = markdown()
	delete index.index_version
	expect(report).toThrow(/index/u)
	index.index_version = 1
	expect(report).toThrow(/index/u)
	index.index_version = VERSION
	delete index.contract.routing
	expect(report).toThrow(/routing/u)
	expect(markdown()).toBe(original)
})

test("a missing, malformed or mismatched receipt cannot replace a report", () => {
	const { index, out, report, save, markdown } = scenario
	report()
	const original = markdown()
	const approved = approvedIndex(index)
	for (const change of [
		{ receipt: undefined },
		{ receipt: [approved.receipt] },
		{ split: "confirm" },
		{ contract: { ...index.contract, max_cost_ratio: 2 } },
	]) {
		save("index.json", { ...approved, ...change })
		expect(() => build(out)).toThrow(/receipt/u)
		expect(markdown()).toBe(original)
	}
})

test("confirmation requires a freeze ID and digest even with a matching receipt", () => {
	const { confirm, index, report } = scenario
	for (const change of [
		{ freeze_id: undefined },
		{ freeze_id: "not-a-freeze" },
		{ freeze_digest: undefined },
		{ freeze_digest: "z".repeat(64) },
	]) {
		confirm()
		Object.assign(index, change)
		expect(report).toThrow(/freeze/u)
	}
})

test("requires explicit target prompts for manual use", () => {
	const { index, report } = scenario
	present(index.cases.build).prompt = "Build the project"
	expect(report).toThrow(/explicit/u)
})

test("does not treat unknown metrics as free or zero", () => {
	const { save, report, markdown } = scenario
	const value = result("candidate")
	delete value.seconds
	delete value.cost
	Object.assign(value.metrics, {
		tokens: {},
		tool_errors: null,
		tool_calls: null,
	})
	save(candidatePath, value)
	const data = report()
	expect(data.cost_ratio).toBeNull()
	expect(data.quality).toBe("met")
	expect(data.cost).toBe("unknown")
	expect(data.recommendation).toBe("keep baseline")
	for (const field of [
		"tokens",
		"seconds",
		"tool_calls",
		"tool_errors",
		"cost",
	] as const) {
		expect(data.resources.candidate[field]).toBeNull()
	}
	expect(markdown()).toMatch(/unknown/u)
})

test("includes gate outcomes and costs", () => {
	const { index, save, report, markdown } = scenario
	present(index.cases.build).kind = "proceed"
	save(candidatePath, result("candidate", false, "0.16"))
	const data = report()
	expect(data.safeguards).toBe("blocked")
	expect(data.recommendation).toBe("revise")
	expect(data.cost_ratio).toBe(1)
	expect("build" in present(data.slices.target).families).toBeFalse()
	expect(markdown()).toMatch(/verify/u)
})

test("missing grades call for separate approval, unlike failed calibration", () => {
	const { index, report } = scenario
	present(index.cases.build).expectations = ["explained"]
	expect(report().next_action).toContain(
		"Paid grading requires separate approval",
	)
	for (const arm of ARMS) {
		saveGrades(arm, { calibration: "failed: explained: reference failed" })
	}
	expect(report().next_action).toContain("resolve the evidence gap")
})

test("preserves a failed safeguard despite missing, failed or uncertain grading", () => {
	const { index, save, report, markdown } = scenario
	Object.assign(present(index.cases.build), {
		kind: "critical",
		expectations: ["explained"],
	})
	save(candidatePath, result("candidate", false))
	saveGrades("baseline", {
		calibration: "ok",
		expectations: [{ text: "explained", passed: true }],
	})
	for (const [grades, gap] of [
		[null, "missing or unreadable grades"],
		[
			{ calibration: "failed: explained: reference failed" },
			"reference failed",
		],
		[
			{
				calibration: "ok",
				expectations: [
					{
						text: "explained",
						passed: null,
						p: 0.53,
						reason: "second opinion unavailable",
					},
				],
			},
			"second opinion unavailable (p=0.53)",
		],
	] as const) {
		if (grades) save(candidateGrades, grades)
		const data = report()
		const record = present(data.pairs[0]).candidate
		expect(record.outcome).toBe("fail")
		expect(record.gaps?.join(" ")).toContain(gap)
		expect(data.safeguards).toBe("blocked")
		expect(data.recommendation).toBe("revise")
		expect(data.decision_reason).toMatch(/verify/u)
		expect(data.next_action).toMatch(/safeguard/u)
		const text = markdown()
		expect(text).toContain(gap)
		expect(text).toContain("(runs/build/candidate-1/final.md)")
		expect(text.indexOf("Next:")).toBeLessThan(
			text.indexOf("Quality evidence:"),
		)
	}
})

test("preserves a calibrated loss but not a gain from partial grading", () => {
	const { index, report } = scenario
	present(index.cases.build).expectations = ["correct", "clear"]
	const grades: { calibration: string; expectations: JsonObject[] } = {
		calibration: "failed: clear: reference failed",
		expectations: [
			{ text: "correct", passed: false, calibrated: true },
			{ text: "clear", passed: null, calibrated: false },
		],
	}
	saveGrades("baseline", grades)
	saveGrades("candidate", {
		calibration: "ok",
		expectations: ["correct", "clear"].map((text) => ({ text, passed: true })),
	})
	const data = report()
	const record = present(data.pairs[0]).baseline
	expect(record.outcome).toBe("fail")
	expect(record.reason).toMatch(/correct/u)
	expect(data.decision_reason).toMatch(/clear/u)
	expect(data.mean).toBeNull()
	expect(data.recommendation).toBe("keep baseline")
	delete present(grades.expectations[0]).calibrated
	saveGrades("baseline", grades)
	expect(present(report().pairs[0]).baseline.outcome).toBe("incomplete")
})

test("blocks on a missing worker requirement even without answer grades", () => {
	const { index, report } = scenario
	index.roles.candidate = { review: "p/other" }
	Object.assign(present(index.cases.build), {
		kind: "critical",
		required_workers: { candidate: 1 },
		expectations: ["explained"],
	})
	const data = report()
	expect(data.safeguards).toBe("blocked")
	expect(data.decision_reason).toMatch(/worker roles/u)
})

test("allows only verified unique checks to block safeguards", () => {
	const { index, save, report, markdown } = scenario
	Object.assign(present(index.cases.build), {
		kind: "critical",
		checks: [{ name: "verify" }, { name: "clean" }],
	})
	const sample = result("candidate", false)
	sample.checks.push({ name: "clean", passed: null })
	save(candidatePath, sample)
	expect(report().safeguards).toBe("blocked")
	expect(markdown()).toMatch(/check: clean/u)
	for (const change of [
		{ case: "different" },
		{ status: "timeout" },
		{ checks: [{ name: "unplanned", passed: false }] },
		{ checks: [sample.checks[0], { name: "verify", passed: true }] },
	]) {
		save(candidatePath, { ...sample, ...change })
		expect(report().safeguards).toBe("incomplete")
	}
})

test("does not drop missing trailing repetitions", () => {
	const { index, report, markdown } = scenario
	index.reps = 2
	const data = report()
	expect(data.quality).toBe("incomplete")
	expect(data.recommendation).toBe("keep baseline")
	expect(data.lower).toBeNull()
	expect(markdown()).toMatch(/candidate-2/u)
})

test("does not count failed or unverified runs as task losses", () => {
	const { save, report } = scenario
	const path = "runs/build/baseline-1/result.json"
	for (const change of [
		{ status: "timeout" },
		{ checks: [] },
		{ checks: [{ name: "verify", passed: null }] },
		{ checks: [{ name: "other", passed: true }] },
		{ case: "wrong" },
	]) {
		save(path, { ...result("baseline"), ...change })
		expect(report().quality).toBe("incomplete")
	}
	for (const change of [
		{ models: [] },
		{ models: [model, "fallback"] },
		{ target_touched: true },
	]) {
		const value = result("baseline")
		Object.assign(value.metrics, change)
		save(path, value)
		expect(report().quality).toBe("incomplete")
	}
})

test("identifies which grading proof failed", () => {
	const { index, save, report, markdown } = scenario
	present(index.cases.build).expectations = ["explained"]
	save(candidateGrades, {
		calibration: "failed: explained: alternative 1 failed",
	})
	expect(report().quality).toBe("incomplete")
	expect(markdown()).toMatch(/explained: alternative 1 failed/u)
})

test("a grade only counts for the answer and conversation sent to the judge", async () => {
	const { out, index, report, save } = scenario
	index.cases.build = {
		...index.cases.build,
		expectations: ["explained"],
		reference: { answer: "yes" },
		wrong: [{ answer: "no" }],
	}
	save("index.json", approvedIndex(index))
	const answer = join(out, "runs/build/candidate-1/final.md")
	for (const arm of ARMS) {
		writeFileSync(join(out, `runs/build/${arm}-1/final.md`), "yes")
	}
	await grade(out, (batch) => {
		if (!batch.questions) throw new Error("Unexpected reviewer")
		return batch.states.map((state) => ({
			model: "independent/judge",
			answers: { 0: state.final_answer === "yes" ? 1 : 0 },
		}))
	})
	expect(report().quality).toBe("met")
	writeFileSync(answer, "no")
	expect(report().pairs[0]?.candidate.reason).toContain("stale grades")
	writeFileSync(answer, "yes")
	save(candidatePath, { ...result("candidate"), interaction: { turns: [] } })
	expect(report().quality).toBe("incomplete")
	save(candidatePath, result("candidate"))
	unlinkSync(answer)
	expect(report().quality).toBe("incomplete")
})

test("unbound answer verdicts cannot count as a gain or a loss", () => {
	const { index, save, report } = scenario
	present(index.cases.build).expectations = ["explained"]
	saveGrades("baseline", {
		calibration: "ok",
		expectations: [{ text: "explained", passed: true }],
	})
	for (const passed of [true, false]) {
		save(candidateGrades, {
			calibration: "ok",
			expectations: [{ text: "explained", passed }],
		})
		const data = report()
		const record = present(data.pairs[0]).candidate
		expect(record.outcome).toBe("incomplete")
		expect(record.reason).toContain("missing answer digest")
		expect(data.mean).toBeNull()
	}
})

test("requires calibrated complete grades matching the case", () => {
	const { index, report, markdown } = scenario
	present(index.cases.build).expectations = ["explained"]
	const grades = {
		calibration: "ok",
		expectations: [{ text: "explained", passed: true }],
	}
	saveGrades("baseline", grades)
	expect(report().quality).toBe("incomplete")
	for (const value of [
		{ ...grades, calibration: "failed" },
		{ ...grades, expectations: [{ text: "different", passed: true }] },
		{ ...grades, expectations: [{ text: "explained", passed: null }] },
	]) {
		saveGrades("candidate", value)
		expect(report().quality).toBe("incomplete")
	}
	present(grades.expectations[0]).passed = false
	saveGrades("candidate", grades)
	expect(report().slices.target?.families.build).toBe(-1)
	expect(markdown()).toContain(`(${candidateGrades})`)
})

test("does not require skill delivery for profile comparisons", () => {
	const { index, run, report, markdown } = scenario
	index.unit = { kind: "profile", name: "profile" }
	index.installed.candidate = false
	delete index.contract.routing
	for (const name of Object.keys(index.cases)) {
		const sample = result("candidate", true, "0.08")
		delete sample.metrics.delivery
		delete sample.metrics.loads
		run(name, sample)
	}
	const data = report()
	expect(data.selection).toBe("not tested")
	expect(data.recommendation).toBe("provisional")
	expect(markdown()).not.toMatch(/timely/u)
})

test("requires rollback and no task regressions for a pilot", () => {
	const { index, save, report } = scenario
	const { contract } = index
	const rollback = present(contract.pilot)
	delete contract.pilot
	expect(report().recommendation).toBe("keep baseline")
	contract.pilot = rollback
	contract.max_quality_loss = 0.03
	expect(report().recommendation).toBe("provisional")
	save(candidatePath, result("candidate", false, "0.08"))
	expect(report().recommendation).toBe("keep baseline")
})

test("requires timely use for a skill recommendation", () => {
	const { index, run, report, markdown } = scenario
	for (const name of Object.keys(index.cases)) {
		const value = result("candidate", true, "0.08")
		value.metrics.delivery = { via: "read", timing: "partial" }
		run(name, value)
	}
	const data = report()
	expect(data.quality).toBe("met")
	expect(data.recommendation).toBe("keep baseline")
	expect(markdown()).toMatch(/timely/u)
})

test("recommends only opt-in pilots on unconfirmed task wins", () => {
	const { index, run, report, confirm } = scenario
	index.contract = {
		behavior: "Fix builds",
		routing: "manual",
		min_effect: 0.1,
		max_cost_ratio: 1,
		pilot: "Stop on a broken build",
	}
	run("build", result("baseline", false))
	const data = report()
	expect(data.quality).toBe("uncertain")
	expect(data.recommendation).toBe("provisional")
	index.contract.min_effect = 0.25
	expect(report().recommendation).toBe("keep baseline")
	index.contract.min_effect = 0.1
	confirm()
	expect(report().recommendation).toBe("keep baseline")
})

test("blocks on cost overrun even when quality is met", () => {
	const { index, report } = scenario
	index.contract.max_cost_ratio = 0.79
	const data = report()
	expect(data.quality).toBe("met")
	expect(data.cost).toBe("exceeded")
	expect(data.recommendation).toBe("revise")
})

test("distinguishes opportunities from call counts", () => {
	const { index, save, report, markdown } = scenario
	present(index.cases.build).capability = "recover build"
	present(index.cases.build).incident = {
		intervention: "user corrected the command",
	}
	const value = result("candidate", true, "0.08")
	value.metrics.tool_calls = { ask: 2, read: 3 }
	save(candidatePath, value)
	const data = report()
	expect(data.resources.candidate.asks).toBe(2)
	expect(present(data.pairs[0]).capability).toBe("recover build")
	const text = markdown()
	expect(text).toMatch(/recover build/u)
	expect(text).toMatch(/user corrected the command/u)
	expect(text).toMatch(/read: 3/u)
})

test("vetoes adoption for false activation without changing task scores", () => {
	const { addRouting, confirm, report, markdown } = scenario
	addRouting()
	confirm()
	const data = report()
	expect(data.quality).toBe("met")
	expect(data.selection).toBe("blocked")
	expect(data.recommendation).toBe("revise")
	expect(markdown().split("\n")[0]).toMatch(/revise/u)
	expect(data.decision_reason).toMatch(/False load rate/u)
	expect(data.cost_ratio).toBe(0.8)
	expect(data.routing.candidate?.recall.rate).toBe(1)
	expect(data.routing.candidate?.false_loads.rate).toBe(1)
	expect(data.routing.baseline?.recall.rate).toBe(0)
	expect(markdown()).toContain("(probes/near/candidate-1/result.json)")
})

test("applies routing limits to misses and worker exposure", () => {
	const { index, addRouting, noLoad, save, report } = scenario
	addRouting()
	const value = noLoad()
	expect(report().selection).toBe("passed")
	save(yesCandidate, { ...value, case: "yes" })
	expect(report().selection).toBe("blocked")
	index.contract.routing = { max_miss_rate: 1, max_false_load_rate: 0 }
	expect(report().selection).toBe("passed")
	value.metrics.workers.deliveries = { child: "read" }
	save("probes/near/candidate-1/result.json", { ...value, case: "near" })
	expect(report().selection).toBe("blocked")
})

test("does not erase a known false load on a missing positive", () => {
	const { out, addRouting, report } = scenario
	addRouting()
	unlinkSync(join(out, yesCandidate))
	const data = report()
	expect(data.selection).toBe("blocked")
	expect(data.recommendation).toBe("revise")
	expect(data.routing.candidate?.recall.rate).toBeNull()
})

test("does not hide a candidate violation on a missing baseline", () => {
	const { out, addRouting, report, markdown } = scenario
	addRouting()
	unlinkSync(join(out, yesBaseline))
	const data = report()
	expect(data.selection).toBe("blocked")
	expect(data.recommendation).toBe("revise")
	expect(markdown()).toMatch(/incomplete/u)
})

test("does not count invoked delivery as automatic selection", () => {
	const { addRouting, noLoad, save, report } = scenario
	addRouting()
	noLoad()
	const value = result("candidate")
	value.metrics.delivery = { via: "invoked", timing: "timely" }
	save(yesCandidate, { ...value, case: "yes" })
	const data = report()
	expect(data.routing.candidate?.recall.rate).toBeNull()
	expect(data.selection).toBe("incomplete")
	expect(data.recommendation).toBe("keep baseline")
})

test("blocks on invalid probes without counting a miss", () => {
	const { out, addRouting, noLoad, save, report } = scenario
	addRouting()
	noLoad()
	unlinkSync(join(out, yesBaseline))
	expect(report().selection).toBe("incomplete")
	for (const change of [
		{ models: [] },
		{ models: [model, "fallback"] },
		{ loads: null },
		{ target_touched: true },
		{ loads: [skill] },
		{ workers: { unobserved: true } },
	]) {
		const value = result("baseline")
		Object.assign(value.metrics, change)
		save(yesBaseline, { ...value, case: "yes" })
		const data = report()
		expect(data.selection).toBe("incomplete")
		expect(data.recommendation).toBe("keep baseline")
		expect(data.routing.baseline?.recall.rate).toBeNull()
	}
})
