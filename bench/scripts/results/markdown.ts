import { writeFileSync } from "node:fs"
import { join } from "node:path"

import { isRecord } from "@oh-my-pi/pi-utils/type-guards"

import { ARMS, saveJson } from "../core.ts"
import { formatNumber } from "../stats.ts"
import { COUNTERS, limitsFor, show, text as display } from "./report-data.ts"

import type { JsonObject } from "../core.ts"
import type { Measurements, Probe, Report, Task } from "./report-data.ts"

const row = (...values: unknown[]): string =>
	`| ${values
		.map((value) =>
			show(value)
				.replaceAll("|", String.raw`\|`)
				.replaceAll("\n", " "),
		)
		.join(" | ")} |`

const link = (record: Task | Probe): string => {
	let text = `[${record.outcome}](${record.evidence})`
	if ("grades" in record && record.answer) {
		text += ` [grades](${record.grades}) [answer](${record.answer})`
	}
	if (record.reason) text += `: ${record.reason}`
	if (record.outcome === "fail" && record.gaps) {
		text += `; unresolved: ${record.gaps.join("; ")}`
	}
	if ("timing" in record) text += `; ${show(record.timing)}`
	if (record.workers && Object.keys(record.workers).length > 0) {
		text += "; worker exposure (timing unknown)"
	}
	if (record.interaction) {
		text += `; ${Object.entries(record.interaction)
			.filter(([key]) => key !== "turns")
			.map(([key, value]) => `${key}: ${display(value)}`)
			.join(", ")}`
	}
	if ("tools" in record) {
		const calls = record.tools
		if (calls === null) return `${text}; calls unknown`
		const keys = Object.keys(calls)
		keys.sort()
		text += `; ${keys.map((key) => `${key}: ${String(calls[key])}`).join(", ") || "no calls"}`
	}
	return text
}

const panel = (data: Measurements): string[] => {
	const weights = data.contract.usage_weights
	const scope = weights
		? "Prespecified workload (Bonferroni across strata)"
		: "Target only; no workload weights"
	const rates = data.pass_rate
	const lines = [
		`${scope}. Pass rates: baseline ${show(rates.baseline)}, candidate ${show(rates.candidate)}.`,
		"Independent families have equal weight within each stratum. All-reps is the share of cases passing every repetition.",
		"",
		"| Stratum | Weight | Families | Baseline | Candidate | All-reps B | All-reps C | Delta | Lower | Upper | Evidence |",
		"| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |",
	]
	for (const [kind, sample] of Object.entries(data.slices)) {
		lines.push(
			row(
				kind,
				weights ? weights[kind] : "—",
				Object.keys(sample.families).length,
				sample.pass_rate.baseline,
				sample.pass_rate.candidate,
				sample.all_reps.baseline,
				sample.all_reps.candidate,
				sample.mean,
				sample.lower,
				sample.upper,
				sample.evidence,
			),
		)
	}
	return lines
}

export const headline = (data: JsonObject): string[] => {
	const scope = data.split === "confirm" ? "confirmation" : "exploratory"
	const goal = isRecord(data.contract)
		? (data.contract.goal ?? "quality")
		: "quality"
	let verdict = data.recommendation
	if (verdict === "adopt") verdict = "confirmation criteria met"
	else if (verdict === "provisional") verdict = "eligible for an opt-in pilot"
	return [
		`Recommendation: ${display(verdict)} (${scope}, ${display(goal)})`,
		`Why: ${display(data.decision_reason)}`,
		`Next: ${display(data.next_action)}`,
	]
}

const overview = (data: Report): string[] => {
	const { contract } = data
	const threshold =
		contract.goal === "efficiency"
			? `maximum quality loss ${String(contract.max_quality_loss)}`
			: `minimum gain ${contract.min_effect}, maximum loss ${contract.max_quality_loss ?? 0}`
	return [
		headline(data).join("\n\n"),
		"",
		`Quality evidence: ${data.evidence} · Quality criterion: ${data.quality} · Safeguards: ${data.safeguards} · Selection: ${data.selection} · Cost limit: ${data.cost}`,
		"",
		`${display(contract.behavior)} — ${data.model}, ${data.reps} reps.`,
		...data.reasons
			.filter(
				(reason) =>
					reason !== data.decision_reason && reason !== data.next_action,
			)
			.map((reason) => `- ${reason}`),
		"",
		`Mean pass-rate delta: ${show(data.mean)}. One-sided 95% lower and upper bounds (${display(contract.bound ?? "chernoff")}): ${show(data.lower)}, ${show(data.upper)} (${threshold}).`,
		...panel(data),
		"",
	]
}
const totals = (data: Report): string[] => {
	const { contract } = data
	const limits = contract.group_cost_limits ?? {}
	const ratios = Object.entries(data.group_costs).map(([kind, group]) => {
		const value = limits[kind]
		const limit = value === undefined ? "" : ` (limit ${formatNumber(value)})`
		return `${kind} ${show(group.cost_ratio)}${limit}`
	})
	return [
		"## Task totals (including gates, excluding probes)",
		"",
		"Observed totals are not workload-weighted. Seconds are cumulative. Ask calls and clarifications are not corrections.",
		"",
		"| Arm | USD | Seconds | Tokens | Cache read | Cache write | Tool calls | Tool errors | Ask calls |",
		"| --- | --- | --- | --- | --- | --- | --- | --- | --- |",
		...ARMS.map((arm) =>
			row(
				arm,
				data.resources[arm].cost,
				...COUNTERS.map((key) => data.resources[arm][key]),
			),
		),
		"",
		`Candidate / baseline (${contract.cost_metric ?? "usd"}, ${contract.usage_weights ? "weighted workload" : "task totals"}): ${show(data.cost_ratio)}; limit ${contract.max_cost_ratio}.`,
		"",
		`Group cost ratios (raw task totals, excluding gates): ${ratios.join(", ")}`,
		"",
		"See [report.json](report.json) for family wins, losses, ties and group resource totals.",
		"",
		"## Paired tasks",
		"",
		"| Case | Kind | Capability | Rep | Baseline | USD | Candidate | USD |",
		"| --- | --- | --- | --- | --- | --- | --- | --- |",
	]
}
const routing = (data: Report, lines: string[]): void => {
	const { baseline, candidate } = data.routing
	if (baseline && candidate) {
		const limits = limitsFor(data.contract)
		lines.push(
			"",
			"## Routing",
			"",
			`Maximum miss rate: ${formatNumber(limits.max_miss_rate)}; maximum false load rate: ${formatNumber(limits.max_false_load_rate)}.`,
			"",
		)
		for (const [arm, route] of Object.entries(data.routing)) {
			const { recall, false_loads: falseLoads } = route
			lines.push(
				`- ${arm} (${route.status}): recall ${recall.hits}/${recall.total}; false loads ${falseLoads.hits}/${falseLoads.total}.`,
			)
		}
		lines.push(
			"",
			"| Query | Expected | Rep | Baseline | Candidate |",
			"| --- | --- | --- | --- | --- |",
		)
		for (const [i, base] of baseline.probes.entries()) {
			const probe = candidate.probes[i]
			if (!probe) throw new Error("Missing candidate probe")
			lines.push(
				row(base.query, base.expected, base.rep, link(base), link(probe)),
			)
		}
	}
}
const markdown = (data: Report): string => {
	const lines = [...overview(data), ...totals(data)]
	for (const pair of data.pairs) {
		lines.push(
			row(
				pair.case,
				pair.kind,
				pair.capability || "—",
				pair.rep,
				link(pair.baseline),
				pair.baseline.cost,
				link(pair.candidate),
				pair.candidate.cost,
			),
		)
	}
	if (Object.keys(data.interventions).length > 0) {
		lines.push("", "## Original interventions (not trial results)", "")
		for (const [name, note] of Object.entries(data.interventions)) {
			lines.push(`- ${name}: ${note}`)
		}
	}
	routing(data, lines)
	return `${lines.join("\n")}\n`
}

const mode = 0o600
export const saveReport = (out: string, data: Report): void => {
	saveJson(join(out, "report.json"), data)
	writeFileSync(join(out, "report.md"), markdown(data), { mode })
}
