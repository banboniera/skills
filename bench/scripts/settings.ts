import { join, resolve } from "node:path"

import { isRecord } from "@oh-my-pi/pi-utils/type-guards"

import { ARMS, fingerprint, readJson } from "./core.ts"
import { VERSION } from "./results/run-index.ts"
import { preflight } from "./runner/session.ts"
import { treeDigest } from "./suite/suite.ts"

import type { Arm, JsonObject } from "./core.ts"
import type { Controls } from "./options.ts"
import type { Gateway } from "./spend/meter.ts"
import type { Design } from "./suite/design.ts"
import type { Snapshot } from "./suite/profiles.ts"
import type { SuiteCase } from "./suite/suite.ts"

const versionTimeout = 15_000
export type Profiles = Record<Arm, Snapshot>
export type Models = Record<Arm, string[]>
export const version = (): string => {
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

export type Settings = Controls & {
	models: Models
	profiles: Record<Arm, JsonObject>
} & JsonObject
type Setup = {
	root: string
	plan: Controls
	built: Profiles
	broker: Gateway
	design: Design
	ompVersion: string
	cases: SuiteCase[]
}
type Routes = { models: Models; roles: Record<Arm, Record<string, string>> }
const routes = async ({
	root,
	plan,
	built,
	broker,
	design,
	cases,
}: Setup): Promise<Routes> => {
	const models: Models = { baseline: [], candidate: [] }
	const roles: Record<Arm, Record<string, string>> = {
		baseline: {},
		candidate: {},
	}
	for (const arm of ARMS) {
		const [scope, dispatch] = await preflight(
			join(root, arm),
			built[arm],
			plan.model,
			{ broker, routing: Boolean(design.routing) },
		)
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
export const settings = async (setup: Setup): Promise<Settings> => {
	const { built, plan, broker, design, ompVersion } = setup
	const { models, roles } = await routes(setup)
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
		unit: design.skill
			? { name: design.skill, kind: "skill" }
			: { name: "profile", kind: "profile" },
		stopping_rule: "one fixed batch; no interim decisions",
		statistical_method: design.contract.bound ?? "chernoff",
		engine: fingerprint([
			Bun.version,
			treeDigest(import.meta.dir),
			treeDigest(lock),
		]),
	}
}
