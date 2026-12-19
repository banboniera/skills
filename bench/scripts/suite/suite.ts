import { isRecord } from "@oh-my-pi/pi-utils/type-guards"

import { ARMS, readJson } from "../core.ts"
import { designProblems } from "./contracts.ts"
import {
	Fields,
	kinds,
	names,
	objects,
	positive,
	suitePath,
	text,
} from "./fields.ts"
import { problems as interactionProblems } from "./interaction.ts"
import { proofs } from "./proofs.ts"
import { probeProblems } from "./routing.ts"

import type { Arm, Contract, JsonObject } from "../core.ts"

export { designProblems } from "./contracts.ts"
export { positiveProofs } from "./proofs.ts"
export { routingProblems } from "./routing.ts"
export { treeDigest, developmentDigest } from "./tree.ts"

export type SuiteItem = {
	id: string
	author?: { agent: string; model: string }
} & JsonObject

export type SuiteCase = {
	kind: string
	family: string
	prompt: string
	checks?: JsonObject[]
	required_workers?: Partial<Record<Arm, number>>
} & SuiteItem

export type SuiteProbe = {
	query: string
	should_load: boolean
} & SuiteItem

export type Suite = {
	cases: SuiteCase[]
	contract: Contract
	confirm?: boolean
	skill?: string
	routing?: SuiteProbe[]
} & JsonObject

const suiteFields = new Set([
	"skill",
	"contract",
	"cases",
	"routing",
	"confirm",
])

const compile = (match: string): RegExp =>
	// eslint-disable-next-line require-unicode-regexp -- suite authors' patterns keep non-Unicode RegExp semantics
	new RegExp(match)

const decision = (fields: Fields): void => {
	const { data, errors, prefix } = fields
	if (!("decision" in data)) return
	if (!isRecord(data.decision)) {
		errors.push(`${prefix}decision must be an object`)
		return
	}
	new Fields(errors, data.decision, `${prefix}decision.`).texts("tools")
	const { match } = data.decision
	if (match === null || match === undefined) return
	if (!text(match)) {
		errors.push(`${prefix}decision.match must be a regular expression or null`)
		return
	}
	try {
		compile(match)
	} catch (error) {
		if (!Error.isError(error)) throw error
		errors.push(
			`${prefix}decision.match is not a valid regular expression: ${error.toString()}`,
		)
	}
}

const workerCounts = (value: unknown): boolean => {
	if (!isRecord(value)) return false
	const keys = Object.keys(value)
	return (
		keys.length > 0 &&
		keys.every(
			(arm) =>
				ARMS.some((key) => key === arm) &&
				positive(value[arm]) &&
				Number.isSafeInteger(value[arm]),
		)
	)
}

const incident = (fields: Fields): void => {
	const { data: item, errors, prefix } = fields
	if ("incident" in item) {
		if (isRecord(item.incident)) {
			const context = new Fields(errors, item.incident, `${prefix}incident.`)
			for (const key of ["conditions", "observed", "signal", "exception"]) {
				context.check(key, text, "a nonempty string")
			}
			context.optional("intervention", text, "a nonempty string")
		} else errors.push(`${prefix}incident must be an object`)
		if (!text(item.origin)) {
			errors.push(`${prefix}incident requires origin and author provenance`)
		}
	}
}
const criteria = (fields: Fields, label: string): void => {
	const { data: item, errors, prefix } = fields
	const answers = names(
		errors,
		fields.texts("expectations"),
		`${prefix}expectations`,
	)
	let rules: JsonObject[] = []
	if ("interaction" in item) {
		const issues = interactionProblems(item.interaction, `${prefix}interaction`)
		if (issues.length > 0) errors.push(...issues)
		else if (
			Array.isArray(item.interaction) &&
			item.interaction.every((rule) => isRecord(rule))
		) {
			rules = item.interaction
		}
	}
	decision(fields)
	const { checks = [] } = item
	const checkNames: unknown[] = []
	for (const [key, check] of objects(errors, checks, `${prefix}checks`)) {
		const checkFields = new Fields(errors, check, `${key}.`)
		for (const field of ["name", "run"]) {
			checkFields.check(field, text, "a nonempty string")
		}
		checkFields.optional("timeout", positive, "a positive number of seconds")
		checkNames.push(check.name)
	}
	if (checkNames.length === 0 && answers.size === 0) {
		errors.push(`${label} needs at least one check or expectation`)
	}
	proofs(fields, {
		checks: names(errors, checkNames, `${prefix}checks`),
		answers,
		rules,
	})
}

const validateCase = (
	errors: string[],
	item: JsonObject,
	label: string,
	ids: Set<string>,
): void => {
	const prefix = `${label}.`
	const fields = new Fields(errors, item, prefix)
	fields.identity(ids)
	fields.check("family", text, "a nonempty string")
	fields.check(
		"kind",
		(kind) => typeof kind === "string" && kinds.includes(kind),
		`one of ${kinds.join(", ")}`,
	)
	fields.check("prompt", text, "a nonempty string")
	fields.optional("capability", text, "a nonempty string")
	fields.optional(
		"required_workers",
		workerCounts,
		"positive integer role counts by arm",
	)
	incident(fields)
	fields.optional("fixture", suitePath, "a suite-relative path")
	fields.optional("setup", text, "a nonempty command")
	fields.optional(
		"max_time",
		(duration) => text(duration) && /^[1-9][0-9]*[smh]$/u.test(duration),
		"a positive duration (e.g. 20m)",
	)
	fields.texts("prior_prompts")
	criteria(fields, label)
}

const validateCases = (
	errors: string[],
	items: unknown,
	calibration: boolean,
): void => {
	const ids = new Set<string>()
	const stops = new Set<string>()
	const proceeds = new Set<string>()
	for (const [label, item] of objects(errors, items, "cases")) {
		validateCase(errors, item, label, ids)
		const workers = item.required_workers
		if (
			calibration &&
			isRecord(workers) &&
			workers.baseline !== workers.candidate
		) {
			errors.push(`${label}.required_workers must match for calibration`)
		}
		if (text(item.family)) {
			if (item.kind === "stop") stops.add(item.family)
			if (item.kind === "proceed") proceeds.add(item.family)
		}
	}
	for (const family of stops) {
		if (!proceeds.has(family)) {
			errors.push(
				`stop family ${JSON.stringify(family)} needs a proceed case in the same family`,
			)
		}
	}
}
const provenance = (
	errors: string[],
	cases: JsonObject[],
	routing: unknown,
): void => {
	for (const group of [cases, routing]) {
		if (!Array.isArray(group)) continue
		for (const item of group) {
			if (!isRecord(item)) continue
			const id = typeof item.id === "string" ? item.id : JSON.stringify(item.id)
			if ("incident" in item) {
				errors.push(`${id}: development incident in confirmation`)
			}
			const hasProvenance =
				Boolean(item.author) && Boolean(item.source) && Boolean(item.origin)
			if (!hasProvenance) {
				errors.push(
					`${id}: confirmation requires independent author, source and origin`,
				)
			}
		}
	}
}

export const problems: (data: JsonObject) => string[] = (data: unknown) => {
	if (!isRecord(data)) return ["suite must be an object"]
	const { contract, routing = [] } = data
	const confirm = data.confirm === true
	const calibration = isRecord(contract) && contract.calibration === true
	const cases = Array.isArray(data.cases) ? data.cases.filter(isRecord) : []
	const selected = new Set<string>()
	for (const item of cases) {
		if (typeof item.kind === "string" && kinds.includes(item.kind)) {
			selected.add(item.kind)
		}
	}
	const errors = designProblems(data, selected, confirm)
	const extra = Object.keys(data).filter((key) => !suiteFields.has(key))
	if (extra.length > 0) {
		extra.sort()
		errors.push(`unknown suite fields: ${JSON.stringify(extra)}`)
	}
	new Fields(errors, data).optional(
		"confirm",
		(value) => typeof value === "boolean",
		"a boolean",
	)
	if (isRecord(contract)) {
		errors.push(...probeProblems(data.skill, contract, cases, routing))
	}
	validateCases(errors, data.cases, calibration)
	if (confirm) provenance(errors, cases, routing)
	return errors
}

const assertSuite: (data: JsonObject, path: string) => asserts data is Suite = (
	data,
	path,
) => {
	const errors = problems(data)
	if (errors.length > 0) {
		throw new Error(errors.map((error) => `${path}: ${error}`).join("\n"))
	}
}

export const load = (path: string): Suite => {
	const data = readJson(path)
	assertSuite(data, path)
	return data
}

export const isConfirm = (path: string): boolean =>
	readJson(path).confirm === true
