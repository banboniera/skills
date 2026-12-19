import { lstatSync } from "node:fs"
import { join, resolve } from "node:path"

import { fingerprint } from "./core.ts"
import { execute } from "./execute.ts"
import { inspect } from "./inspect.ts"
import { controls, required } from "./options.ts"
import { settings, version } from "./settings.ts"
import { select } from "./snapshot.ts"
import { Gateway } from "./spend/meter.ts"

import type { Args, Request } from "./options.ts"
import type { Profiles, Settings } from "./settings.ts"
import type { Batch, Selection } from "./snapshot.ts"
import type { Ledger } from "./spend/ledger.ts"

type Comparison = {
	command: string
	args: Args
	root: string
	ledger: () => Ledger
	report: (path: string) => void
}
type Prepared = {
	base: Settings
	built: Profiles
	broker: Gateway
	request: Request
}
const approve = async (
	{ args, ledger, report }: Comparison,
	{ suite, folder, digest, freeze }: Batch,
	{ base, built, broker, request }: Prepared,
): Promise<number> => {
	const { plan, count: sessions, total } = request
	const { cases, routing = [], contract } = suite
	const index = {
		...base,
		...(freeze
			? { freeze_id: freeze.id, freeze_digest: freeze.digest }
			: undefined),
		cases: Object.fromEntries(cases.map((item) => [item.id, item])),
		routing,
		contract,
		split: freeze ? "confirm" : "dev",
		suite_digest: digest,
		out: resolve(required(args, "out")),
	}
	const receipt = fingerprint(index)
	console.log(
		`${plan.model}: ${sessions} sessions, ${plan.reps} repetitions; USD ${plan.cap}/session, USD ${total.toString()} reserved at launch. Not a provider billing limit. Grading excluded.`,
	)
	console.log(JSON.stringify(contract))
	if (args.approve === undefined) {
		console.log(`Receipt: ${receipt}`)
		return 0
	}
	if (args.approve !== receipt) {
		throw new Error("receipt mismatch; inspect and approve a fresh comparison")
	}
	const status = await execute({
		index,
		receipt,
		db: ledger(),
		built,
		broker,
		suiteDir: folder,
	})
	report(index.out)
	return status
}

// Reject control drift before inspecting any confirmation proofs.
const planComparison = ({
	command,
	args,
	root,
	ledger,
}: Comparison): { selection: Selection; request: Request | null } => {
	const selection = select(
		command,
		required(args, command === "freeze" ? "design" : "suite"),
		root,
		ledger,
	)
	const freeze = selection.batch?.freeze
	const request = command === "inspect" ? null : controls(args, selection.count)
	if (
		freeze &&
		request &&
		Object.entries(request.plan).some(
			([key, value]) => freeze.experiment[key] !== value,
		)
	) {
		throw new Error("confirmation controls do not match the freeze")
	}
	return { selection, request }
}

export const compare = async (input: Comparison): Promise<number> => {
	const { args, root, ledger } = input
	const { selection, request } = planComparison(input)
	const built = await inspect(args, root, selection)
	if (!request) return 0
	const { batch, design } = selection
	if (
		batch &&
		lstatSync(required(args, "out"), { throwIfNoEntry: false }) !== undefined
	) {
		throw new Error("--out must be a new directory")
	}
	const ompVersion = version()
	const broker = await Gateway.open(
		join(root, "gateway.sock"),
		join(root, "gateway.log"),
	)
	try {
		const base = await settings({
			root,
			plan: request.plan,
			built,
			broker,
			design,
			ompVersion,
			cases: batch?.suite.cases ?? [],
		})
		if (!batch || batch.freeze) {
			const experiment = {
				...base,
				profiles: {
					baseline: fingerprint(base.profiles.baseline),
					candidate: fingerprint(base.profiles.candidate),
				},
				design,
			}
			if (!batch) {
				console.log(ledger().freeze(required(args, "candidate"), experiment))
				return 0
			}
			if (fingerprint(experiment) !== batch.freeze?.digest) {
				throw new Error("confirmation experiment does not match the freeze")
			}
		}
		return await approve(input, batch, { base, built, broker, request })
	} finally {
		await broker.close()
	}
}
