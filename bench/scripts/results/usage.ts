import { readFileSync } from "node:fs"

import { isRecord } from "@oh-my-pi/pi-utils/type-guards"

import { readJson } from "../core.ts"

import type { Arm, JsonObject } from "../core.ts"

const flag = (value: unknown): boolean => typeof value === "boolean"
const seconds = (value: unknown): boolean =>
	typeof value === "number" && Number.isFinite(value) && value >= 0
const metrics = {
	selected: flag,
	accepted: flag,
	abandoned: flag,
	reverted: flag,
	corrections: (value: unknown) =>
		typeof value === "number" && Number.isSafeInteger(value) && value >= 0,
	review_seconds: seconds,
	repair_seconds: seconds,
}
const definitions = Object.entries(metrics)
type Total = {
	key: string
	valid: (value: unknown) => boolean
	sum: number
	count: number
}
type Metric = { observed: number; missing: number; mean: number | null }
type Direction = "higher" | "lower" | "flat" | null
const sampleFields = 3
const usageFields = 4
const tolerance = 1e-12

type Summary = {
	eligible: number
	sampled: number
	missing_rows: number
	metrics: Record<string, Metric>
}
const validateRow = (
	row: unknown,
	label: string,
	seen: Set<string>,
): JsonObject => {
	if (
		!isRecord(row) ||
		Object.keys(row).some((key) => key !== "id" && !Object.hasOwn(metrics, key))
	) {
		throw new Error(`${label}: expected an observation with only known fields`)
	}
	const id = typeof row.id === "string" ? row.id.trim() : undefined
	if (!id || seen.has(id)) {
		throw new Error(`${label}: expected a unique opaque task id`)
	}
	seen.add(id)
	const contradictory =
		(Boolean(row.abandoned) &&
			(Boolean(row.accepted) || Boolean(row.reverted))) ||
		(Boolean(row.reverted) && row.accepted === false)
	if (contradictory) {
		throw new Error(`${label}: contradictory acceptance, abandonment or revert`)
	}
	return row
}
const accumulate = (row: JsonObject, label: string, totals: Total[]): void => {
	for (const total of totals) {
		const value = row[total.key]
		if (value === null || value === undefined) continue
		if (!total.valid(value) || !Number.isFinite(total.sum + Number(value))) {
			throw new Error(`${label}: invalid ${total.key}`)
		}
		total.sum += Number(value)
		total.count++
	}
}
const summarize = (data: unknown, arm: Arm, seen: Set<string>): Summary => {
	if (!isRecord(data) || Object.keys(data).length !== sampleFields) {
		throw new Error(`${arm}: supply eligible, sampled and observations`)
	}
	const { eligible, sampled, observations } = data
	if (
		typeof eligible !== "number" ||
		typeof sampled !== "number" ||
		!Number.isSafeInteger(eligible) ||
		!Number.isSafeInteger(sampled) ||
		!Array.isArray(observations) ||
		observations.length > sampled ||
		sampled > eligible
	) {
		throw new Error(
			`${arm}: expected an observations list with count <= sampled <= eligible`,
		)
	}
	const totals = definitions.map(([key, valid]) => ({
		key,
		valid,
		sum: 0,
		count: 0,
	}))
	for (const [index, row] of observations.entries()) {
		const label = `${arm}.observations[${index}]`
		accumulate(validateRow(row, label, seen), label, totals)
	}
	return {
		eligible,
		sampled,
		missing_rows: sampled - observations.length,
		metrics: Object.fromEntries(
			totals.map(({ key, sum, count }) => [
				key,
				{
					observed: count,
					missing: sampled - count,
					mean: count ? sum / count : null,
				},
			]),
		),
	}
}

const direction = (value: number | null): Direction => {
	if (value === null) return null
	if (value === 0) return "flat"
	return value > 0 ? "higher" : "lower"
}

type Offline = {
	split: string
	quality: string
	evidence: unknown
	calibration: unknown
	diagnostic: unknown
	mean: number | null
	direction: Direction
}
const prediction = (raw: Buffer): Offline => {
	const report: unknown = JSON.parse(raw.toString())
	if (
		!isRecord(report) ||
		typeof report.split !== "string" ||
		!report.split.trim() ||
		typeof report.quality !== "string" ||
		!report.quality.trim()
	) {
		throw new Error(
			"expected a saved bench report with split, quality and mean",
		)
	}
	const { split, quality, mean, evidence = null, contract = {} } = report
	if (!isRecord(contract)) throw new Error("expected a report contract")
	if (
		mean !== null &&
		(typeof mean !== "number" ||
			!Number.isFinite(mean) ||
			Math.abs(mean) > 1 + tolerance)
	) {
		throw new Error("report mean must be a quality delta in [-1, 1] or null")
	}
	const { calibration = false, diagnostic = null } = contract
	const skipPrediction =
		evidence === "invalid" || Boolean(calibration) || Boolean(diagnostic)
	const predicted = skipPrediction ? null : direction(mean)
	return {
		split,
		quality,
		evidence,
		calibration,
		diagnostic,
		mean,
		direction: predicted,
	}
}
type Usage = {
	report_sha256: string
	sampling: string
	offline: Offline
	baseline: Summary
	candidate: Summary
	candidate_minus_baseline: Record<string, number | null>
	acceptance_direction: Direction
	same_direction: boolean | null
	confirmed_same_direction: boolean | null
	interpretation: string
}
export const validateUsage = (reportPath: string, usagePath: string): Usage => {
	const raw = readFileSync(reportPath)
	const digest = new Bun.CryptoHasher("sha256").update(raw).digest("hex")
	const data = readJson(usagePath)
	if (data.report_sha256 !== digest) {
		throw new Error("usage report_sha256 must match the saved report exactly")
	}
	if (
		Object.keys(data).length !== usageFields ||
		typeof data.sampling !== "string" ||
		!data.sampling.trim()
	) {
		throw new Error(
			"supply report_sha256, a sampling description, baseline and candidate",
		)
	}
	const offline = prediction(raw)
	const { split, evidence, direction: predicted } = offline
	const seen = new Set<string>()
	const baseline = summarize(data.baseline, "baseline", seen)
	const candidate = summarize(data.candidate, "candidate", seen)
	const deltas: Record<string, number | null> = {}
	for (const [key] of definitions) {
		const a = baseline.metrics[key]?.mean ?? null
		const b = candidate.metrics[key]?.mean ?? null
		deltas[key] = a === null || b === null ? null : b - a
	}
	const observed = direction(deltas.accepted ?? null)
	const agreement =
		observed === null || predicted === null ? null : observed === predicted
	return {
		report_sha256: digest,
		sampling: data.sampling,
		offline,
		baseline,
		candidate,
		candidate_minus_baseline: deltas,
		acceptance_direction: observed,
		same_direction: agreement,
		confirmed_same_direction:
			split === "confirm" &&
			(evidence === "improved" || evidence === "regressed")
				? agreement
				: null,
		interpretation:
			"Descriptive only: observed acceptance versus offline quality, not an adoption decision. Selection and missing outcomes can bias comparisons. Replay does not measure human productivity.",
	}
}
