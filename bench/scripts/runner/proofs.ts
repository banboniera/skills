import { mkdirSync, mkdtempSync, rmSync } from "node:fs"
import { tmpdir } from "node:os"
import { join } from "node:path"

import { errorMessage, isRecord } from "@oh-my-pi/pi-utils/type-guards"

import { SAMPLES } from "../stats.ts"
import { positiveProofs } from "../suite/suite.ts"
import {
	copyTree,
	plainTree,
	prepareCopy,
	runChecks,
	suitePath,
} from "./workspace.ts"

import type { JsonObject } from "../core.ts"
import type { Snapshot } from "../suite/profiles.ts"
import type { Check, Workspace } from "./workspace.ts"

type Proof = {
	overlay?: string
	session?: string
	fails?: string[]
}
type ProofCase = {
	id: string
	kind: string
	unchanged?: boolean
	expectations?: string[]
	wrong: Proof[]
} & Workspace &
	JsonObject

const proveState = async (
	item: Workspace,
	suiteDir: string,
	built: Snapshot,
	evidence: Proof,
): Promise<Check[]> => {
	const root = mkdtempSync(join(tmpdir(), "omp-proof-"))
	try {
		const copy = await prepareCopy(item, suiteDir, built, root)
		if (!item.checks || item.checks.length === 0) return []
		if (evidence.overlay) {
			plainTree(copy.work)
			copyTree(suitePath(suiteDir, evidence.overlay), copy.work, "overlay")
		}
		const transcript = evidence.session
			? suitePath(suiteDir, evidence.session)
			: join(root, "session")
		if (evidence.session) plainTree(transcript)
		else mkdirSync(transcript)
		return await runChecks(item, copy, suiteDir, transcript)
	} finally {
		rmSync(root, { force: true, recursive: true })
	}
}

const proofStates = function* (
	item: ProofCase,
): Generator<[string, Proof, "accept" | "reject start" | "reject proof"]> {
	if (item.unchanged === true || SAMPLES.includes(item.kind)) {
		yield ["start state", {}, item.unchanged ? "accept" : "reject start"]
	}
	for (const [label, proof] of positiveProofs(item)) {
		yield [label, proof, "accept"]
	}
	for (const [i, wrong] of item.wrong.entries()) {
		const answerOnly =
			(item.expectations?.length ?? 0) > 0 && wrong.fails?.length === 0
		yield [`wrong[${i + 1}]`, wrong, answerOnly ? "accept" : "reject proof"]
	}
}

const isProofCase = (item: Workspace & JsonObject): item is ProofCase =>
	typeof item.id === "string" &&
	typeof item.kind === "string" &&
	Array.isArray(item.wrong) &&
	item.wrong.every((entry) => isRecord(entry))

const checkAccepted = (
	checks: Check[],
	prefix: string,
	problems: string[],
): void => {
	for (const { name, passed, output } of checks) {
		if (!passed) {
			problems.push(
				`${prefix}: ${name}: ${output.trim() || ((passed ?? true) ? "unresolved" : "failed")}`,
			)
		}
	}
}

const reportMissing = (
	id: string,
	uncovered: Set<string>,
	problems: string[],
): void => {
	if (uncovered.size === 0) return
	const missing = `${id}: no negative proof for [${[...uncovered]
		.sort()
		.map((name) => `'${name}'`)
		.join(", ")}]`
	if (problems.length > 0) console.log(missing)
	else problems.push(missing)
}

const proofChecks = async (
	item: Workspace,
	suiteDir: string,
	built: Snapshot,
	evidence: Proof,
): Promise<Check[] | string> => {
	try {
		return await proveState(item, suiteDir, built, evidence)
	} catch (error) {
		return errorMessage(error)
	}
}

const prepareOnly = async (
	item: Workspace & JsonObject,
	suiteDir: string,
	built: Snapshot,
): Promise<string[]> => {
	if (!item.fixture && !item.setup) return []
	if (typeof item.id !== "string") throw new TypeError("invalid trial id")
	const result = await proofChecks(item, suiteDir, built, {})
	return typeof result === "string" ? [`${item.id} preparation: ${result}`] : []
}

export const prove = async (
	input: JsonObject,
	suiteDir: string,
	built: Snapshot,
): Promise<string[]> => {
	const item: Workspace & JsonObject = input
	if (!item.checks || item.checks.length === 0) {
		return prepareOnly(item, suiteDir, built)
	}
	if (!isProofCase(item)) throw new TypeError("invalid proof case")
	const problems: string[] = []
	const uncovered = new Set(item.checks.map((check) => check.name))
	for (const [label, evidence, expectation] of proofStates(item)) {
		const prefix = `${item.id} ${label}`
		const checks = await proofChecks(item, suiteDir, built, evidence)
		if (typeof checks === "string") {
			problems.push(`${prefix}: ${checks}`)
			continue
		}

		if (expectation === "accept") {
			checkAccepted(checks, prefix, problems)
			continue
		}

		const failed = new Set<string>()
		for (const check of checks) {
			if (check.passed === false) failed.add(check.name)
		}
		if (expectation === "reject proof") {
			for (const name of failed) uncovered.delete(name)
			for (const name of evidence.fails ?? []) {
				if (!failed.has(name)) {
					problems.push(`${prefix}: expected rejection by ${name}`)
				}
			}
			if (checks.some((check) => check.passed === null)) {
				problems.push(`${prefix}: unresolved negative proof`)
			}
		}
		if (failed.size === 0) problems.push(`${prefix}: no check failed`)
	}
	reportMissing(item.id, uncovered, problems)
	return problems
}
