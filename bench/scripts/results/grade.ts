import {
	closeSync,
	constants,
	lstatSync,
	openSync,
	readFileSync,
	realpathSync,
} from "node:fs"
import { join } from "node:path"

import { isRecord } from "@oh-my-pi/pi-utils/type-guards"

import { ARMS, saveJson } from "../core.ts"
import { Script } from "../suite/interaction.ts"
import { answerCase, calibrate, conversation, strings } from "./calibration.ts"
import { grader, UNAVAILABLE, vendor } from "./judges.ts"
import {
	answerDigest,
	evidence,
	load,
	matches,
	pairs,
	RUNS,
	trialDir,
} from "./run-index.ts"

import type { JsonObject } from "../core.ts"
import type { AnswerCase } from "./calibration.ts"
import type { Ask, Grader, Verdict } from "./judges.ts"
import type { Result } from "./report-data.ts"
import type { Unit } from "./run-index.ts"

// The OMP extension loads this module by path as its only grading entry point.
export type { Ask, Batch } from "./judges.ts"
export { calibrateDevelopment } from "./calibration.ts"
export type GradeSheet = {
	calibration: string
	answer_digest?: string | undefined
	expectations: (Verdict & { text: string; calibrated?: boolean })[]
}

type Run = {
	path: string
	result: Result
}

// Verdicts for the answer identified by the digest, keyed by expectation index.
type Grading = {
	calibration: string
	digest?: string
	scores?: Record<string, Verdict> | undefined
}
const ungraded: Grading = { calibration: "ok" }

type Delivery = {
	indices: number[]
	followups: string[]
}

const delivery = (
	item: AnswerCase,
	// Recheck the saved conversation before showing any of it to a judge.
	{ path, result }: { path: string; result: JsonObject },
	{ blind }: Grader,
): Delivery | null => {
	const indices: number[] = []
	const followups: string[] = []
	if (!item.interaction) {
		return "interaction" in result ? null : { indices, followups }
	}
	if (!isRecord(result.interaction)) return null
	const { turns } = result.interaction
	if (!Array.isArray(turns)) return null
	const script = new Script(item.interaction)
	for (const turn of turns) {
		if (
			!isRecord(turn) ||
			!script.canReply(turn.rule) ||
			script.reply(turn.rule) !== turn.prompt
		) {
			return null
		}
		indices.push(turn.rule)
		followups.push(blind(turn.prompt, path))
	}
	return { indices, followups }
}

const ordinary = (path: string, directory = false): boolean => {
	const stat = lstatSync(path, { throwIfNoEntry: false })
	if (
		stat &&
		!(directory ? stat.isDirectory() : stat.isFile() && stat.nlink === 1)
	) {
		throw new Error("Expected ordinary files inside the approved run")
	}
	return Boolean(stat)
}

const checkRun = (path: string): void => {
	ordinary(join(path, "../.."), true)
	ordinary(join(path, ".."), true)
	// The approved root itself can be replaced while a judge is pending.
	if (ordinary(path, true) && realpathSync(path) !== path) {
		throw new Error("Expected ordinary files inside the approved run")
	}
	for (const name of ["result.json", "final.md", "grades.json"]) {
		ordinary(join(path, name))
	}
}

const gradeBranch = async (
	item: AnswerCase,
	runs: Run[],
	panel: Grader,
	delivered: Delivery | null,
): Promise<[Run, Grading][]> => {
	if (!delivered) {
		const reason = "failed: missing or invalid interaction evidence"
		return runs.map((run) => [run, { calibration: reason }])
	}
	const state = conversation(item, panel, delivered.followups)
	const { failures, prompts } = await calibrate(
		item,
		panel,
		delivered.indices,
		state,
	)
	const reasons = Object.entries(failures).map(
		([id, reason]) => `${item.expectations[Number(id)] ?? id}: ${reason}`,
	)
	const calibration =
		reasons.length > 0 ? `failed: ${reasons.join("; ")}` : "ok"
	if (Object.keys(prompts).length === 0) {
		return runs.map((run) => [run, { calibration }])
	}
	const answers = runs.map((run) => {
		const { path, result } = run
		checkRun(path)
		const answer = readFileSync(join(path, "final.md"), "utf8")
		return {
			run,
			digest: answerDigest(item, result, answer),
			state: state(answer, path),
		}
	})
	const scores = await panel.judge(
		"Grading runs",
		answers.map((answer) => answer.state),
		prompts,
	)
	return answers.map(({ run, digest }, i) => [
		run,
		{ calibration, digest, scores: scores[i] },
	])
}

const addWorkerVendors = (vendors: Set<string>, metrics: unknown): void => {
	if (
		!isRecord(metrics) ||
		(metrics.models !== undefined && !strings(metrics.models))
	) {
		throw new Error("Invalid worker models in trial evidence")
	}
	for (const model of metrics.models ?? []) vendors.add(vendor(model))
}

type Group = { item: AnswerCase; runs: Run[] }
const gather = (
	out: string,
	second: string | undefined,
): {
	cases: Map<string, Group>
	vendors: Set<string>
	unit: Unit
} => {
	const indexPath = join(out, "index.json")
	if (lstatSync(indexPath).isSymbolicLink()) throw new Error("Linked run index")
	ordinary(indexPath)
	const index = load(out)
	const vendors = new Set([vendor(index.model)])
	const cases = new Map<string, Group>()
	// Verify the entire plan and collect worker vendors before spending anything.
	for (const [[id, item], rep] of pairs(index)) {
		const answers =
			Array.isArray(item.expectations) && item.expectations.length > 0
		if (!second && !answers) continue
		for (const arm of ARMS) {
			const path = join(out, trialDir(RUNS, id, arm, rep))
			checkRun(path)
			const result: Result = evidence(join(path, "result.json"))
			if (!matches(result, [id, arm, rep])) continue
			if (result.status === "done") {
				if (second && result.metrics !== undefined) {
					addWorkerVendors(vendors, result.metrics)
				}
				// Check readability before calibration without retaining every answer.
				if (answers) {
					const fd = openSync(
						join(path, "final.md"),
						constants.O_RDONLY | constants.O_NOFOLLOW | constants.O_NONBLOCK,
					)
					closeSync(fd)
				}
			}
			if (!answers) continue
			const group = cases.get(id)
			if (group) group.runs.push({ path, result })
			else cases.set(id, { item: answerCase(item), runs: [{ path, result }] })
		}
	}
	return { cases, vendors, unit: index.unit }
}
const collect = async (
	{ item, runs }: Group,
	panel: Grader,
): Promise<Map<Run, Grading>> => {
	const branches = new Map<
		string,
		{ delivered: Delivery | null; runs: Run[] }
	>()
	for (const run of runs) {
		if (run.result.status !== "done") continue
		const delivered = delivery(item, run, panel)
		const key = JSON.stringify(delivered)
		const branch = branches.get(key)
		if (branch) branch.runs.push(run)
		else branches.set(key, { delivered, runs: [run] })
	}
	const gradings: [Run, Grading][] = []
	for (const { delivered, runs: group } of branches.values()) {
		gradings.push(...(await gradeBranch(item, group, panel, delivered)))
	}
	return new Map(gradings)
}
export const grade = async (
	path: string,
	ask: Ask,
	second?: string,
): Promise<string> => {
	const { cases, vendors, unit } = gather(realpathSync(path), second)
	const panel = grader(ask, second, vendors, unit)
	let written = 0
	let passed = 0
	let failed = 0
	let incomplete = 0
	for (const group of cases.values()) {
		const { item, runs } = group
		// Save this case's grades before spending on the next case.
		const gradings = await collect(group, panel)
		for (const run of runs) {
			const { scores, calibration, digest } = gradings.get(run) ?? ungraded
			const expectations: GradeSheet["expectations"] = []
			for (const [i, text] of item.expectations.entries()) {
				const score = scores?.[i]
				const entry: GradeSheet["expectations"][number] = {
					text,
					...(score ?? UNAVAILABLE),
				}
				if (entry.passed === null) incomplete++
				else if (entry.passed) passed++
				else failed++
				if (calibration !== "ok") entry.calibrated = Boolean(score)
				else if (!score) entry.reason = "run not completed"
				expectations.push(entry)
			}
			checkRun(run.path)
			saveJson(join(run.path, "grades.json"), {
				answer_digest: digest,
				expectations,
				calibration,
			} satisfies GradeSheet)
			written++
		}
	}
	return `Wrote grades.json for ${written} runs: ${passed} expectations passed, ${failed} failed, ${incomplete} incomplete.`
}
