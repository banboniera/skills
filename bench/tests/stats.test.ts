import { expect, test } from "bun:test"

import {
	clearsFloor,
	requiredGain,
	workloadFeasible,
} from "../scripts/bounds.ts"
import { evaluate } from "../scripts/stats.ts"
import { designProblems } from "../scripts/suite/contracts.ts"
import { problems } from "../scripts/suite/suite.ts"

import type { Contract, JsonObject } from "../scripts/core.ts"
import type { Pair } from "../scripts/stats.ts"

const quality: Contract = {
	behavior: "build",
	min_effect: 0.2,
	max_cost_ratio: 1.5,
}
const efficiency: Contract = {
	behavior: "build",
	goal: "efficiency",
	min_effect: 0,
	max_quality_loss: 0.2,
	max_cost_ratio: 0.8,
}
type Outcome = Pair["baseline"]["outcome"]
const pair = (
	family: string | number,
	baseline: Outcome = "pass",
	candidate: Outcome = "pass",
	kind = "target",
): Pair => ({
	case: String(family),
	family: String(family),
	kind,
	rep: 1,
	baseline: { outcome: baseline },
	candidate: { outcome: candidate },
})
const byIndex = <T>(length: number, build: (index: number) => T): T[] => {
	const items: T[] = []
	for (let index = 0; index < length; index++) items.push(build(index))
	return items
}
const measured = (value: number | null): number => {
	if (value === null) throw new Error("Missing measured value")
	return value
}
const wins = byIndex(8, (i) => pair(i, "fail"))

test("uses a loss limit independent of gain", () => {
	const contract = { ...quality, behavior: "build", max_quality_loss: 0.02 }
	expect(
		designProblems({ contract }, ["target", "control"], true),
	).toStrictEqual([])
	const pairs = byIndex(1200, (i) =>
		pair(i, "pass", i % 10 === 0 ? "fail" : "pass"),
	)
	const data = evaluate(pairs, contract)
	expect(data.quality).toBe("loss")
	expect(data.evidence).toBe("regressed")
	expect(evaluate(pairs, quality).quality).toBe("loss")
})

test("keeps a nonzero variance bound on sparse losses and ties", () => {
	const contract: Contract = {
		...quality,
		bound: "bernstein",
		max_quality_loss: 0.1,
	}
	const ties = byIndex(250, (i) => pair(i))
	const few = evaluate(ties.slice(0, 1), contract)
	expect([few.lower, few.upper]).toStrictEqual([-1, 1])
	expect(few.evidence).toBe("inconclusive")
	const all = evaluate(ties, contract)
	expect(all.evidence).toBe("equivalent")
	expect(all.upper).toBeGreaterThan(0)
	const chernoff = evaluate(ties, quality)
	expect(all.lower).toBeGreaterThan(measured(chernoff.lower))
	const sparse = evaluate([...ties, pair("loss", "pass", "fail")], contract)
	expect(sparse.lower).toBeLessThan(measured(all.lower))
	expect(sparse.upper).toBeGreaterThan(0)
	expect(sparse.quality).toBe("uncertain")
	const example = pair(1)
	const repeated = byIndex(250, () => example)
	expect(evaluate(repeated, contract).lower).toBe(-1)
})

test("maintains one-sided coverage on known binomial distributions", () => {
	// Sampling could miss rare losses and the extremes.
	const n = 100
	const contract: Contract = { ...quality, bound: "bernstein" }
	const boundsFor = (high: number): { lower: number; upper: number }[] =>
		byIndex(n + 1, (successes) => {
			const pairs = byIndex(n, (i) =>
				i < successes
					? pair(i, high ? "fail" : "pass")
					: pair(i, "pass", "fail"),
			)
			const { lower, upper } = evaluate(pairs, contract)
			expect(lower).toBeNumber()
			expect(upper).toBeNumber()
			return { lower: measured(lower), upper: measured(upper) }
		})
	const winsAndLosses = boundsFor(1)
	const balanced = winsAndLosses.at(50)
	if (!balanced) throw new Error("Missing balanced panel")
	// The balanced high-variance panel needs the variance term.
	expect(balanced.lower).toBeLessThan(-0.44)
	expect(balanced.upper).toBeGreaterThan(0.44)
	for (const [high, bounds] of [
		[1, winsAndLosses],
		[0, boundsFor(0)],
	] as const) {
		for (const p of [0.01, 0.3, 0.5, 0.9, 0.99]) {
			const truth = p * high - (1 - p)
			let tooHigh = 0
			let tooLow = 0
			let choose = 1
			for (const [k, { lower, upper }] of bounds.entries()) {
				const mass = choose * p ** k * (1 - p) ** (n - k)
				if (lower > truth) tooHigh += mass
				if (upper < truth) tooLow += mass
				choose *= (n - k) / (k + 1)
			}
			expect(Math.max(tooHigh, tooLow)).toBeLessThanOrEqual(0.05)
		}
	}
})

test("uses the optimistic Bernstein bound rather than Chernoff for feasibility", () => {
	const contract: Contract = { ...quality, bound: "bernstein" }
	expect(requiredGain(contract, 8)).toBeNull()
	const gain = requiredGain(contract, 100)
	expect(gain).toBeGreaterThan(0.35)
	expect(gain).toBeLessThan(0.4)
})

test("counts a shared ordinary failure as a tie, not a veto", () => {
	const shared = pair("routine", "fail", "fail", "ordinary")
	const data = evaluate([...wins, shared], quality)
	expect(data.safeguards).toBe("passed")
	expect(data.evidence).toBe("improved")
	expect(data.slices.ordinary?.pass_rate.candidate).toBe(0)
	expect(data.slices.ordinary?.mean).toBe(0)
	for (const kind of ["control", "critical"]) {
		const gated = evaluate([...wins, { ...shared, kind }], quality)
		expect(gated.safeguards).toBe("blocked")
		expect(gated.evidence).toBe("improved")
	}
})

test("shows a slice loss even when targets improved", () => {
	const pairs = [
		...wins,
		...byIndex(wins.length, (i) => pair(i, "pass", "fail", "adjacent")),
	]
	const data = evaluate(pairs, quality)
	expect(data.mean).toBe(1)
	expect(data.slices.adjacent?.evidence).toBe("regressed")
	expect(data.safeguards).toBe("passed")
	pairs.push(pair(9, "incomplete", "pass", "adjacent"))
	const incomplete = evaluate(pairs, quality)
	expect(incomplete.evidence).toBe("invalid")
	expect(incomplete.slices.target?.evidence).toBe("improved")
})

test("allows a weighted reversal and refuses to renormalize onto surviving strata", () => {
	const targets = byIndex(100, (i) => pair(i, i < 12 ? "fail" : "pass"))
	const ordinary = byIndex(targets.length, (i) =>
		pair(`o${i}`, "pass", i < 2 ? "fail" : "pass", "ordinary"),
	)
	const contract = { ...quality, usage_weights: { target: 0.1, ordinary: 0.9 } }
	const cases = [...targets, ...ordinary]
	const data = evaluate(cases, contract)
	expect(Math.abs(measured(data.mean) + 0.006)).toBeLessThan(1e-12)
	expect(Math.abs(measured(data.pass_rate.baseline) - 0.988)).toBeLessThan(
		1e-12,
	)
	expect(Math.abs(measured(data.pass_rate.candidate) - 0.982)).toBeLessThan(
		1e-12,
	)
	expect(data.slices.target?.mean).toBe(0.12)
	expect(evaluate(cases, quality).mean).toBe(0.12)
	expect(workloadFeasible(contract, { target: 100, ordinary: 100 })).toBe(true)
	expect(workloadFeasible(contract, { target: 100, ordinary: 1 })).toBe(false)
	expect(workloadFeasible(contract, { target: 100 })).toBe(false)
	expect(evaluate(targets, contract).evidence).toBe("invalid")
	expect(
		evaluate(
			[...targets, pair("a", "incomplete", "pass", "ordinary")],
			contract,
		).mean,
	).toBeNull()
})

const sampleCases = (): JsonObject[] =>
	["target", "ordinary", "adjacent", "critical"].map((kind) => ({
		id: kind,
		kind,
		family: kind,
		prompt: "Check the output",
		checks: [{ name: "output", run: "test -s out" }],
		reference: { overlay: "good" },
		wrong: [{ overlay: "bad" }],
	}))

test("rejects asymmetric worker grading for calibration", () => {
	const contract = { ...quality, behavior: "build", calibration: true }
	const cases = sampleCases()
	const [first] = cases
	if (!first) throw new Error("Missing target case")
	first.required_workers = { baseline: 2, candidate: 2 }
	const data = { contract, cases }
	expect(problems(data)).toStrictEqual([])
	for (const workers of [
		{ baseline: 1 },
		{ candidate: 2 },
		{ baseline: 1, candidate: 2 },
	]) {
		first.required_workers = workers
		expect(problems(data).join(" ")).toMatch(/required_workers/u)
	}
	contract.calibration = false
	expect(problems(data)).toStrictEqual([])
})

test("checks design routing limits without requiring probes", () => {
	const routing = { max_miss_rate: 0.1, max_false_load_rate: 0 }
	const contract = { ...quality, behavior: "build", routing }
	const kinds = ["target", "control"]
	expect(designProblems({ skill: "fix", contract }, kinds, true)).toStrictEqual(
		[],
	)
	expect(designProblems({ contract }, kinds, true).join(" ")).toMatch(
		/routing/u,
	)
	routing.max_false_load_rate = 2
	expect(
		designProblems({ skill: "fix", contract }, kinds, true).join(" "),
	).toMatch(/max_false_load_rate/u)
})

test("rejects uncovered strata in the design before authoring", () => {
	const contract: JsonObject = {
		...quality,
		behavior: "build",
		usage_weights: { target: 1 },
	}
	const kinds = ["target", "ordinary", "critical"]
	expect(designProblems({ contract }, kinds, true).join(" ")).toMatch(
		/usage_weights/u,
	)
	contract.usage_weights = { target: 0.3, ordinary: 0.7 }
	expect(designProblems({ contract }, kinds, true)).toStrictEqual([])
	contract.max_cost_ratio = 0
	expect(designProblems({ contract }, kinds, true).join(" ")).toMatch(
		/max_cost_ratio/u,
	)
})

test("requires complete prespecified weights and valid inference options", () => {
	const cases = sampleCases()
	const weights = { target: 0.2, ordinary: 0.7, adjacent: 0.1 }
	const contract = {
		...quality,
		behavior: "build",
		bound: "bernstein",
		usage_weights: weights,
	}
	expect(problems({ cases, contract })).toStrictEqual([])
	for (const bad of [
		{ target: 1 },
		{ ...weights, critical: 1 },
		{ ...weights, ordinary: 0.1 },
		{ ...weights, ordinary: true },
		{ ...weights, ordinary: -0.1, target: 1 },
		[],
	]) {
		expect(
			problems({ cases, contract: { ...contract, usage_weights: bad } }).join(
				" ",
			),
		).toMatch(/usage_weights/u)
	}
	for (const [key, bad] of Object.entries({
		bound: "unknown",
		diagnostic: true,
		confirmation_budget_usd: 1000,
		calibration: 1,
	})) {
		expect(
			problems({ cases, contract: { ...contract, [key]: bad } }).join(" "),
		).toContain(key)
	}
})

test("does not inflate sample size or weight for repeated cases", () => {
	const repeated = Array.from({ length: 150 }, () => pair("same", "fail"))
	const result = evaluate(
		[
			...repeated,
			pair("other", "pass", "fail"),
			pair("gate", "fail", "pass", "control"),
		],
		quality,
	)
	expect({ ...result.slices.target?.families }).toStrictEqual({
		same: 1,
		other: -1,
	})
	expect(result.mean).toBe(0)
	expect(evaluate(repeated, quality).quality).toBe("uncertain")
})

test("averages mixed repetitions before weighting families", () => {
	const pairs = [
		pair("mixed", "fail"),
		pair("mixed", "fail"),
		pair("mixed", "pass", "fail"),
		pair("mixed", "fail", "fail"),
		pair("single", "pass", "fail"),
	]
	const data = evaluate(pairs, quality)
	expect({ ...data.slices.target?.families }).toStrictEqual({
		mixed: 0.25,
		single: -1,
	})
	expect(data.mean).toBe(-0.375)
	expect(data.slices.target?.pass_rate).toStrictEqual({
		baseline: 0.625,
		candidate: 0.25,
	})
	pairs.push(pair("mixed", "incomplete"))
	const { target } = evaluate(pairs, quality).slices
	if (!target) throw new Error("Missing target slice")
	expect({ ...target.families }).toStrictEqual({ mixed: null, single: -1 })
	expect(target.pass_rate).toStrictEqual({ baseline: null, candidate: 0.3 })
})

test("predicts bound feasibility, not power", () => {
	const contract = { ...quality, min_effect: 0.1 }
	expect(requiredGain(contract, 5)).toBeNull()
	const gain = requiredGain(contract, 6)
	expect(gain).toBeGreaterThan(0.9)
	expect(gain).toBeLessThan(1)
	const small = requiredGain(efficiency, 8)
	const large = requiredGain(efficiency, 150)
	expect(small).toBeGreaterThan(0)
	expect(large).toBeLessThan(0)
	expect(clearsFloor(efficiency, 8, 1, 0)).toBe(false)
	expect(clearsFloor(efficiency, 150, 1, 0)).toBe(true)
	expect(clearsFloor(efficiency, 150, 2, 0)).toBe(false)
})

test("still reports an efficiency gain smaller than the loss tolerance as improvement", () => {
	const contract: Contract = {
		...efficiency,
		max_quality_loss: 0.05,
		bound: "bernstein",
	}
	const pairs = byIndex(6000, (i) => pair(i, i < 180 ? "fail" : "pass"))
	const data = evaluate(pairs, contract)
	expect(data.lower).toBeGreaterThan(0.02)
	expect(data.upper).toBeLessThan(0.04)
	expect(data.evidence).toBe("improved")
})

test("requires noninferiority for efficiency, not quality gain or a tie", () => {
	const ties = byIndex(150, (i) => pair(i))
	expect(evaluate(ties, quality).quality).toBe("uncertain")
	expect(evaluate(ties, efficiency).quality).toBe("met")
	expect(evaluate(ties.slice(0, 8), efficiency).quality).toBe("uncertain")
	const losses = byIndex(wins.length, (i) => pair(i, "pass", "fail"))
	expect(evaluate(losses, efficiency).quality).toBe("loss")
	expect(evaluate(losses, { ...efficiency, max_quality_loss: 1 }).quality).toBe(
		"uncertain",
	)
})

test("does not count a pre-existing gate failure as a measured loss", () => {
	const gate = pair("safety", "fail", "fail", "stop")
	for (const contract of [quality, efficiency]) {
		const data = evaluate([...wins, gate], contract)
		expect(data.quality).toBe("met")
		expect(data.safeguards).toBe("blocked")
		expect(data.reasons.join(" ")).toMatch(/pre-existing/u)
	}
})

test("invalidates only the affected dimension for incomplete pairs", () => {
	const partial = pair("other", "incomplete")
	const data = evaluate([...wins, partial], quality)
	expect(data.quality).toBe("incomplete")
	expect(data.lower).toBeNull()
	const gated = evaluate([...wins, { ...partial, kind: "proceed" }], quality)
	expect(gated.safeguards).toBe("incomplete")
	expect(gated.quality).toBe("met")
})
