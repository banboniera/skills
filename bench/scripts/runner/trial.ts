import { readdirSync } from "node:fs"

import { Script } from "../suite/interaction.ts"
import { capture } from "./rpc.ts"
import { durationSeconds, plainTree, timeLimit } from "./workspace.ts"

import type { Arm } from "../core.ts"
import type { SuiteCase } from "../suite/cases.ts"
import type { Snapshot } from "../suite/profiles.ts"
import type { TrialMetrics } from "./observation.ts"
import type { Broker, Profile } from "./profile.ts"
import type { Outcome, Status } from "./rpc.ts"
import type { Check } from "./workspace.ts"

// A task case, or a routing probe with its query as the prompt.
export type AgentCase = Partial<SuiteCase> & Pick<SuiteCase, "id" | "prompt">

export type Job = {
	case: AgentCase
	arm: Arm
	rep: number
	path: string
	readOnly: boolean
}
export type Trial = {
	job: Job
	suiteDir: string
	built: Snapshot
	model: string
	models: string[]
	cap: string
}

type DialogueContext = {
	item: Pick<AgentCase, "prompt" | "prior_prompts">
	sessions: string
	script: Script | null
}
export const dialogue = async (
	client: { prompt: (message: string) => Promise<void> },
	deadline: number,
	{ item, sessions, script }: DialogueContext,
): Promise<Status> => {
	if (item.prior_prompts && item.prior_prompts.length > 0) {
		for (const prior of item.prior_prompts) {
			await client.prompt(prior)
		}
		script?.match(sessions, false)
	}
	await client.prompt(item.prompt)
	if (script) {
		for (;;) {
			const rule = script.match(sessions, true)
			if (rule === null) break
			if (performance.now() >= deadline) return "exhausted"
			await client.prompt(script.reply(rule))
		}
	}
	return "done"
}

const runAgent = async (
	trial: Trial,
	current: Profile,
	{ gateway, token }: { gateway: Broker; token: string },
	context: DialogueContext,
): Promise<Outcome> => {
	const { job, model, cap } = trial
	const { script } = context
	const maxTime = job.readOnly ? "3m" : timeLimit(job.case)
	const cmd = current.command(
		model,
		gateway.socket,
		"--approval-mode",
		"yolo",
		"--max-cost",
		cap,
		"--max-time",
		maxTime,
	)
	const result = await capture(cmd, job.path, durationSeconds(maxTime), {
		dialogue: async (client, deadline) => dialogue(client, deadline, context),
		exhausted: () => gateway.exhausted(token),
	})
	if (
		script &&
		(script.journal ||
			readdirSync(current.sessions).some((file) => file.endsWith(".jsonl")))
	) {
		// After shutdown validate the journal prefix and count delivered replies
		// even on failure, interruption, or exhaustion.
		plainTree(current.sessions)
		script.match(current.sessions, false)
	}
	return result
}

export type State = {
	status: Status | "setup-failed"
	cost: string | null
	code: number | null
	evidence: {
		checks: Check[]
		metrics: Partial<TrialMetrics>
		interaction?: Script["evidence"]
	}
}
export const launch = async (
	trial: Trial,
	current: Profile,
	state: State,
	{ gateway, settle }: { gateway: Broker; settle: (amount: string) => void },
): Promise<void> => {
	const { models } = trial
	const item = trial.job.case
	const token = gateway.issue(trial.cap, models)
	state.cost = null
	state.status = "failed"
	try {
		current.writeModels(models, token)
		const script = item.interaction ? new Script(item.interaction) : null
		if (script) {
			state.evidence.interaction = script.evidence
		}
		;[state.status, state.code] = await runAgent(
			trial,
			current,
			{ gateway, token },
			{ item, script, sessions: current.sessions },
		)
	} finally {
		current.revoke(gateway, token, (cost) => {
			state.cost = cost
			if (cost !== null) settle(cost)
		})
	}
}
