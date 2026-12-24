import { parseArgs } from "node:util"

import { modelId } from "./models.ts"
import { Money } from "./spend/money.ts"

type Values = Record<string, string | undefined>
// Named flags are present and nonblank. Any other flag may be missing.
export type Args<Name extends string> = Values & Record<Name, string>

const defaultReps = 3
export type Controls = {
	model: string
	jobs: number
	reps: number
	seed: number
	cap: string
	budget: string
}

const assertRequired: <Name extends string>(
	values: Values,
	names: readonly Name[],
) => asserts values is Args<Name> = (values, names) => {
	for (const name of names) {
		if (!values[name]?.trim()) throw new Error(`Missing --${name}`)
	}
}

export const flags = <Name extends string>(
	argv: string[],
	names: readonly Name[],
	optional: readonly string[] = [],
): Args<Name> => {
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
	const args: Values = values
	assertRequired(args, names)
	return args
}
export type Request = { plan: Controls; count: number; total: Money }
export const controls = (
	args: Args<"model" | "cap" | "budget">,
	items: number,
): Request => {
	const { model } = args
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
