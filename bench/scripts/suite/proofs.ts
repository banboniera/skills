import { isRecord } from "@oh-my-pi/pi-utils/type-guards"

import { Fields, names, objects, suitePath, text } from "./fields.ts"
import { Script } from "./interaction.ts"

import type { JsonObject } from "../core.ts"

const requestEvidence = (
	fields: Fields,
	checks: Set<string>,
	answers: Set<string>,
): void => {
	const { data, errors, prefix } = fields
	if (!("request_evidence" in data)) return
	const reasons = data.request_evidence
	const label = `${prefix}request_evidence`
	if (!isRecord(reasons)) {
		errors.push(`${label} must map criteria to user requirements`)
		return
	}
	const criteria = new Set([...checks, ...answers])
	for (const name of [...criteria].sort()) {
		if (!text(reasons[name])) {
			errors.push(`${label}: missing justification for ${JSON.stringify(name)}`)
		}
	}
	const extra = Object.keys(reasons).filter((key) => !criteria.has(key))
	if (extra.length > 0) {
		extra.sort()
		errors.push(`${label}: unknown criteria ${JSON.stringify(extra)}`)
	}
}

const failures = (
	fields: Fields,
	key: string,
	criteria: Set<string>,
): Set<string> => {
	if (!(key in fields.data)) return criteria
	const label = fields.prefix + key
	const rejected = names(fields.errors, fields.texts(key), label)
	const extra = [...rejected].filter((name) => !criteria.has(name))
	if (extra.length > 0) {
		extra.sort()
		fields.errors.push(`${label}: unknown criteria ${JSON.stringify(extra)}`)
	}
	return rejected
}

const proofBranch = (fields: Fields, rules: JsonObject[]): string => {
	const { data, errors, prefix } = fields
	if (!("delivered" in data)) return "[]"
	if (!Array.isArray(data.delivered)) {
		errors.push(`${prefix}delivered must be a list of 1-based rule indices`)
		return "[]"
	}
	const script = new Script(rules)
	for (const index of data.delivered) {
		if (!script.canReply(index)) {
			errors.push(
				`${prefix}delivered: unavailable rule ${JSON.stringify(index)}`,
			)
			return "[]"
		}
		script.reply(index)
	}
	return `[${data.delivered.join(", ")}]`
}

/** Reference and valid alternatives in a validated case, in author order. */
export const positiveProofs = function* (
	item: JsonObject,
): Generator<[string, JsonObject]> {
	const { reference, alternatives } = item
	if (!isRecord(reference)) throw new TypeError("expected a reference proof")
	yield ["reference", reference]
	if (Array.isArray(alternatives)) {
		for (const [i, proof] of alternatives.entries()) {
			if (!isRecord(proof)) throw new TypeError("expected an alternative proof")
			yield [`alternative ${i + 1}`, proof]
		}
	}
}

type Criteria = {
	checks: Set<string>
	answers: Set<string>
	rules: JsonObject[]
}
const artifact = (
	errors: string[],
	label: string,
	item: JsonObject,
	answers: Set<string>,
): Fields => {
	const proof = new Fields(errors, item, `${label}.`)
	for (const key of ["overlay", "session"]) {
		proof.optional(
			key,
			(path) => path === null || suitePath(path),
			"a suite-relative path or null",
		)
	}
	if (answers.size > 0) {
		proof.check("answer", (answer) => typeof answer === "string", "a string")
	} else {
		proof.optional(
			"answer",
			(answer) => answer === null || typeof answer === "string",
			"a string or null",
		)
	}
	return proof
}

const positiveBranches = (
	fields: Fields,
	{ checks, answers, rules }: Criteria,
): Set<string> => {
	const { errors, prefix, data } = fields
	const { unchanged = false, alternatives = [] } = data
	const positives = new Set<string>()
	const positiveProof = (label: string, item: unknown): void => {
		if (!isRecord(item)) {
			errors.push(`${label} must be an object`)
			return
		}
		const proof = artifact(errors, label, item, answers)
		for (const key of ["fails", "fails_expectations"]) {
			if (key in item) {
				errors.push(`${label}.${key} is only valid on wrong proofs`)
			}
		}
		const changesFiles = Boolean(unchanged) && Boolean(item.overlay)
		if (changesFiles) {
			errors.push(`${label}.overlay is incompatible with unchanged`)
		}
		if (
			answers.size > 0 &&
			typeof item.answer === "string" &&
			!item.answer.trim()
		) {
			errors.push(`${label}.answer cannot be empty on a positive proof`)
		}
		positives.add(proofBranch(proof, rules))
	}
	if (checks.size > 0 || answers.size > 0 || "reference" in data) {
		positiveProof(`${prefix}reference`, data.reference)
	}
	for (const [label, item] of objects(
		errors,
		alternatives,
		`${prefix}alternatives`,
	)) {
		positiveProof(label, item)
	}

	return positives
}
const coverage = (
	fields: Fields,
	answers: Set<string>,
	positives: Set<string>,
	negatives: Map<string, Set<string>>,
): void => {
	const { errors, prefix } = fields
	if (answers.size === 0) return
	for (const branch of negatives.keys()) {
		if (!positives.has(branch)) {
			errors.push(`${prefix}no positive proof for delivered ${branch}`)
		}
	}
	for (const branch of positives) {
		const covered = negatives.get(branch)
		const missing = [...answers].filter((name) => !covered?.has(name))
		if (missing.length > 0) {
			missing.sort()
			errors.push(
				`${prefix}wrong: no negative proof for ${JSON.stringify(missing)} with delivered ${branch}`,
			)
		}
	}
}

export const proofs = (fields: Fields, criteria: Criteria): void => {
	const { checks, answers, rules } = criteria
	const { errors, prefix, data } = fields
	const { unchanged = false, wrong } = data
	requestEvidence(fields, checks, answers)
	if (
		typeof unchanged !== "boolean" ||
		(unchanged && !(answers.size > 0 && checks.size > 0))
	) {
		errors.push(
			`${prefix}unchanged must be boolean and requires checks and expectations when true`,
		)
	}
	const positives = positiveBranches(fields, criteria)
	if (!(checks.size > 0 || answers.size > 0 || "wrong" in data)) return
	if (Array.isArray(wrong) && wrong.length === 0) {
		errors.push(
			`${prefix}wrong must include at least one plausible wrong result`,
		)
	}
	const negatives = new Map<string, Set<string>>()
	for (const [label, item] of objects(errors, wrong, `${prefix}wrong`)) {
		const proof = artifact(errors, label, item, answers)
		const failed = failures(proof, "fails", checks)
		const rejected = failures(proof, "fails_expectations", answers)
		const branch = proofBranch(proof, rules)
		// Checks-only suites may use [] for an unnamed scripted rejection.
		if (answers.size === 0) continue
		if (failed.size === 0 && rejected.size === 0) {
			errors.push(`${label}: wrong result identifies no failure`)
		}
		const covered = negatives.get(branch) ?? new Set<string>()
		for (const name of rejected) covered.add(name)
		negatives.set(branch, covered)
	}
	coverage(fields, answers, positives, negatives)
}
