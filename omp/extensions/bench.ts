import { realpath } from "node:fs/promises"
import { dirname, resolve } from "node:path"

import { isRecord } from "@oh-my-pi/pi-utils/type-guards"

import { execute } from "./bench/job.ts"
import { judges } from "./bench/panel.ts"

import type { JsonObject } from "../../bench/scripts/core.ts"
import type { Operation } from "./bench/job.ts"
import type { Panel } from "./bench/panel.ts"
import type {
	ExtensionAPI,
	ExtensionCommandContext,
} from "@oh-my-pi/pi-coding-agent"

const PAIR = ["baseline", "candidate", "suite"]
const PLAN = [...PAIR, "model", "out", "cap", "budget", "reps", "jobs", "seed"]
const RECEIPT = /^[a-f0-9]{64}$/u
const ROLE = /^@[\w.-]+$/u
const MODEL = /^[^/\s]+\/\S+$/u
const DIRECT = /^--(?<name>\S+)(?:\s+(?<raw>[\s\S]+))?$/u
const fields = (
	raw: string,
	required: string[],
	optional: string[] = [],
): { data: JsonObject; values: Record<string, string> } => {
	const data: unknown = JSON.parse(raw)
	if (!isRecord(data)) throw new Error("Expected a JSON object.")
	const values: Record<string, string> = {}
	for (const key of required) {
		const value = data[key]
		if (!(
			(typeof value === "string" && value.trim()) ||
			(typeof value === "number" && Number.isFinite(value))
		)) {
			throw new Error(`Missing or invalid ${key}.`)
		}
		values[key] = String(value)
	}
	for (const key of Object.keys(data)) {
		if (!(required.includes(key) || optional.includes(key))) {
			throw new Error(`Unexpected option: ${key}`)
		}
	}
	return { data, values }
}

const flags = (values: Record<string, string>): string[] =>
	Object.entries(values).map(([key, value]) => `--${key}=${value}`)

type Planned = { approval: string; op: Operation }

const planRun = (raw: string): Planned => {
	const { values, data } = fields(raw, PLAN, ["receipt"])
	if (typeof data.receipt !== "string" || !RECEIPT.test(data.receipt)) {
		throw new Error("Expected the exact preflight receipt.")
	}
	return {
		approval: `Launch only this preflighted batch (USD caps; no grading)?\n${JSON.stringify(data, null, 2)}`,
		op: {
			args: ["compare", ...flags(values), `--approve=${data.receipt}`],
			name: "run",
		},
	}
}

const plannedModels = (values: unknown): values is string[] =>
	Array.isArray(values) &&
	values.every((model) => typeof model === "string" && MODEL.test(model))
const judgeRole = (second: unknown): string | undefined => {
	if (
		second !== undefined &&
		(typeof second !== "string" || !ROLE.test(second))
	) {
		throw new Error("Expected an explicit @role for the second judge.")
	}
	return second
}
const judgingApproval = (
	action: string,
	request: JsonObject,
	panel: Panel,
): string =>
	`${action}?\n${JSON.stringify(request, null, 2)}\n${panel.label}\nJudging is billed separately from trial caps.`

const planCalibration = async (
	raw: string,
	ctx: ExtensionCommandContext,
): Promise<Planned> => {
	const { data, values } = fields(raw, ["suite"], ["second", "models"])
	const second = judgeRole(data.second)
	const { models = [] } = data
	if (!plannedModels(models) || (second && models.length === 0)) {
		throw new Error(
			"List planned main and worker provider/model IDs in models.",
		)
	}
	if (!values.suite) throw new Error("Missing or invalid suite.")
	const target = await realpath(resolve(ctx.cwd, values.suite))
	const panel = await judges(ctx, second)
	return {
		approval: judgingApproval(
			"Send blinded development proofs only",
			{ ...data, suite: target },
			panel,
		),
		op: { models, name: "calibrate", panel, target },
	}
}

const planGrade = async (
	raw: string,
	ctx: ExtensionCommandContext,
): Promise<Planned> => {
	const { data, values } = fields(raw, ["out"], ["second"])
	const second = judgeRole(data.second)
	if (!values.out) throw new Error("Missing or invalid out.")
	const target = await realpath(resolve(ctx.cwd, values.out))
	const panel = await judges(ctx, second)
	return {
		approval: judgingApproval(
			"Send blinded proofs and trial answers and write grades.json",
			{ ...data, out: target },
			panel,
		),
		op: { name: "grade", panel, target },
	}
}

const PAID: Record<
	"run" | "calibrate" | "grade",
	(raw: string, ctx: ExtensionCommandContext) => Planned | Promise<Planned>
> = { calibrate: planCalibration, grade: planGrade, run: planRun }

const operation = async (
	ctx: ExtensionCommandContext,
	name: string,
	raw = "{}",
): Promise<Operation | null> => {
	if (name === "inspect" || name === "compare") {
		const { values } = fields(raw, name === "inspect" ? PAIR : PLAN)
		return { name, args: [name, ...flags(values)] }
	}
	if (name !== "run" && name !== "calibrate" && name !== "grade") {
		throw new Error(
			"Use --inspect, --compare, --run, --calibrate or --grade with a JSON object.",
		)
	}
	if (!ctx.hasUI || ctx.mode !== "tui") {
		throw new Error(
			"Paid Bench operations require operator approval in the TUI.",
		)
	}
	const { approval, op } = await PAID[name](raw, ctx)
	const approved = await ctx.ui.confirm(
		`Approve paid Bench ${name}?`,
		`${JSON.stringify(ctx.cwd)}\n${approval}`,
	)
	return approved ? op : null
}

const bench = (
	pi: Pick<ExtensionAPI, "registerCommand" | "sendUserMessage">,
): void => {
	pi.registerCommand("bench", {
		description:
			"Evaluate skill or harness changes. Ask a question, propose a change or supply a run directory.",
		handler: async (args, ctx) => {
			const folder = dirname(await realpath(import.meta.path))
			const root = resolve(folder, "../../bench")
			const direct = DIRECT.exec(args.trim())?.groups
			if (!direct) {
				const template = await Bun.file(resolve(folder, "bench.md")).text()
				const workflow = template.replaceAll("../../bench/", () => `${root}/`)
				await pi.sendUserMessage(
					`Bench directory: ${root}\n${workflow}\nRequest: ${args}`,
				)
				return
			}
			const { name = "", raw } = direct
			if (
				ctx.agent.kind !== "main" ||
				!ctx.startAsyncJob ||
				ctx.sessionModes?.getState().plan.status === "active"
			) {
				throw new Error(
					"Bench operations require a main session with jobs outside plan mode.",
				)
			}
			const op = await operation(ctx, name, raw)
			if (!op) return
			const id = ctx.startAsyncJob(`Bench ${name}`, async (job) =>
				execute(op, root, ctx.cwd, job),
			)
			ctx.ui.notify(
				`Bench ${name}: proc://${id} · /jobs kill ${id} to stop`,
				"info",
			)
		},
	})
}

export default bench
