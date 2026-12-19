import { parseArgs } from "node:util"

import { validateUsage } from "./results/usage.ts"
import { modelId } from "./snapshot.ts"
import { Money } from "./spend/money.ts"

export type Args = Record<string, string | undefined>
export const required = (args: Args, name: string): string => {
	const value = args[name]
	if (!value?.trim()) throw new Error(`Missing --${name}`)
	return value
}
const defaultReps = 3
export type Controls = {
	model: string
	jobs: number
	reps: number
	seed: number
	cap: string
	budget: string
}

export const flags = (
	argv: string[],
	names: string[],
	optional: string[] = [],
): Args => {
	const options = Object.fromEntries(
		[...names, ...optional].map((name) => [name, { type: "string" as const }]),
	)
	const { values, tokens } = parseArgs({
		args: argv,
		options,
		tokens: true,
		strict: true,
		allowPositionals: false,
	})
	if (tokens.length !== Object.keys(values).length) {
		throw new Error("Specify each option only once")
	}
	for (const name of names) required(values, name)
	return values
}
export type Request = { plan: Controls; count: number; total: Money }
export const controls = (args: Args, items: number): Request => {
	const model = required(args, "model")
	if (!/^[^/\s,]+\/[^\s,]+$/u.test(model) || model !== modelId(model)) {
		throw new Error("specify an exact provider/model")
	}
	const reps = Number(args.reps ?? defaultReps)
	const jobs = Number(args.jobs ?? 2)
	const seed = Number(args.seed ?? 0)
	const count = 2 * reps * items
	if (
		![reps, jobs, seed, count].every((n) => Number.isSafeInteger(n)) ||
		reps < 1 ||
		jobs < 1 ||
		args.seed === ""
	) {
		throw new Error(
			"expected positive integer reps and jobs and an integer seed",
		)
	}
	const cap = Money.parse(args.cap)
	const budget = Money.parse(args.budget)
	if (!cap.compare(Money.zero) || !budget.compare(Money.zero)) {
		throw new Error("expected a positive USD amount")
	}
	const total = cap.mul(Money.parse(count))
	if (budget.compare(total) < 0) {
		throw new Error(
			`budget of USD ${budget.toString()} cannot cover ${count} sessions at USD ${cap.toString()} (USD ${total.toString()})`,
		)
	}
	return {
		plan: {
			model,
			reps,
			jobs,
			seed,
			cap: cap.toString(),
			budget: budget.toString(),
		},
		count,
		total,
	}
}

export const printUsage = (argv: string[]): void => {
	const paths = flags(argv, ["report", "usage"])
	const usage = validateUsage(
		required(paths, "report"),
		required(paths, "usage"),
	)
	console.log(JSON.stringify(usage, null, 2))
}
export const comparisonFlags = (command: string, argv: string[]): Args => {
	const inputs = ["baseline", "candidate"]
	const paid = ["model", "cap", "budget"]
	const options = ["jobs", "reps", "seed"]
	if (command === "inspect") return flags(argv, [...inputs, "suite"])
	if (command === "freeze") {
		return flags(argv, [...inputs, "design", ...paid], options)
	}
	return flags(
		argv,
		[...inputs, "suite", ...paid, "out"],
		[...options, "approve"],
	)
}
