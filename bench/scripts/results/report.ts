// Pair planned runs even when evidence is missing.
import { ARMS } from "../core.ts"
import { evaluate } from "../stats.ts"
import { routingProblems } from "../suite/suite.ts"
import { costs } from "./costs.ts"
import { saveReport } from "./markdown.ts"
import { recommend } from "./recommend.ts"
import { routing, selection } from "./routing.ts"
import { load, pairs as plannedPairs } from "./run-index.ts"
import { task } from "./trials.ts"

import type { JsonObject } from "../core.ts"
import type {
	Measurements,
	PlannedCase,
	Report,
	Routing,
	TaskPair,
} from "./report-data.ts"
import type { RunIndex } from "./run-index.ts"

export { headline } from "./markdown.ts"
export type { Report } from "./report-data.ts"

const plannedCase = (item: JsonObject): item is PlannedCase =>
	typeof item.kind === "string" && typeof item.family === "string"
const measure = (
	out: string,
	index: RunIndex,
): Pick<Measurements, "pairs" | "interventions" | "routing"> => {
	const { unit, contract } = index
	const errors = routingProblems(
		unit.kind === "skill" ? unit.name : null,
		contract,
		Object.values(index.cases),
		index.routing,
	)
	if (errors.length > 0) throw new Error(errors.join("\n"))
	const pairs: TaskPair[] = []
	const interventions: Record<string, string> = {}
	Object.setPrototypeOf(interventions, null)
	for (const [[name, planned], rep] of plannedPairs(index)) {
		if (!plannedCase(planned)) throw new Error("Invalid planned case")
		const item = planned
		pairs.push({
			case: name,
			kind: item.kind,
			family: item.family,
			capability: item.capability ?? null,
			rep,
			baseline: task(out, index, item, [name, "baseline", rep]),
			candidate: task(out, index, item, [name, "candidate", rep]),
		})
		if (rep === 1 && item.incident?.intervention) {
			interventions[name] = item.incident.intervention
		}
	}
	const routes: Routing = {}
	if (index.routing.length > 0) {
		for (const arm of ARMS) routes[arm] = routing(out, index, arm)
	}
	return { pairs, interventions, routing: routes }
}
// Rebuild both reports from saved evidence without running or grading tasks.
export const build = (out: string): Report => {
	const index = load(out)
	const { unit, contract, model, split, reps, installed } = index
	const { pairs, interventions, routing: routes } = measure(out, index)
	const summary = evaluate(pairs, contract)
	const { reasons } = summary
	const { issue: costIssue, ...cost } = costs(pairs, contract, reasons)
	if (
		pairs.every((p) => p.kind !== "target" || p.baseline.outcome === "pass")
	) {
		reasons.push(
			"Baseline at ceiling: these targets cannot show a quality gain.",
		)
	}
	const [selected, selectionIssue] = selection(routes, contract, reasons)
	const measured: Measurements = {
		model,
		split,
		reps,
		contract,
		unit,
		installed,
		...summary,
		selection: selected,
		...cost,
		pairs,
		interventions,
		routing: routes,
	}
	const [recommendation, decisionReason, nextAction] = recommend(
		measured,
		costIssue,
		selectionIssue,
	)
	const data = {
		...measured,
		recommendation,
		decision_reason: decisionReason,
		next_action: nextAction,
	}
	saveReport(out, data)
	return data
}
