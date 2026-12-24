import { isRecord } from "@oh-my-pi/pi-utils/type-guards"

import { formatNumber } from "../bounds.ts"
import { ARMS } from "../core.ts"
import { Money } from "../spend/money.ts"
import { SAMPLES } from "../stats.ts"
import { costMetric, COUNTERS } from "./report-data.ts"

import type { Arm, Contract } from "../core.ts"
import type {
	CostGroup,
	Measurements,
	Metric,
	Metrics,
	Resources,
	Result,
	TaskPair,
} from "./report-data.ts"

const guardDigits = 350
const sum = (values: Iterable<number | null | undefined>): number | null => {
	let total = 0
	for (const value of values) {
		if (typeof value !== "number" || value < 0 || !Number.isFinite(value)) {
			return null
		}
		total += value
	}
	return total
}

export const resources = (result: Result, metrics: Metrics): Resources => {
	// The gateway settles actual spend. Journal price estimates are not a substitute.
	const { tokens } = metrics
	const calls = isRecord(metrics.tool_calls) ? metrics.tool_calls : null
	return {
		cost: result.cost ?? null,
		seconds: result.seconds ?? null,
		tokens: sum([
			tokens?.input,
			tokens?.output,
			tokens?.cacheRead,
			tokens?.cacheWrite,
		]),
		cache_read: tokens?.cacheRead ?? null,
		cache_write: tokens?.cacheWrite ?? null,
		tool_calls: calls ? sum(Object.values(calls)) : null,
		tool_errors: metrics.tool_errors ?? null,
		asks: calls ? (calls.ask ?? 0) : null,
	}
}

const totals = (pairs: TaskPair[], arm: Arm): Resources => {
	const result: Resources = {
		cost: null,
		seconds: null,
		tokens: null,
		cache_read: null,
		cache_write: null,
		tool_calls: null,
		tool_errors: null,
		asks: null,
	}
	if (pairs.length === 0) return result
	for (const key of COUNTERS) {
		result[key] = sum(pairs.values().map((pair) => pair[arm][key]))
	}
	let cost = Money.zero
	for (const pair of pairs) {
		const value = pair[arm].cost
		if (value === null) return result
		cost = cost.add(Money.parse(value))
	}
	result.cost = cost.toString()
	return result
}

const ratio = (base: Money, candidate: Money): number | null => {
	if (!base.compare(Money.zero)) return null
	// Convert to binary only after division. Keep guard digits even for subnormals.
	return Number(
		`${candidate.shift(guardDigits).floorDiv(base)}e-${guardDigits}`,
	)
}

const rawCosts = (pairs: TaskPair[], key: Metric): CostGroup => {
	const baseline = totals(pairs, "baseline")
	const candidate = totals(pairs, "candidate")
	return {
		resources: { baseline, candidate },
		cost_ratio:
			baseline[key] === null || candidate[key] === null
				? null
				: ratio(Money.parse(baseline[key]), Money.parse(candidate[key])),
	}
}

type Family = {
	count: number
	baseline: Money
	candidate: Money
}
const familyTotals = (
	pairs: TaskPair[],
	key: Metric,
	weights: Record<string, number>,
): Map<string, Map<string, Family>> | null => {
	const groups = new Map<string, Map<string, Family>>()
	for (const kind of Object.keys(weights)) groups.set(kind, new Map())
	for (const pair of pairs) {
		if (!SAMPLES.includes(pair.kind)) continue
		const families = groups.get(pair.kind)
		if (!families) return null
		let family = families.get(pair.family)
		if (!family) {
			family = { count: 0, baseline: Money.zero, candidate: Money.zero }
			families.set(pair.family, family)
		}
		for (const arm of ARMS) {
			const value = pair[arm][key]
			if (value === null) return null
			family[arm] = family[arm].add(Money.parse(value))
		}
		family.count++
	}
	return groups
}
const workloadRatio = (
	pairs: TaskPair[],
	key: Metric,
	weights: Record<string, number>,
): number | null => {
	const groups = familyTotals(pairs, key, weights)
	if (!groups) return null
	const weighted = { baseline: Money.zero, candidate: Money.zero }
	const scale = Money.parse("1e40")
	for (const [kind, families] of groups) {
		if (families.size === 0) return null
		// Weight family means, not runs. The shared fixed-point scale cancels
		// in the ratio and preserves precision for even the smallest USD inputs.
		const weight = Money.parse(weights[kind])
		const multipliers = new Map<number, Money>()
		for (const family of families.values()) {
			let multiplier = multipliers.get(family.count)
			if (!multiplier) {
				const divisor = Money.parse(families.size * family.count)
				const factor = String(scale.floorDiv(divisor))
				multiplier = weight.mul(Money.parse(factor))
				multipliers.set(family.count, multiplier)
			}
			for (const arm of ARMS) {
				weighted[arm] = weighted[arm].add(family[arm].mul(multiplier))
			}
		}
	}
	return ratio(weighted.baseline, weighted.candidate)
}

type Costs = Pick<
	Measurements,
	"resources" | "cost_ratio" | "group_costs" | "cost"
> & { issue: string }
export const costs = (
	pairs: TaskPair[],
	contract: Contract,
	reasons: string[],
): Costs => {
	const metric = costMetric(contract)
	const key: Metric = metric === "usd" ? "cost" : metric
	const overall = rawCosts(pairs, key)
	const costRatio = contract.usage_weights
		? workloadRatio(pairs, key, contract.usage_weights)
		: overall.cost_ratio
	const limits = contract.group_cost_limits ?? {}
	const groups: Record<string, CostGroup> = {}
	const checks: [string, number | null, number][] = [
		["Overall", costRatio, contract.max_cost_ratio],
	]
	for (const kind of SAMPLES) {
		const sample = pairs.filter((pair) => pair.kind === kind)
		if (sample.length === 0) continue
		const group =
			sample.length === pairs.length ? overall : rawCosts(sample, key)
		groups[kind] = group
		const limit = limits[kind]
		if (limit !== undefined) checks.push([kind, group.cost_ratio, limit])
	}
	let cost: Measurements["cost"] = "met"
	let issue = ""
	for (const [label, measured, limit] of checks) {
		if (measured === null) {
			const reason = `${label}: cannot establish a cost ratio.`
			reasons.push(reason)
			if (cost === "met") {
				cost = "unknown"
				issue = reason
			}
		} else if (measured > limit) {
			issue = `${label}: cost ratio ${formatNumber(measured)} exceeds ${formatNumber(limit)}.`
			reasons.push(issue)
			cost = "exceeded"
		}
	}
	return {
		resources: overall.resources,
		cost_ratio: costRatio,
		group_costs: groups,
		cost,
		issue,
	}
}
