import { ARMS } from "../core.ts"
import {
	formatNumber,
	qualityFloor,
	qualityThreshold,
	SAMPLES,
} from "../stats.ts"
import { MISSING_GRADES, show, text } from "./report-data.ts"

import type { Decision, Measurements } from "./report-data.ts"

const gap = (data: Measurements): Decision => {
	for (const pair of data.pairs) {
		for (const arm of ARMS) {
			const { outcome, gaps, reason } = pair[arm]
			if (outcome !== "incomplete" && !gaps) continue
			const detail =
				gaps && outcome === "incomplete" ? (gaps[0] ?? reason) : reason
			let why = `${pair.case} rep ${pair.rep} (${arm}): ${detail}`
			if (gaps?.[0] && outcome === "fail") why += `; unresolved: ${gaps[0]}`
			return [
				"keep baseline",
				why,
				gaps?.includes(MISSING_GRADES)
					? "Check the grades file. Paid grading requires separate approval."
					: "Inspect the linked run and resolve the evidence gap before deciding.",
			]
		}
	}
	if (data.selection === "incomplete") {
		return [
			"keep baseline",
			"Routing evidence is incomplete.",
			"Inspect the incomplete probes in Routing.",
		]
	}
	return [
		"keep baseline",
		"Missing or incomplete sample strata.",
		"Check the planned groups against the paired tasks.",
	]
}

const confirmation = (data: Measurements): Decision => {
	const floor = qualityFloor(data.contract)
	const limit = formatNumber(qualityThreshold(data.contract))
	let why =
		data.quality === "met"
			? ""
			: `Lower quality bound ${show(data.lower)} must exceed ${limit}.`
	for (const [kind, sample] of Object.entries(data.slices)) {
		if (kind !== "target" && sample.lower !== null && sample.lower <= floor) {
			why = `${kind} lower bound must exceed ${formatNumber(floor)}.`
			data.reasons.push(why)
		}
	}
	if (why) {
		return [
			"keep baseline",
			why,
			"Review uncertain families before planning any fresh confirmation.",
		]
	}
	return [
		"adopt",
		`Lower quality bound ${show(data.lower)} clears ${limit}; cost ratio ${show(data.cost_ratio)} is within limits.`,
		"Verify coverage and traces before deciding whether to adopt.",
	]
}

const pilot = (data: Measurements): Decision => {
	const { contract, reasons } = data
	const reason = "Exploratory evidence cannot confirm a gain."
	reasons.push(reason)
	const pilotRequested = Boolean(contract.pilot)
	if (!pilotRequested) {
		return [
			"keep baseline",
			reason,
			"Review the observed effects before planning confirmation.",
		]
	}
	if (
		contract.goal !== "efficiency" &&
		data.mean !== null &&
		data.mean <= contract.min_effect
	) {
		return [
			"keep baseline",
			`Mean gain ${show(data.mean)} did not exceed ${formatNumber(contract.min_effect)}.`,
			"Inspect family wins and losses before changing the candidate.",
		]
	}
	if (
		data.pairs.some(
			(p) => p.baseline.outcome === "pass" && p.candidate.outcome === "fail",
		)
	) {
		const regression = "A paired regression rules out a pilot."
		reasons.push(regression)
		return [
			"keep baseline",
			regression,
			"Inspect the pairs where only the candidate failed.",
		]
	}
	const next = `Opt in only. Rollback: ${text(contract.pilot)}`
	reasons.push(next)
	return [
		"provisional",
		`Exploratory pass-rate delta ${show(data.mean)}; cost ratio ${show(data.cost_ratio)}. No paired regression.`,
		next,
	]
}

const regressionDecision = (
	data: Measurements,
	selectionIssue: string,
): Decision | undefined => {
	const gate =
		data.safeguards === "blocked"
			? data.pairs.find(
					(p) => !SAMPLES.includes(p.kind) && p.candidate.outcome === "fail",
				)
			: undefined
	if (gate) {
		const note =
			gate.baseline.outcome === "fail" ? " (both profiles failed)" : ""
		let why = `Safeguard failed: ${gate.case} rep ${gate.rep}${note}: ${gate.candidate.reason}`
		if (gate.candidate.gaps?.[0]) {
			why += `; unresolved: ${gate.candidate.gaps[0]}`
		}
		return [
			"revise",
			why,
			"Inspect the failed safeguard and resolve the violation before adoption.",
		]
	}
	if (data.selection === "blocked") {
		return [
			"revise",
			selectionIssue,
			"Inspect the candidate's missed or false loads in Routing.",
		]
	}
	for (const [kind, sample] of Object.entries(data.slices)) {
		if (sample.evidence === "regressed") {
			const reason = `Material regression on ${kind} tasks.`
			data.reasons.push(reason)
			return [
				"revise",
				reason,
				`Inspect the losing ${kind} families before revising the change.`,
			]
		}
	}
	if (data.quality === "loss") {
		return [
			"revise",
			"The upper quality bound establishes a material loss.",
			"Inspect losses across families.",
		]
	}
	return undefined
}
const decision = (data: Measurements, costIssue: string): Decision => {
	const { reasons } = data
	if (
		data.safeguards === "incomplete" ||
		data.selection === "incomplete" ||
		data.evidence === "invalid"
	) {
		return gap(data)
	}
	if (data.cost === "unknown") {
		return [
			"keep baseline",
			costIssue,
			"Check missing measurements and zero baseline costs.",
		]
	}
	if (data.cost === "exceeded") {
		return [
			"revise",
			costIssue,
			"Check the resource breakdown against the specified limit.",
		]
	}
	if (
		data.unit.kind === "skill" &&
		data.installed.candidate &&
		!data.pairs.some(
			(p) => p.kind === "target" && p.candidate.timing === "timely",
		)
	) {
		const reason = "No target task shows timely candidate skill delivery."
		reasons.push(reason)
		return [
			"keep baseline",
			reason,
			"Check when the candidate reached the agent on target tasks.",
		]
	}
	return data.split === "confirm" ? confirmation(data) : pilot(data)
}

export const recommend = (
	data: Measurements,
	costIssue: string,
	selectionIssue: string,
): Decision => {
	const { reasons, contract } = data
	if (contract.calibration) {
		return [
			"calibration only",
			"Identical profiles measure noise, not improvement.",
			"Inspect paired disagreements and missing evidence.",
		]
	}
	const diagnostic = Boolean(contract.diagnostic)
	if (diagnostic) {
		const reason = `Diagnostic comparison (${text(contract.diagnostic)}); not evidence for adoption.`
		reasons.push(reason)
		return ["diagnostic only", reason, "Inspect delivery and task traces."]
	}
	return regressionDecision(data, selectionIssue) ?? decision(data, costIssue)
}
