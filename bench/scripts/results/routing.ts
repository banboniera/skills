import { formatNumber } from "../bounds.ts"
import { limitsFor } from "./report-data.ts"
import { PROBES } from "./run-index.ts"
import { readTrial } from "./validity.ts"

import type { Arm, Contract } from "../core.ts"
import type { Probe, Route, Routing, Selection } from "./report-data.ts"
import type { RunIndex } from "./run-index.ts"

type Query = { id: string; expected: boolean; arm: Arm; rep: number }
const observe = (
	out: string,
	index: RunIndex,
	route: Route,
	{ id, expected, arm, rep }: Query,
): void => {
	const target = `skill:${index.unit.name}`
	const { trial, result, metrics, error } = readTrial(out, index, PROBES, [
		id,
		arm,
		rep,
	])
	const probe: Probe = {
		...trial,
		query: id,
		rep,
		expected,
		outcome: "incomplete",
		reason: error ?? "",
	}
	route.probes.push(probe)
	if (!error) {
		if (result.status === "exhausted") {
			probe.reason = "session cap exhausted"
		} else if (metrics.delivery?.via === "invoked") {
			probe.reason = "explicit invocation is not automatic selection"
		}
	}
	if (probe.reason) {
		route.status = "incomplete"
		return
	}
	// Worker-only exposure counts on a near miss, not as main recall.
	if (metrics.loads) probe.loads = metrics.loads
	const loaded =
		metrics.loads?.includes(target) ||
		(!expected && Object.keys(probe.workers ?? {}).length > 0)
	probe.outcome = loaded ? "load" : "no load"
	const rate = expected ? route.recall : route.false_loads
	rate.total++
	if (loaded) rate.hits++
}
export const routing = (out: string, index: RunIndex, arm: Arm): Route => {
	const route: Route = {
		status: "ok",
		probes: [],
		recall: { hits: 0, total: 0, rate: null },
		false_loads: { hits: 0, total: 0, rate: null },
	}
	for (const query of index.routing) {
		const { id, should_load: expected } = query
		if (typeof id !== "string" || typeof expected !== "boolean") {
			throw new TypeError("Invalid routing probe")
		}
		for (let rep = 1; rep <= index.reps; rep++) {
			observe(out, index, route, { id, expected, arm, rep })
		}
	}
	for (const metric of [route.recall, route.false_loads]) {
		if (metric.total) metric.rate = metric.hits / metric.total
	}
	return route
}

export const selection = (
	routes: Routing,
	contract: Contract,
	reasons: string[],
): [Selection, string] => {
	const { baseline, candidate } = routes
	if (!candidate || !baseline) {
		return [
			typeof contract.routing === "string" ? contract.routing : "not tested",
			"",
		]
	}
	const incomplete = baseline.status !== "ok" || candidate.status !== "ok"
	if (incomplete) reasons.push("Routing evidence is incomplete or invalid.")
	const { max_miss_rate: miss, max_false_load_rate: falseLoad } =
		limitsFor(contract)
	const { recall, false_loads: falseLoads, probes } = candidate
	// A gap in one class cannot erase a measured violation in the other.
	let positives = 0
	for (const probe of probes) if (probe.expected) positives++
	const negatives = probes.length - positives
	const missed = (positives - recall.hits) / positives
	let issue = ""
	if (recall.total === positives && missed > miss) {
		issue = `Miss rate ${formatNumber(missed)} exceeds ${formatNumber(miss)}.`
		reasons.push(issue)
	}
	if (
		falseLoads.total === negatives &&
		falseLoads.rate !== null &&
		falseLoads.rate > falseLoad
	) {
		issue = `False load rate ${formatNumber(falseLoads.rate)} exceeds ${formatNumber(falseLoad)}.`
		reasons.push(issue)
	}
	if (issue) return ["blocked", issue]
	return [incomplete ? "incomplete" : "passed", ""]
}
