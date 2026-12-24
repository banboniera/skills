import { join } from "node:path"

import { isEnoent } from "@oh-my-pi/pi-utils/fs-error"
import { isRecord } from "@oh-my-pi/pi-utils/type-guards"

import { fingerprint, isCaseId, readJson } from "../core.ts"

import type { Arm, Contract, JsonObject } from "../core.ts"

export const VERSION = 3
export const RUNS = "runs"
export const PROBES = "probes"

/** What a comparison tests: one skill or the whole profile. */
export type Unit = { name: string; kind: "skill" | "profile" }
export const unitFor = (skill: string | undefined): Unit =>
	skill ? { name: skill, kind: "skill" } : { name: "profile", kind: "profile" }

export type RunIndex = {
	cases: Record<string, JsonObject>
	reps: number
	plan: string
	routing: JsonObject[]
	contract: Contract
	model: string
	roles: Record<Arm, Record<string, string>>
	installed: Record<Arm, boolean>
	unit: Unit
	split: "dev" | "confirm"
} & JsonObject

export const pairs = function* (
	index: Pick<RunIndex, "cases" | "reps">,
): Generator<[[string, JsonObject], number]> {
	for (const entry of Object.entries<JsonObject>(index.cases)) {
		for (let rep = 1; rep <= index.reps; rep++) yield [entry, rep]
	}
}

export const matches = (
	result: JsonObject,
	[id, arm, rep]: readonly [string, string, number],
): boolean => result.case === id && result.arm === arm && result.rep === rep

// Bind a verdict to its task, delivered conversation and full unmasked answer.
export const answerDigest = (
	item: JsonObject,
	result: JsonObject,
	answer: string,
): string =>
	fingerprint([
		item,
		result.case,
		result.arm,
		result.rep,
		result.interaction,
		answer,
	])

export const evidence = (path: string): JsonObject => {
	try {
		return readJson(path)
	} catch (error) {
		// An interrupted write or a missing file is a gap, never a successful trial.
		if (error instanceof SyntaxError || isEnoent(error)) return {}
		throw error
	}
}

export const trialDir = (
	group: string,
	id: unknown,
	arm: string,
	rep: number,
): string => {
	if (!isCaseId(id)) {
		throw new Error("Expected an ordinary case ID inside the approved run")
	}
	return join(group, id, `${arm}-${rep}`)
}

export const load = (out: string): RunIndex => {
	const index = readJson(join(out, "index.json"))
	if (index.index_version !== VERSION) {
		throw new Error("Incompatible batch index; keep the original report.")
	}
	if (
		typeof index.reps !== "number" ||
		!Number.isSafeInteger(index.reps) ||
		index.reps <= 0
	) {
		throw new Error("Invalid repetition count in batch index")
	}
	if (
		!isRecord(index.cases) ||
		!Object.values(index.cases).every((item) => isRecord(item))
	) {
		throw new Error("Invalid cases in batch index")
	}
	// Execution appends these two fields after approval.
	// Keep the saved output path in the fingerprint even for archived copies.
	const approved = { ...index, plan: undefined, receipt: undefined }
	if (index.receipt !== fingerprint(approved)) {
		throw new Error("Missing or mismatched batch index receipt")
	}
	if (
		index.split === "confirm" &&
		(typeof index.freeze_id !== "string" ||
			!/^[a-f0-9]{12}$/u.test(index.freeze_id) ||
			typeof index.freeze_digest !== "string" ||
			!/^[a-f0-9]{64}$/u.test(index.freeze_digest))
	) {
		throw new Error("Invalid freeze ID or digest in confirmation batch index")
	}
	// eslint-disable-next-line @typescript-eslint/no-unsafe-type-assertion -- readers check the sections they use
	return index as RunIndex
}
