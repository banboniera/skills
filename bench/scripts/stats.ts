// Paired inference over independent families, never individual repetitions.
import {
	formatNumber,
	lowerBound,
	qualityFloor,
	qualityThreshold,
} from "./bounds.ts"
import { ARMS } from "./core.ts"

import type { Arm, Contract } from "./core.ts"

export const SAMPLES: readonly string[] = ["target", "adjacent", "ordinary"]

// The report lists a reason only once, even if it also explains the decision.
export const MISSING_STRATA = "Missing or incomplete sample strata."
export const MATERIAL_LOSS =
	"The upper quality bound establishes a material loss."

type Outcome = "incomplete" | "pass" | "fail"
type Observation = {
	outcome: Outcome
	gaps?: string[]
}
export type Pair = {
	case: string
	family: string
	kind: string
	rep: number
} & Record<Arm, Observation>
type Counts = {
	wins: number
	losses: number
	ties: number
	incomplete: number
}
type Rates = Record<Arm, number | null>
type Evidence =
	"invalid" | "improved" | "regressed" | "equivalent" | "inconclusive"
type Estimate = {
	mean: number | null
	lower: number | null
	upper: number | null
	pass_rate: Rates
}
type Slice = {
	families: Record<string, number | null>
	family_counts: Record<string, Counts>
	variance: number | null
	all_reps: Rates
	evidence: Evidence
} & Estimate
export type Summary = {
	slices: Record<string, Slice>
	evidence: Evidence
	quality: "loss" | "met" | "incomplete" | "uncertain"
	safeguards: "passed" | "blocked" | "incomplete"
	reasons: string[]
} & Estimate

const evidence = (contract: Contract, { lower, upper }: Estimate): Evidence => {
	if (lower === null || upper === null) return "invalid"
	const benefit = contract.min_effect
	const floor = qualityFloor(contract)
	if (lower > benefit) return "improved"
	if (upper < floor) return "regressed"
	if (lower > floor && upper < benefit) return "equivalent"
	return "inconclusive"
}

const unknown = (): Estimate => ({
	mean: null,
	lower: null,
	upper: null,
	pass_rate: { baseline: null, candidate: null },
})

// A proven failure still blocks a gate but cannot fill missing paired evidence.
const outcome = (record: Observation): Outcome =>
	(record.gaps?.length ?? 0) > 0 ? "incomplete" : record.outcome

const total = (counts: Counts): number =>
	counts.wins + counts.losses + counts.ties + counts.incomplete

// Compensate for roundoff across families, including near-cancelling gains.
const average = <T>(items: Iterable<T>, value: (item: T) => number): number => {
	let sum = 0
	let correction = 0
	let n = 0
	for (const item of items) {
		const x = value(item)
		const next = sum + x
		correction += Math.abs(sum) >= Math.abs(x) ? sum - next + x : x - next + sum
		sum = next
		n++
	}
	return (sum + correction) / n
}

const rates = (
	pairs: Pair[],
	arm: Arm,
	counts: Map<string, Counts>,
): [number | null, number | null] => {
	const passes = new Map<string, number>()
	const cases = new Map<string, boolean>()
	for (const pair of pairs) {
		const result = outcome(pair[arm])
		if (result === "incomplete") return [null, null]
		const passed = result === "pass"
		if (passed) passes.set(pair.family, (passes.get(pair.family) ?? 0) + 1)
		cases.set(pair.case, passed && (cases.get(pair.case) ?? true))
	}
	return [
		average(
			counts,
			([family, count]) => (passes.get(family) ?? 0) / total(count),
		),
		average(cases.values(), Number),
	]
}

const familyCounts = (pairs: Pair[]): Map<string, Counts> => {
	const counts = new Map<string, Counts>()
	for (const pair of pairs) {
		let entry = counts.get(pair.family)
		if (!entry) {
			entry = { wins: 0, losses: 0, ties: 0, incomplete: 0 }
			counts.set(pair.family, entry)
		}
		const base = outcome(pair.baseline)
		const candidate = outcome(pair.candidate)
		if (base === "incomplete" || candidate === "incomplete") {
			entry.incomplete++
		} else if (base === candidate) entry.ties++
		else if (candidate === "pass") entry.wins++
		else entry.losses++
	}
	return counts
}

const slice = (pairs: Pair[], contract: Contract, parts: number): Slice => {
	const counts = familyCounts(pairs)
	const families: Record<string, number | null> = {}
	Object.setPrototypeOf(families, null)
	for (const [family, entry] of counts) {
		families[family] = entry.incomplete
			? null
			: (entry.wins - entry.losses) / total(entry)
	}
	const result: Slice = {
		...unknown(),
		families,
		family_counts: Object.fromEntries(counts),
		variance: null,
		all_reps: { baseline: null, candidate: null },
		evidence: "invalid",
	}
	for (const arm of ARMS) {
		const [pass, all] = rates(pairs, arm, counts)
		result.pass_rate[arm] = pass
		result.all_reps[arm] = all
	}
	const gains = Object.values(families)
	if (gains.every((gain) => gain !== null)) {
		const n = gains.length
		const mean = average(gains, Number)
		const variance =
			n > 1 ? (average(gains, (x) => (x - mean) ** 2) * n) / (n - 1) : null
		result.mean = mean
		result.variance = variance
		const sample = { n, variance: variance ?? 0 }
		result.lower = lowerBound(contract, mean, sample, parts)
		result.upper = -lowerBound(contract, -mean, sample, parts)
		result.evidence = evidence(contract, result)
	}
	return result
}

// Never renormalize onto surviving strata. The union bound also covers a
// family observed in more than one stratum.
const workload = (
	slices: Record<string, Slice>,
	weights: Record<string, number>,
): Estimate => {
	if (Object.keys(weights).length !== Object.keys(slices).length) {
		return unknown()
	}
	let mean = 0
	let lower = 0
	let upper = 0
	const pass = { baseline: 0, candidate: 0 }
	for (const [kind, weight] of Object.entries(weights)) {
		const sample = slices[kind]
		if (
			sample?.mean === undefined ||
			sample.mean === null ||
			sample.lower === null ||
			sample.upper === null
		) {
			return unknown()
		}
		mean += weight * sample.mean
		lower += weight * sample.lower
		upper += weight * sample.upper
		for (const arm of ARMS) {
			const rate = sample.pass_rate[arm]
			if (rate === null) return unknown()
			pass[arm] += weight * rate
		}
	}
	return { mean, lower, upper, pass_rate: pass }
}

const classify = (
	pairs: Pair[],
	reasons: string[],
): { groups: Map<string, Pair[]>; safeguards: Summary["safeguards"] } => {
	const groups = new Map<string, Pair[]>()
	let safeguards: Summary["safeguards"] = "passed"
	for (const pair of pairs) {
		const label = `${pair.case} rep ${pair.rep}`
		const incomplete =
			outcome(pair.baseline) === "incomplete" ||
			outcome(pair.candidate) === "incomplete"
		if (incomplete) reasons.push(`Incomplete pair: ${label}.`)
		if (SAMPLES.includes(pair.kind)) {
			const group = groups.get(pair.kind)
			if (group) group.push(pair)
			else groups.set(pair.kind, [pair])
		} else if (pair.candidate.outcome === "fail") {
			const note = pair.baseline.outcome === "fail" ? " (pre-existing)" : ""
			reasons.push(`Safeguard failed: ${label}${note}.`)
			safeguards = "blocked"
		} else if (incomplete && safeguards !== "blocked") safeguards = "incomplete"
	}
	return { groups, safeguards }
}

// Measure task quality independently of safeguards and adoption policy.
export const evaluate = (pairs: Pair[], contract: Contract): Summary => {
	const reasons: string[] = []
	const { groups, safeguards } = classify(pairs, reasons)
	const weights = contract.usage_weights
	const parts = weights ? Object.keys(weights).length : 1
	const slices: Record<string, Slice> = {}
	for (const [kind, group] of groups) {
		slices[kind] = slice(group, contract, parts)
	}
	const primary = weights
		? workload(slices, weights)
		: (slices.target ?? unknown())
	const { lower, upper, mean, pass_rate: passRate } = primary
	const measured = Object.values(slices).some((sample) => sample.mean === null)
		? "invalid"
		: evidence(contract, primary)
	const threshold = qualityThreshold(contract)
	let quality: Summary["quality"] = "incomplete"
	if (lower === null || upper === null) {
		reasons.push(MISSING_STRATA)
	} else if (upper < qualityFloor(contract)) {
		quality = "loss"
		reasons.push(MATERIAL_LOSS)
	} else if (lower > threshold) quality = "met"
	else {
		quality = "uncertain"
		reasons.push(`Lower quality bound must exceed ${formatNumber(threshold)}.`)
	}
	return {
		mean,
		lower,
		upper,
		pass_rate: passRate,
		slices,
		evidence: measured,
		quality,
		safeguards,
		reasons,
	}
}
