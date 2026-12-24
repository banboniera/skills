import { appendFileSync } from "node:fs"
import { join } from "node:path"

import { errorMessage } from "@oh-my-pi/pi-utils/type-guards"

import { saveJson } from "../core.ts"
import { observe } from "./measurement.ts"
import { Profile } from "./profile.ts"
import { launch } from "./trial.ts"
import { plainTree, prepareCopy, runChecks, saveDiff } from "./workspace.ts"

import type { Arm } from "../core.ts"
import type { Broker } from "./profile.ts"
import type { Job, State, Trial } from "./trial.ts"
import type { Copy } from "./workspace.ts"

/** The contents of `result.json`. */
export type TrialResult = {
	case: string
	arm: Arm
	rep: number
	status: State["status"]
	exit: number | null
	cost: string | null
	seconds: number
} & State["evidence"]

const MS = 1000

const trialMetrics = ({ built, job }: Trial, current: Profile) => {
	plainTree(current.sessions)
	try {
		return observe(
			current.sessions,
			built.skillFile(current.agent),
			job.case.decision ?? {},
			built.installed,
		)
	} catch (error) {
		// Nested usage, tool and worker data also comes from writable journals.
		if (error instanceof TypeError || error instanceof RangeError) {
			throw new TypeError(`malformed trial evidence: ${errorMessage(error)}`, {
				cause: error,
			})
		}
		throw error
	}
}

const evidenceFor = async (trial: Trial, current: Profile, copy: Copy) => {
	const { job, suiteDir } = trial
	const metrics = trialMetrics(trial, current)
	await Bun.write(join(job.path, "final.md"), metrics.final)
	await saveDiff(copy, join(job.path, "diff.patch"))
	return {
		metrics,
		checks: await runChecks(job.case, copy, suiteDir, current.sessions),
	}
}

const saveResult = (job: Job, state: State, started: number): TrialResult => {
	const { status, cost, code, evidence } = state
	const result = {
		case: job.case.id,
		arm: job.arm,
		rep: job.rep,
		status,
		exit: code,
		cost,
		seconds: Math.round(performance.now() - started) / MS,
		...evidence,
	}
	saveJson(join(job.path, "result.json"), result)
	return result
}

export const runTrial = async (
	trial: Trial,
	gateway: Broker,
	settle: (amount: string) => void,
): Promise<TrialResult> => {
	const started = performance.now()
	const { job, built, suiteDir } = trial
	const state: State = {
		cost: "0",
		status: "setup-failed",
		code: null,
		evidence: { checks: [], metrics: {} },
	}
	const stderr = join(job.path, "stderr.txt")
	try {
		const copy = await prepareCopy(job.case, suiteDir, built, job.path)
		const current = new Profile(job.path, built, job.readOnly)
		await launch(trial, current, state, { gateway, settle })
		const { metrics, checks } = await evidenceFor(trial, current, copy)
		// Journal gaps invalidate the trial, not the observations we did collect.
		const { mainIncomplete, ...observed } = metrics
		state.evidence.metrics = observed
		state.evidence.checks = checks
		if (state.status === "done" || state.status === "exhausted") {
			if (observed.main_models.length === 0) {
				throw new Error("Trial exited without a recorded assistant model.")
			}
			if (mainIncomplete) throw new Error("Incomplete main journal.")
		}
	} catch (error) {
		if (state.status === "done" || state.status === "exhausted") {
			state.status = "failed"
		}
		appendFileSync(stderr, `\n${errorMessage(error)}\n`)
	} finally {
		// Only setup failures precede the grant. Unknown charges stay reserved.
		if (state.status === "setup-failed") settle("0")
	}
	return saveResult(job, state, started)
}
