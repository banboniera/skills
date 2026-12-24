import { mkdirSync } from "node:fs"
import { dirname, join, relative } from "node:path"

import { mapWithConcurrencyLimit } from "@oh-my-pi/pi-coding-agent/task/parallel"

import { ARMS, fingerprint, saveJson } from "./core.ts"
import { PROBES, RUNS, trialDir } from "./results/run-index.ts"
import { runTrial } from "./runner/session.ts"

import type { RunIndex } from "./results/run-index.ts"
import type { AgentCase, Job } from "./runner/trial.ts"
import type { Profiles, Settings } from "./settings.ts"
import type { Ledger } from "./spend/ledger.ts"
import type { Gateway } from "./spend/meter.ts"
import type { SuiteProbe } from "./suite/cases.ts"

const mode = 0o700
/** The approved `index.json`, before execution adds the plan and receipt. */
type Batch = Settings &
	Pick<RunIndex, "contract" | "split"> & {
		cases: Record<string, AgentCase>
		routing: SuiteProbe[]
		out: string
		suite_digest: string
		freeze_id?: string
		freeze_digest?: string
	}

// Draw independent bits for pair position and first arm from one stable digest.
export const schedule = (
	index: Pick<Batch, "cases" | "routing" | "reps" | "seed">,
	out: string,
): Job[] => {
	const pairs: {
		key: string
		baselineFirst: boolean
		group: string
		item: AgentCase
		rep: number
	}[] = []
	const probes: AgentCase[] = []
	for (const probe of index.routing) {
		probes.push({ ...probe, prompt: probe.query })
	}
	for (const [group, items] of [
		[RUNS, Object.values(index.cases)],
		[PROBES, probes],
	] as const) {
		for (const item of items) {
			for (let rep = 1; rep <= index.reps; rep++) {
				const key = fingerprint([index.seed, group, item.id, rep])
				pairs.push({
					key: key.slice(1),
					baselineFirst: key.charAt(0) < "8",
					group,
					item,
					rep,
				})
			}
		}
	}
	pairs.sort((a, b) => (a.key < b.key ? -1 : Number(a.key > b.key)))
	const jobs: Job[] = []
	const reversed = ARMS.toReversed()
	for (const { baselineFirst, group, item, rep } of pairs) {
		for (const arm of baselineFirst ? ARMS : reversed) {
			jobs.push({
				case: item,
				arm,
				rep,
				readOnly: group === PROBES,
				path: join(out, trialDir(group, item.id, arm, rep)),
			})
		}
	}
	return jobs
}

export type Execution = {
	index: Batch
	receipt: string
	db: Ledger
	built: Profiles
	broker: Gateway
	suiteDir: string
}
const dispatch = async (
	{ index, db, built, broker, suiteDir }: Execution,
	jobs: Job[],
	tickets: number[],
): Promise<number> => {
	const { model, cap, out } = index
	// Do not forward the pool's cancellation signal: launched costs must settle.
	let success = true
	await mapWithConcurrencyLimit(jobs, index.jobs, async (job, i) => {
		const ticket = tickets[i]
		if (broker.overrun || ticket === undefined || !db.start(ticket)) {
			success = false
			return
		}
		const { status, cost } = await runTrial(
			{
				job,
				suiteDir,
				built: built[job.arm],
				model,
				models: index.models[job.arm],
				cap,
			},
			broker,
			(amount) => {
				db.settle(ticket, amount)
			},
		)
		console.log(
			`${relative(out, job.path)}: ${status}; USD ${cost ?? "unknown"}`,
		)
		if (status !== "done") success = false
	})
	if (broker.overrun) {
		console.error("Provider charge exceeded its hold; queued sessions stopped.")
		return 1
	}
	return Number(!success)
}
export const execute = async (execution: Execution): Promise<number> => {
	const { index, receipt, db } = execution
	const { out, model, cap } = index
	const jobs = schedule(index, out)
	mkdirSync(dirname(out), { mode, recursive: true })
	mkdirSync(out, { mode })
	const plan = db.recordPlan(
		{ fingerprint: receipt, out, model },
		receipt,
		index.budget,
	)
	saveJson(join(out, "index.json"), { ...index, plan, receipt })
	const tickets = db.reserveSessions(
		plan,
		jobs.map((job) => relative(out, job.path)),
		cap,
	)
	if (!tickets) {
		throw new Error("session reservation exceeds the approved budget")
	}
	try {
		if (index.freeze_digest) {
			const problem = db.claim(index.suite_digest, plan, index.freeze_digest)
			if (problem) throw new Error(problem)
		}
		console.log(`Plan ${plan}: ${jobs.length} sessions reserved`)
		return await dispatch(execution, jobs, tickets)
	} finally {
		db.recover(plan)
	}
}
