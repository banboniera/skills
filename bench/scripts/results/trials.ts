import { lstatSync, readFileSync } from "node:fs"
import { join } from "node:path"

import { isRecord } from "@oh-my-pi/pi-utils/type-guards"

import { resources } from "./costs.ts"
import { MISSING_GRADES, show, text } from "./report-data.ts"
import {
	answerDigest,
	evidence as readEvidence,
	matches,
	RUNS,
	trialDir,
} from "./run-index.ts"

import type { Arm, JsonObject } from "../core.ts"
import type {
	Metrics,
	PlannedCase,
	Result,
	Task,
	Trial,
} from "./report-data.ts"
import type { RunIndex } from "./run-index.ts"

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
	grades: JsonObject,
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
	grades: JsonObject,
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

const validWorker = (
	worker: unknown,
): worker is { role: string; models: unknown } =>
	isRecord(worker) && typeof worker.role === "string" && worker.role.length > 0
const validModels = (index: RunIndex, arm: Arm, metrics: Metrics): boolean => {
	const { model } = index
	const roles = index.roles[arm]
	const workers = metrics.worker_models
	if (
		!Array.isArray(metrics.main_models) ||
		metrics.main_models.length !== 1 ||
		metrics.main_models[0] !== model ||
		!Array.isArray(workers) ||
		(metrics.workers?.unobserved ?? true) ||
		workers.length !== metrics.workers?.observed ||
		!Array.isArray(metrics.models)
	) {
		return false
	}
	const expected = new Set([model])
	for (const worker of workers) {
		if (!validWorker(worker)) return false
		const { role } = worker
		const approved = Object.hasOwn(roles, role) ? roles[role] : model
		if (
			approved === undefined ||
			!Array.isArray(worker.models) ||
			worker.models.length !== 1 ||
			worker.models[0] !== approved
		) {
			return false
		}
		expected.add(approved)
	}
	const observed = new Set(metrics.models)
	return (
		expected.size === observed.size &&
		[...expected].every((value) => observed.has(value))
	)
}
const deliveryIssue = (
	index: RunIndex,
	arm: Arm,
	metrics: Metrics,
): string | null => {
	const skill = index.unit.kind === "skill"
	const installed = index.installed[arm]
	const { loads, workers } = metrics
	const timing = metrics.delivery?.timing
	if (
		metrics.target_touched ||
		(skill &&
			!installed &&
			(Object.keys(workers?.deliveries ?? {}).length > 0 ||
				(Array.isArray(loads) && loads.includes(`skill:${index.unit.name}`))))
	) {
		return "exposure to absent target"
	}
	if (
		skill &&
		(!Array.isArray(loads) ||
			(metrics.target_touched ?? true) ||
			(installed
				? !timing || !["timely", "late", "never", "partial"].includes(timing)
				: timing !== "n/a"))
	) {
		return "incomplete delivery evidence"
	}
	return null
}

const invalid = (
	index: RunIndex,
	key: readonly [string, Arm, number],
	result: JsonObject,
	metrics: Metrics,
): string | null => {
	const [, arm] = key
	if (Object.keys(result).length === 0) return "missing or unreadable result"
	if (!matches(result, key)) return "wrong case, arm or repetition"
	if (result.status !== "done" && result.status !== "exhausted") {
		return (
			(typeof result.status === "string" && result.status) || "status missing"
		)
	}
	if (!validModels(index, arm, metrics)) {
		return "missing or mixed model evidence"
	}
	return deliveryIssue(index, arm, metrics)
}
type Key = [string, Arm, number]
type Evidence = {
	dir: string
	result: Result
	metrics: Metrics
	trial: Trial
	error: string | null
}
export const readTrial = (
	out: string,
	index: RunIndex,
	group: string,
	[name, arm, rep]: Key,
): Evidence => {
	const dir = trialDir(group, name, arm, rep)
	const evidence = join(dir, "result.json")
	const result: Result = readEvidence(join(out, evidence))
	const metrics = result.metrics ?? {}
	const trial: Trial = { evidence, ...resources(result, metrics) }
	if (index.unit.kind === "skill") {
		trial.timing = metrics.delivery?.timing ?? null
		trial.workers = metrics.workers?.deliveries ?? null
	}
	const error = invalid(index, [name, arm, rep], result, metrics)
	if (!error && "interaction" in result) trial.interaction = result.interaction
	return { dir, result, metrics, trial, error }
}

const readGrades = (
	out: string,
	dir: string,
	item: PlannedCase,
	result: Result,
): JsonObject => {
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
	let grades: JsonObject = {}
	if ((item.expectations?.length ?? 0) > 0) {
		record.answer = join(dir, "final.md")
		record.grades = join(dir, "grades.json")
		grades = readGrades(out, dir, item, result)
	}
	const { failures, gaps } = score(item, result.checks ?? [], grades)
	const minimum = item.required_workers?.[arm] ?? 0
	if (minimum > 0) {
		const seen = new Set<string>()
		for (const worker of metrics.worker_models ?? []) {
			if (validWorker(worker) && Object.hasOwn(index.roles[arm], worker.role)) {
				seen.add(worker.role)
			}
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
