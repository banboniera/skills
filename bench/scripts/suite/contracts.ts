import { isRecord } from "@oh-my-pi/pi-utils/type-guards"

import { SAMPLES } from "../stats.ts"
import { Fields, kinds, positive, rate, text } from "./fields.ts"
import { routingContractProblems } from "./routing.ts"

import type { JsonObject } from "../core.ts"

const tolerance = 1e-12
const normalized = (
	samples: string[],
	weights: Record<string, number>,
): boolean => {
	let sum = 0
	for (const sample of samples) {
		const weight = weights[sample]
		if (weight === undefined || weight > 1) return false
		sum += weight
	}
	return Math.abs(sum - 1) <= tolerance
}

const inference = (
	fields: Fields,
	samples: string[],
	confirm: boolean,
): void => {
	const { data, errors } = fields
	fields.optional("calibration", (on) => typeof on === "boolean", "a boolean")
	fields.optional(
		"diagnostic",
		(mode) => mode === "forced" || mode === "disabled",
		"forced or disabled",
	)
	fields.optional(
		"bound",
		(bound) => bound === "chernoff" || bound === "bernstein",
		"chernoff or bernstein",
	)
	if ("confirmation_budget_usd" in data) {
		errors.push("remove contract.confirmation_budget_usd; sizing was retired")
	}
	const calibration = Boolean(data.calibration)
	const diagnostic = Boolean(data.diagnostic)
	if (calibration || diagnostic) {
		if (confirm || "pilot" in data) {
			errors.push("calibration and diagnostic runs cannot confirm or pilot")
		}
		if (calibration && diagnostic) {
			errors.push("choose calibration or diagnostic, not both")
		}
	}
	const coversSamples = (values: unknown): values is Record<string, number> =>
		isRecord(values) &&
		Object.keys(values).length === samples.length &&
		samples.every((key) => positive(values[key]))
	fields.optional(
		"group_cost_limits",
		coversSamples,
		"positive cost ratios for exactly the sampled strata",
	)
	if ("usage_weights" in data) {
		const weights = data.usage_weights
		if (!(coversSamples(weights) && normalized(samples, weights))) {
			errors.push(
				"contract.usage_weights must cover exactly the sampled strata with positive weights summing to one",
			)
		}
	}
}

const quality = (fields: Fields): void => {
	const contract = fields.data
	fields.check("min_effect", rate, "a number from 0 to 1")
	fields.check("max_cost_ratio", positive, "a positive number")
	fields.optional(
		"goal",
		(goal) => goal === "quality" || goal === "efficiency",
		"quality or efficiency",
	)
	if (contract.goal === "efficiency") {
		fields.check(
			"max_cost_ratio",
			(ratio) => typeof ratio === "number" && ratio < 1,
			"below 1 for efficiency",
		)
		fields.check("min_effect", (effect) => effect === 0, "zero for efficiency")
	}
	if (contract.goal === "efficiency" || "max_quality_loss" in contract) {
		fields.check(
			"max_quality_loss",
			(loss) => positive(loss) && loss <= 1,
			"a number in (0, 1]",
		)
	}
}

const contractProblems = (
	contract: unknown,
	selected: Set<string>,
	confirm: boolean,
): string[] => {
	if (!isRecord(contract)) return ["contract must be an object"]
	const errors: string[] = []
	const extra = [...selected].filter((kind) => !kinds.includes(kind))
	if (extra.length > 0) {
		extra.sort()
		errors.push(`unknown case kinds: ${JSON.stringify(extra)}`)
	}
	const fields = new Fields(errors, contract, "contract.")
	inference(
		fields,
		SAMPLES.filter((kind) => selected.has(kind)),
		confirm,
	)
	fields.optional("pilot", text, "a rollback condition")
	if (confirm && "pilot" in contract) {
		errors.push("pilot is only for development")
	}
	fields.check("behavior", text, "a nonempty string")
	fields.optional(
		"cost_metric",
		(metric) => metric === "usd" || metric === "tokens" || metric === "seconds",
		"usd, tokens or seconds",
	)
	quality(fields)
	return errors
}

const isSelection = (planned: Iterable<string>): planned is Set<string> =>
	planned instanceof Set

export const designProblems = (
	data: JsonObject,
	planned: Iterable<string>,
	confirm: boolean,
): string[] => {
	const errors: string[] = []
	const selected = isSelection(planned) ? planned : new Set(planned)
	new Fields(errors, data).optional(
		"skill",
		(name) => text(name) && /^[a-z0-9][a-z0-9-]*$/u.test(name),
		"a skill name",
	)
	if (!selected.has("target")) {
		errors.push("suite needs at least one target case")
	}
	if (!selected.has("ordinary") && !selected.has("control")) {
		errors.push("suite needs at least one control or ordinary case")
	}
	errors.push(...contractProblems(data.contract, selected, confirm))
	if (isRecord(data.contract)) {
		errors.push(...routingContractProblems(data.skill, data.contract))
	}
	return errors
}
