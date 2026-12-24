// Score a trial's checks and graded answers.
import { lstatSync, readFileSync } from "node:fs"
import { join } from "node:path"

import { isRecord } from "@oh-my-pi/pi-utils/type-guards"

import { MISSING_GRADES, show, text } from "./report-data.ts"
import { answerDigest, evidence as readEvidence, RUNS } from "./run-index.ts"
import { readTrial } from "./validity.ts"

import type { JsonObject } from "../core.ts"
import type { Grades, PlannedCase, Result, Task } from "./report-data.ts"
import type { RunIndex } from "./run-index.ts"
import type { Key } from "./validity.ts"

type Score = { failures: string[]; gaps: string[] }
type Criterion = {
	kind: "check" | "answer"
	labels: string[]
	results: unknown[]
}
const missingVerdict = (result: JsonObject): string => {
	const hasReason = Boolean(result.reason)
	let reason = hasReason ? text(result.reason) : "no verdict"
	if (result.p !== null && result.p !== undefined) {
		reason += ` (p=${show(result.p)})`
	}
	return reason
}
const indexResults = (
	{ kind, results }: Criterion,
	gaps: string[],
): Map<string, JsonObject | null> => {
	const field = kind === "check" ? "name" : "text"
	const unique = new Map<string, JsonObject | null>()
	for (const result of results) {
		if (!isRecord(result)) {
			gaps.push(`unexpected or duplicate ${kind}: None`)
			continue
		}
		const label = result[field]
		if (typeof label !== "string") {
			gaps.push(`unexpected or duplicate ${kind}: ${text(label ?? "None")}`)
			continue
		}
		unique.set(label, unique.has(label) ? null : result)
	}
	return unique
}
const assess = (
	criterion: Criterion,
	grades: Grades,
	{ gaps, failures }: Score,
): void => {
	const { kind, labels } = criterion
	const planned = new Set(labels)
	const unique = indexResults(criterion, gaps)
	for (const label of [...planned].sort()) {
		if (!unique.has(label)) gaps.push(`missing ${kind}: ${label}`)
	}
	for (const [label, result] of unique) {
		if (!planned.has(label) || !result) {
			gaps.push(`unexpected or duplicate ${kind}: ${label}`)
		}
	}
	for (const [label, result] of unique) {
		if (!planned.has(label) || !result) continue
		if (kind === "answer") {
			if (grades.calibration !== "ok" && result.calibrated !== true) continue
			// Calibration failures and unresolved answers may have no digest.
			if (typeof result.passed === "boolean" && !("answer_digest" in grades)) {
				gaps.push(`answer: ${label}: missing answer digest`)
				continue
			}
		}
		if (result.passed === false) failures.push(`${kind}: ${label}`)
		else if (result.passed !== true) {
			gaps.push(`${kind}: ${label}: ${missingVerdict(result)}`)
		}
	}
}
// Only a unique result for a planned criterion can establish a failure.
const score = (
	item: PlannedCase,
	checks: JsonObject[],
	grades: Grades,
): Score => {
	const gaps: string[] = []
	const outcome: Score = { failures: [], gaps }
	const expected: string[] = item.expectations ?? []
	const { calibration } = grades
	if (expected.length > 0 && calibration !== "ok") {
		gaps.push(
			(typeof calibration === "string" && calibration) || MISSING_GRADES,
		)
	}
	const names = (item.checks ?? []).map((check) => check.name)
	assess({ kind: "check", labels: names, results: checks }, grades, outcome)
	const answers = Array.isArray(grades.expectations) ? grades.expectations : []
	assess(
		{ kind: "answer", labels: expected, results: answers },
		grades,
		outcome,
	)
	if (checks.length === 0 && expected.length === 0 && gaps.length === 0) {
		gaps.push("no checks or expectations")
	}
	return outcome
}

const readGrades = (
	out: string,
	dir: string,
	item: PlannedCase,
	result: Result,
): Grades => {
	const grades = readEvidence(join(out, dir, "grades.json"))
	if (!("answer_digest" in grades)) return grades
	const path = join(out, dir, "final.md")
	if (
		!lstatSync(path, { throwIfNoEntry: false })?.isFile() ||
		grades.answer_digest !==
			answerDigest(item, result, readFileSync(path, "utf8"))
	) {
		return { calibration: "stale grades: answer evidence changed or missing" }
	}
	return grades
}
export const task = (
	out: string,
	index: RunIndex,
	item: PlannedCase,
	key: Key,
): Task => {
	const [, arm] = key
	const read = readTrial(out, index, RUNS, key)
	const { dir, result, metrics, trial, error } = read
	if (error) return { ...trial, outcome: "incomplete", reason: error }
	if (result.status === "exhausted") {
		return { ...trial, outcome: "fail", reason: "session cap exhausted" }
	}
	const record: Task = { ...trial, outcome: "pass", reason: "" }
	if (item.capability) record.tools = metrics.tool_calls ?? null
	let grades: Grades = {}
	if ((item.expectations?.length ?? 0) > 0) {
		record.answer = join(dir, "final.md")
		record.grades = join(dir, "grades.json")
		grades = readGrades(out, dir, item, result)
	}
	const { failures, gaps } = score(item, result.checks ?? [], grades)
	const minimum = item.required_workers?.[arm] ?? 0
	if (minimum > 0) {
		const seen = new Set<string>()
		for (const { role } of metrics.worker_models ?? []) {
			if (Object.hasOwn(index.roles[arm], role)) seen.add(role)
		}
		if (seen.size < minimum) {
			failures.push(`needed ${minimum} distinct approved worker roles`)
		}
	}
	if (gaps.length > 0) record.gaps = gaps
	if (failures.length > 0) {
		record.outcome = "fail"
		record.reason = failures.join("; ")
	} else if (gaps.length > 0) {
		record.outcome = "incomplete"
		record.reason = gaps.join("; ")
	}
	return record
}
