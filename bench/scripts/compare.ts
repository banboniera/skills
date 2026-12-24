import { lstatSync } from "node:fs"
import { join, resolve } from "node:path"

import { ARMS, fingerprint } from "./core.ts"
import { execute } from "./execute.ts"
import { inspectBatch, inspectDesign } from "./inspect.ts"
import { controls, flags } from "./options.ts"
import { headline } from "./results/markdown.ts"
import { build } from "./results/report.ts"
import { withSettings } from "./settings.ts"
import { openBatch } from "./snapshot.ts"
import { readDesign } from "./suite/design.ts"

import type { JsonObject } from "./core.ts"
import type { Execution } from "./execute.ts"
import type { Args, Request } from "./options.ts"
import type { Profiles, Settings } from "./settings.ts"
import type { Batch } from "./snapshot.ts"
import type { Ledger } from "./spend/ledger.ts"
import type { Gateway } from "./spend/meter.ts"
import type { Design } from "./suite/design.ts"

// Open the ledger only for commands that need it.
export type Context = { root: string; ledger: () => Ledger }

const spending = ["model", "cap", "budget"] as const
const scheduling = ["jobs", "reps", "seed"]

export const report = (out: string): void => {
	const data = build(out)
	console.log(headline(data).join("\n"))
	console.log(
		`Quality criterion: ${data.quality}; safeguards: ${data.safeguards}; selection: ${data.selection}; cost limit: ${data.cost}`,
	)
	console.log(`Details: ${join(out, "report.md")}`)
}

// A freeze and its later comparison must produce the same experiment.
const experiment = (base: Settings, design: Design): JsonObject => ({
	...base,
	profiles: {
		baseline: fingerprint(base.profiles.baseline),
		candidate: fingerprint(base.profiles.candidate),
	},
	design,
})

export const inspect = async (
	argv: string[],
	{ root, ledger }: Context,
): Promise<void> => {
	const args = flags(argv, [...ARMS, "suite"])
	const batch = openBatch(args.suite, root, (digest) =>
		ledger().registration(digest, true),
	)
	await inspectBatch(args, root, batch)
}

export const freeze = async (
	argv: string[],
	{ root, ledger }: Context,
): Promise<void> => {
	const args = flags(argv, [...ARMS, "design", ...spending], scheduling)
	const { design, count } = readDesign(args.design)
	const { plan } = controls(args, count)
	const built = await inspectDesign(args, root, design)
	await withSettings({ root, plan, built, design, cases: [] }, (base) => {
		console.log(ledger().freeze(args.candidate, experiment(base, design)))
	})
}

type Prepared = {
	base: Settings
	built: Profiles
	broker: Gateway
	request: Request
}
const approve = async (
	args: Args<"out">,
	{ suite, folder, digest, freeze: frozen }: Batch,
	{ base, built, broker, request }: Prepared,
	ledger: () => Ledger,
): Promise<number> => {
	const { plan, count: sessions, total } = request
	const { cases, routing = [], contract } = suite
	const index: Execution["index"] = {
		...base,
		...(frozen
			? { freeze_id: frozen.id, freeze_digest: frozen.digest }
			: undefined),
		cases: Object.fromEntries(cases.map((item) => [item.id, item])),
		routing,
		contract,
		split: frozen ? "confirm" : "dev",
		suite_digest: digest,
		out: resolve(args.out),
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

export const compare = async (
	argv: string[],
	{ root, ledger }: Context,
): Promise<number> => {
	const args = flags(
		argv,
		[...ARMS, "suite", ...spending, "out"],
		[...scheduling, "approve"],
	)
	const batch = openBatch(args.suite, root, (digest) =>
		ledger().registration(digest, false),
	)
	const { suite, design, freeze: frozen } = batch
	const { cases, routing = [] } = suite
	const request = controls(args, cases.length + routing.length)
	const { plan } = request
	// Reject control drift before inspecting any confirmation proofs.
	if (
		frozen &&
		Object.entries(plan).some(
			([key, value]) => frozen.experiment[key] !== value,
		)
	) {
		throw new Error("confirmation controls do not match the freeze")
	}
	const built = await inspectBatch(args, root, batch)
	if (lstatSync(args.out, { throwIfNoEntry: false })) {
		throw new Error("--out must be a new directory")
	}
	return withSettings(
		{ root, plan, built, design, cases },
		async (base, broker) => {
			if (frozen && fingerprint(experiment(base, design)) !== frozen.digest) {
				throw new Error("confirmation experiment does not match the freeze")
			}
			return approve(args, batch, { base, built, broker, request }, ledger)
		},
	)
}
