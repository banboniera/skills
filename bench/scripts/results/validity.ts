// Read a saved trial and decide whether its evidence can count at all.
import { join } from "node:path"

import { isRecord } from "@oh-my-pi/pi-utils/type-guards"

import { MEASURED_TIMINGS } from "../core.ts"
import { resources } from "./costs.ts"
import { evidence as readEvidence, matches, trialDir } from "./run-index.ts"

import type { Arm } from "../core.ts"
import type { Metrics, Result, Trial } from "./report-data.ts"
import type { RunIndex } from "./run-index.ts"

const validWorker = (
	worker: unknown,
): worker is { role: string; models: unknown } =>
	isRecord(worker) && typeof worker.role === "string" && worker.role.length > 0
const validModels = (index: RunIndex, arm: Arm, metrics: Metrics): boolean => {
	const { model } = index
	const roles = index.roles[arm]
	const workers: unknown[] | undefined = metrics.worker_models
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
	const { loads, workers, delivery } = metrics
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
				? !MEASURED_TIMINGS.some((value) => value === delivery?.timing)
				: delivery?.timing !== "n/a"))
	) {
		return "incomplete delivery evidence"
	}
	return null
}

export type Key = [string, Arm, number]
const invalid = (
	index: RunIndex,
	key: Key,
	result: Result,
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

type Evidence = {
	dir: string
	result: Result
	metrics: Metrics
	trial: Trial
	// Null only if every worker has a role and used its approved model.
	error: string | null
}
export const readTrial = (
	out: string,
	index: RunIndex,
	group: string,
	key: Key,
): Evidence => {
	const dir = trialDir(group, ...key)
	const evidence = join(dir, "result.json")
	const result: Result = readEvidence(join(out, evidence))
	const metrics = result.metrics ?? {}
	const trial: Trial = { evidence, ...resources(result, metrics) }
	if (index.unit.kind === "skill") {
		trial.timing = metrics.delivery?.timing ?? null
		trial.workers = metrics.workers?.deliveries ?? null
	}
	const error = invalid(index, key, result, metrics)
	if (!error && "interaction" in result) trial.interaction = result.interaction
	return { dir, result, metrics, trial, error }
}
