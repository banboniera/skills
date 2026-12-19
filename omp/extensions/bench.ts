import { realpath } from "node:fs/promises"
import { dirname, resolve } from "node:path"

import { isRecord } from "@oh-my-pi/pi-utils/type-guards"

import { execute } from "./bench/job.ts"
import { judges } from "./bench/panel.ts"

import type { JsonObject } from "../../bench/scripts/core.ts"
import type { Operation, PaidOperation } from "./bench/job.ts"
import type {
	ExtensionAPI,
	ExtensionCommandContext,
} from "@oh-my-pi/pi-coding-agent"

export { outputLines } from "./bench/job.ts"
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

// Only the whitelisted fields become CLI flags. Approval is added separately.
const flags = (values: Record<string, string>): string[] =>
	Object.entries(values).map(([key, value]) => `--${key}=${value}`)

const launch = (raw: string): PaidOperation => {
	const { values, data } = fields(raw, PLAN, ["receipt"])
	if (typeof data.receipt !== "string" || !RECEIPT.test(data.receipt)) {
		throw new Error("Expected the exact preflight receipt.")
	}
	return {
		approval: `Launch only this preflighted batch (USD caps; no grading)?\n${JSON.stringify(data, null, 2)}`,
		args: ["compare", ...flags(values), `--approve=${data.receipt}`],
		name: "run",
	}
}

const plannedModels = (values: unknown): values is string[] =>
	Array.isArray(values) &&
	values.every((model) => typeof model === "string" && MODEL.test(model))
const grading = async (
	ctx: ExtensionCommandContext,
	name: "calibrate" | "grade",
	raw: string,
): Promise<PaidOperation> => {
	const isCalibration = name === "calibrate"
	const key = isCalibration ? "suite" : "out"
	const { data, values } = fields(
		raw,
		[key],
		isCalibration ? ["second", "models"] : ["second"],
	)
	const { second, models = [] } = data
	if (
		second !== undefined &&
		(typeof second !== "string" || !ROLE.test(second))
	) {
		throw new Error("Expected an explicit @role for the second judge.")
	}
	if (
		!plannedModels(models) ||
		(isCalibration && second && models.length === 0)
	) {
		throw new Error(
			"List planned main and worker provider/model IDs in models.",
		)
	}
	const path = values[key]
	if (!path) throw new Error(`Missing or invalid ${key}.`)
	const target = await realpath(resolve(ctx.cwd, path))
	const panel = await judges(ctx, second)
	const action = isCalibration
		? "Send blinded development proofs only"
		: "Send blinded proofs and trial answers and write grades.json"
	return {
		approval: `${action}?\n${JSON.stringify({ ...data, [key]: target }, null, 2)}\n${panel.label}\nJudging is billed separately from trial caps.`,
		models,
		name,
		panel,
		target,
	}
}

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
	const op = name === "run" ? launch(raw) : await grading(ctx, name, raw)
	const approved = await ctx.ui.confirm(
		`Approve paid Bench ${name}?`,
		`${JSON.stringify(ctx.cwd)}\n${op.approval}`,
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
