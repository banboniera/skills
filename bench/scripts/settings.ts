import { join, resolve } from "node:path"

import { isRecord } from "@oh-my-pi/pi-utils/type-guards"

import { boundMethod } from "./bounds.ts"
import { ARMS, fingerprint, readJson } from "./core.ts"
import { unitFor, VERSION } from "./results/run-index.ts"
import { preflight } from "./runner/preflight.ts"
import { Gateway } from "./spend/meter.ts"
import { treeDigest } from "./suite/tree.ts"

import type { Arm, JsonObject } from "./core.ts"
import type { Controls } from "./options.ts"
import type { RunIndex } from "./results/run-index.ts"
import type { SuiteCase } from "./suite/cases.ts"
import type { Design } from "./suite/design.ts"
import type { Snapshot } from "./suite/profiles.ts"

const versionTimeout = 15_000
export type Profiles = Record<Arm, Snapshot>
type Models = Record<Arm, string[]>
const version = (): string => {
	const install = resolve(import.meta.dir, "../..")
	const sdk = readJson(
		join(install, "node_modules/@oh-my-pi/pi-coding-agent/package.json"),
	).version
	const { dependencies } = readJson(join(install, "package.json"))
	if (!isRecord(dependencies)) throw new Error("Missing Bench dependency pins")
	const expected = dependencies["@oh-my-pi/pi-coding-agent"]
	if (typeof sdk !== "string" || typeof expected !== "string") {
		throw new TypeError("Missing Bench dependency pins")
	}
	const result = Bun.spawnSync(["omp", "--version"], {
		timeout: versionTimeout,
	})
	const cli = result.stdout.toString().trim()
	if (!result.success || cli !== `omp/${sdk}` || sdk !== expected) {
		throw new Error(
			`Bench requires matching OMP CLI and SDK ${expected}; found CLI ${cli}, SDK ${sdk}`,
		)
	}
	return cli
}

export type Settings = Controls &
	Pick<RunIndex, "roles" | "installed" | "unit"> & {
		index_version: typeof VERSION
		models: Models
		profiles: Record<Arm, JsonObject>
	} & JsonObject
type Setup = {
	root: string
	plan: Controls
	built: Profiles
	design: Design
	cases: SuiteCase[]
}
type Routes = Pick<Settings, "models" | "roles">
const routes = async (
	{ root, plan, built, design, cases }: Setup,
	broker: Gateway,
): Promise<Routes> => {
	const models: Models = { baseline: [], candidate: [] }
	const roles: Routes["roles"] = { baseline: {}, candidate: {} }
	const checks = ARMS.map((arm) => ({
		arm,
		result: preflight(join(root, arm), built[arm], plan.model, {
			broker,
			routing: Boolean(design.routing),
		}),
	}))
	// Let both arms stop using the gateway before reporting either failure.
	await Promise.allSettled(checks.map(async ({ result }) => result))
	for (const { arm, result } of checks) {
		const [scope, dispatch] = await result
		models[arm] = scope
		roles[arm] = dispatch
		console.log(`${arm} proposed roles: ${JSON.stringify(dispatch)}`)
		const available = Object.keys(dispatch).length
		for (const item of cases) {
			if ((item.required_workers?.[arm] ?? 0) > available) {
				throw new Error(
					`${item.id}: insufficient dispatchable roles in ${arm}; check task tool, agents and modelRoles`,
				)
			}
		}
	}
	return { models, roles }
}
const settings = async (
	setup: Setup,
	broker: Gateway,
	ompVersion: string,
): Promise<Settings> => {
	const { built, plan, design } = setup
	const { models, roles } = await routes(setup, broker)
	const { baseline: a, candidate: b } = built
	const lock = Bun.fileURLToPath(new URL("../../bun.lock", import.meta.url))
	return {
		...plan,
		index_version: VERSION,
		models,
		model_bindings: Object.fromEntries(
			[...new Set([...models.baseline, ...models.candidate])].map((id) => [
				id,
				broker.binding(id),
			]),
		),
		roles,
		omp_version: ompVersion,
		directories: { baseline: a.directories, candidate: b.directories },
		profiles: { baseline: a.manifest(), candidate: b.manifest() },
		installed: { baseline: a.installed, candidate: b.installed },
		unit: unitFor(design.skill),
		stopping_rule: "one fixed batch; no interim decisions",
		statistical_method: boundMethod(design.contract),
		engine: fingerprint([
			Bun.version,
			treeDigest(import.meta.dir),
			treeDigest(lock),
		]),
	}
}

/** Run preflight, then keep its gateway open until `use` finishes. */
export const withSettings = async <T>(
	setup: Setup,
	use: (base: Settings, gateway: Gateway) => T | Promise<T>,
): Promise<T> => {
	const ompVersion = version()
	const broker = await Gateway.open(
		join(setup.root, "gateway.sock"),
		join(setup.root, "gateway.log"),
	)
	try {
		return await use(await settings(setup, broker, ompVersion), broker)
	} finally {
		await broker.close()
	}
}
