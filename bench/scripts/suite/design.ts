import { isRecord } from "@oh-my-pi/pi-utils/type-guards"

import { clearsFloor, requiredGain, workloadFeasible } from "../bounds.ts"
import { fingerprint, readJson } from "../core.ts"
import { designProblems } from "./contracts.ts"

import type { Contract, JsonObject } from "../core.ts"
import type { Suite } from "./suite.ts"

export type Design = {
	contract: Contract
	families: Record<string, number | number[]>
	skill?: string
	routing?: { positive: number; negative: number }
} & JsonObject

const percent = 100
const sizes = (counts: number[]): number | number[] => {
	if (counts.every((n) => n === 1)) return counts.length
	counts.sort((a, b) => a - b)
	return counts
}

export const designFor = (data: Suite): Design => {
	const groups = new Map<string, Map<string, number>>()
	for (const { kind, family } of data.cases) {
		let group = groups.get(kind)
		if (!group) {
			group = new Map()
			groups.set(kind, group)
		}
		group.set(family, (group.get(family) ?? 0) + 1)
	}
	const design: Design = { contract: data.contract, families: {} }
	for (const [kind, group] of groups) {
		design.families[kind] = sizes([...group.values()])
	}
	if (data.skill) design.skill = data.skill
	const { routing } = data
	if (routing && routing.length > 0) {
		let positive = 0
		for (const probe of routing) if (probe.should_load) positive++
		design.routing = { positive, negative: routing.length - positive }
	}
	return design
}

const assertContract: (data: JsonObject) => asserts data is JsonObject & {
	contract: Contract
	families: JsonObject
	skill?: string
} = (data) => {
	if (
		!isRecord(data.families) ||
		Object.keys(data).some(
			(key) => !["contract", "families", "skill", "routing"].includes(key),
		)
	) {
		throw new Error(
			"design requires contract and families objects, optionally skill and routing",
		)
	}
	const errors = designProblems(data, Object.keys(data.families), true)
	if (errors.length > 0) throw new Error(errors.join("\n"))
	const { contract } = data
	if (isRecord(contract) && "calibration" in contract) {
		throw new Error("development option calibration cannot be frozen")
	}
}

const isSize = (n: unknown): n is number =>
	typeof n === "number" && Number.isSafeInteger(n) && n > 0
const normalizeFamilies = (
	families: JsonObject,
): { families: Design["families"]; count: number } => {
	const normalized: Design["families"] = {}
	let count = 0
	for (const [kind, group] of Object.entries(families)) {
		if (
			Array.isArray(group) &&
			group.length > 0 &&
			group.every((n: unknown) => isSize(n))
		) {
			normalized[kind] = sizes(group)
			for (const n of group) count += n
		} else if (isSize(group)) {
			normalized[kind] = group
			count += group
		} else {
			throw new Error(
				`design.families.${kind} requires a positive family count or list of family sizes`,
			)
		}
	}
	return { families: normalized, count }
}

const probes = (data: JsonObject, design: Design): number => {
	if (isRecord(design.contract.routing)) {
		const route = data.routing
		if (
			!isRecord(route) ||
			Object.keys(route).length !== 2 ||
			!isSize(route.positive) ||
			!isSize(route.negative)
		) {
			throw new Error(
				"design.routing requires positive and negative probe counts",
			)
		}
		design.routing = { positive: route.positive, negative: route.negative }
		return route.positive + route.negative
	}
	if ("routing" in data) {
		throw new Error("design.routing requires automatic routing limits")
	}
	return 0
}

export const readDesign = (path: string): { design: Design; count: number } => {
	const data = readJson(path)
	assertContract(data)
	const { families, count } = normalizeFamilies(data.families)
	const design: Design = { contract: data.contract, families }
	if (data.skill) design.skill = data.skill
	return { design, count: count + probes(data, design) }
}

export const feasibility = (
	{ contract, families }: Design,
	confirm: boolean,
): string => {
	const counts = Object.fromEntries(
		Object.entries(families).map(([kind, group]) => [
			kind,
			Array.isArray(group) ? group.length : group,
		]),
	)
	const parts = Object.keys(contract.usage_weights ?? {}).length || 1
	const caveats = ["Not a power estimate."]
	const unreachable = (reason: string): string => {
		const message = `Confirmation unreachable${reason}`
		if (confirm) throw new Error(message)
		return message
	}
	for (const kind of ["ordinary", "adjacent"]) {
		const count = counts[kind]
		if (count === undefined || count === 0) continue
		if (!clearsFloor(contract, count, parts, 1)) {
			return unreachable(`: too few ${kind} families.`)
		}
		if (!clearsFloor(contract, count, parts, 0)) {
			caveats.push(`All ties on ${kind} tasks would block adoption.`)
		}
	}
	if (contract.usage_weights) {
		if (!workloadFeasible(contract, counts)) {
			return unreachable(" even if every weighted family improves.")
		}
		return `Weighted quality bound attainable at all wins. ${caveats.join(" ")}`
	}
	const { target } = counts
	if (target === undefined) {
		throw new Error("suite needs at least one target case")
	}
	const gain = requiredGain(contract, target)
	if (gain === null) {
		return unreachable(
			` with ${target} target families even if every pair improves. Repetitions cannot add independent families.`,
		)
	}
	return `${target} target families: minimum observed mean change ≈ ${gain >= 0 ? "+" : ""}${(percent * gain).toFixed(2)}% for the quality bound (optimistic zero variance). ${caveats.join(" ")}`
}

// A panel is independent of incidental formatting, case order or fixture names
// elsewhere in the tree. The separate tree digest binds the exact artifacts.
export const panelDigest = (data: Suite): string =>
	fingerprint(
		[data.cases, data.routing ?? []].map((items) =>
			Object.fromEntries(items.map((item) => [item.id, item])),
		),
	)
