import { isRecord } from "@oh-my-pi/pi-utils/type-guards"

import {
	Fields,
	objects,
	rate,
	rejectUnknown,
	suitePath,
	text,
} from "./fields.ts"

import type { JsonObject } from "../core.ts"

const probeFields = new Set([
	"id",
	"query",
	"should_load",
	"fixture",
	"source",
	"origin",
	"author",
])
/**
 * Source of a `u`-mode pattern that matches a skill name as a whole word.
 * Probe validation and judge blinding must recognize the same mentions.
 */
export const wholeName = (name: string): string =>
	`(?<![\\p{L}\\p{N}_-])${RegExp.escape(name)}(?![\\p{L}\\p{N}_-])`

export const routingContractProblems = (
	skill: unknown,
	contract: JsonObject,
): string[] => {
	const errors: string[] = []
	const { routing } = contract
	if (!text(skill)) {
		if ("routing" in contract) errors.push("routing requires a skill name")
	} else if (isRecord(routing)) {
		const limits = new Fields(errors, routing, "contract.routing.")
		for (const key of ["max_miss_rate", "max_false_load_rate"]) {
			limits.check(key, rate, "a rate in [0, 1]")
		}
	} else if (routing !== "manual" && routing !== "removal") {
		errors.push("contract.routing must be manual, removal or rate limits")
	}
	return errors
}

const validateProbes = (
	errors: string[],
	queries: unknown,
	name: string | null,
): void => {
	const named = name ? new RegExp(name, "iu") : null
	const expected = new Set<boolean>()
	const ids = new Set<string>()
	for (const [label, query] of objects(errors, queries, "routing")) {
		const fields = new Fields(errors, query, `${label}.`)
		fields.identity(ids)
		fields.check("query", text, "a nonempty string")
		fields.optional("fixture", suitePath, "a suite-relative path")
		if (typeof query.should_load === "boolean") {
			expected.add(query.should_load)
		} else errors.push(`${label}.should_load must be a boolean`)
		rejectUnknown(
			errors,
			Object.keys(query),
			probeFields,
			`${label}: unknown routing probe fields:`,
		)
		if (named && text(query.query) && named.test(query.query)) {
			errors.push(`${label}: keep the target skill unnamed in routing probes`)
		}
	}
	if (expected.size !== 2) {
		errors.push("routing needs positives and near misses")
	}
}

export const probeProblems = (
	skill: unknown,
	contract: JsonObject,
	cases: JsonObject[],
	queries: unknown,
): string[] => {
	const errors: string[] = []
	const { routing } = contract
	const hasProbes = !Array.isArray(queries) || queries.length > 0
	const name = text(skill) ? wholeName(skill) : null
	if (hasProbes || isRecord(routing)) validateProbes(errors, queries, name)
	if (!name) {
		if (hasProbes && !("routing" in contract)) {
			errors.push("routing requires a skill name")
		}
	} else if ((routing === "manual" || routing === "removal") && hasProbes) {
		errors.push("manual use and removal cannot include routing probes")
	} else if (routing === "manual" && typeof skill === "string") {
		const request = new RegExp(`(?:skill://|/skill:)${name}`, "u")
		if (
			cases.some(
				(item) =>
					item.kind === "target" &&
					!(text(item.prompt) && request.test(item.prompt)),
			)
		) {
			errors.push(`manual targets must explicitly request skill://${skill}`)
		}
	}
	return errors
}

/** Apply the same selection requirements before launch and offline scoring. */
export const routingProblems = (
	skill: string | null | undefined,
	contract: JsonObject,
	cases: JsonObject[],
	queries: JsonObject[],
): string[] => [
	...routingContractProblems(skill, contract),
	...probeProblems(skill, contract, cases, queries),
]
