import type { Contract } from "./core.ts"

const inverseAlpha = 20
const mantissaBits = 53
const rangeCorrection = 14
const correctionDivisor = 3
const digits = 6
const decimalBase = 10
const exponentialThreshold = 0.0001

// Scale the family delta to [0,1] and invert n * KL(observed || bound) = log(1/alpha).
const chernoff = (mean: number, n: number, parts: number): number => {
	const observed = (mean + 1) / 2
	let low = 0
	let high = observed
	const limit = Math.log(inverseAlpha * parts) / n
	for (let i = 0; i < mantissaBits; i++) {
		const mid = (low + high) / 2
		if (mid === low || mid === high) break
		let distance = observed * Math.log(observed / mid)
		if (observed < 1) {
			distance += (1 - observed) * Math.log((1 - observed) / (1 - mid))
		}
		if (distance >= limit) low = mid
		else high = mid
	}
	return 2 * low - 1
}

// One-sided 95% bound, Bonferroni across the weighted strata.
export const lowerBound = (
	contract: Contract,
	mean: number,
	sample: number | { n: number; variance: number },
	parts = 1,
): number => {
	const n = typeof sample === "number" ? sample : sample.n
	if ((contract.bound ?? "chernoff") === "chernoff") {
		return chernoff(mean, n, parts)
	}
	if (n <= 1) return -1
	// Maurer & Pontil (2009), theorem 11 rescaled to [-1,1]. Keep the range
	// correction even when all observed outcomes are identical.
	const log = Math.log(2 * inverseAlpha * parts)
	const variance = typeof sample === "number" ? 0 : sample.variance
	const radius =
		Math.sqrt((2 * variance * log) / n) +
		(rangeCorrection * log) / (correctionDivisor * (n - 1))
	return Math.max(-1, mean - radius)
}

export const qualityFloor = (contract: Contract): number =>
	-(contract.max_quality_loss ?? 0)

export const qualityThreshold = (contract: Contract): number =>
	contract.goal === "efficiency" ? qualityFloor(contract) : contract.min_effect

// Smallest possible observed mean at zero variance, not a power estimate.
export const requiredGain = (
	contract: Contract,
	families: number,
): number | null => {
	const threshold = qualityThreshold(contract)
	if (lowerBound(contract, 1, families) <= threshold) return null
	let low = threshold
	let high = 1
	for (let i = 0; i < mantissaBits; i++) {
		const mid = (low + high) / 2
		if (lowerBound(contract, mid, families) > threshold) high = mid
		else low = mid
	}
	return high
}

export const clearsFloor = (
	contract: Contract,
	count: number,
	parts: number,
	mean: number,
): boolean => lowerBound(contract, mean, count, parts) > qualityFloor(contract)

export const workloadFeasible = (
	contract: Contract,
	counts: Record<string, number>,
): boolean => {
	const weights = contract.usage_weights
	if (!weights) return false
	const parts = Object.keys(weights).length
	let lower = 0
	for (const [kind, weight] of Object.entries(weights)) {
		const count = counts[kind]
		if (count === undefined || !count) return false
		lower += weight * lowerBound(contract, 1, count, parts)
	}
	return lower > qualityThreshold(contract)
}

export const formatNumber = (value: number, precision = digits): string => {
	const rounded = Number(value.toPrecision(precision))
	if (
		Math.abs(rounded) >= decimalBase ** precision ||
		(rounded !== 0 && Math.abs(rounded) < exponentialThreshold)
	) {
		return rounded.toExponential().replace(/(?<=e[+-])\d$/u, "0$&")
	}
	return String(rounded)
}
