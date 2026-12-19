import { EVIDENCE, valid } from "./schema.ts"

import type { Evidence } from "./schema.ts"

export type Verdict = "supported" | "contradicted" | "set aside"
export type Rating = {
	outcome: "pass" | "fail"
	claims: string[]
}
export type Assessment = {
	verdict: Verdict
	reason: string
	evidence: string[]
}
export type AssessmentOptions = { evidence?: readonly string[] }
export const validateEvidence = (item: unknown): Evidence => {
	if (!valid(item, EVIDENCE)) {
		throw new TypeError(`Expected evidence: ${EVIDENCE.required.join(", ")}`)
	}
	return item
}

const MAX_ASSESS_ARGS = 4

export const evidenceIds = (
	cid: string,
	options: unknown,
	count: number,
	verdict: string,
): string[] => {
	const usage = `${cid}: pass evidence IDs in an options object, e.g. {evidence: ["E1"]}`
	if (
		count > MAX_ASSESS_ARGS ||
		typeof options !== "object" ||
		options === null ||
		Array.isArray(options) ||
		Object.keys(options).some((key) => key !== "evidence")
	) {
		throw new TypeError(usage)
	}
	const value: unknown = "evidence" in options ? options.evidence : undefined
	const evidence = value === undefined ? [] : value
	if (
		!Array.isArray(evidence) ||
		!evidence.every((id: unknown): id is string => typeof id === "string")
	) {
		throw new TypeError(usage)
	}
	if (verdict === "set aside") {
		if (evidence.length > 0) {
			throw new Error(`${cid}: set aside without evidence`)
		}
	} else if (verdict === "supported" || verdict === "contradicted") {
		if (evidence.length === 0) throw new Error(usage)
	} else throw new Error(`${cid}: use supported, contradicted or set aside`)
	return [...evidence]
}

export const validOutcome = (outcome: string): boolean =>
	outcome === "pass" || outcome === "fail"
