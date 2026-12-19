import { lstatSync, realpathSync } from "node:fs"
import { dirname, join, resolve } from "node:path"
import { fileURLToPath } from "node:url"

import { isRecord } from "@oh-my-pi/pi-utils/type-guards"

import { Profile } from "./profile.ts"
import { rpcState } from "./rpc.ts"
import { BUN, invoke } from "./sandbox.ts"
import { prepareCopy, requireOutput } from "./workspace.ts"

import type { JsonObject } from "../core.ts"
import type { Snapshot } from "../suite/profiles.ts"
import type { Broker, PricedBroker } from "./profile.ts"

type Discovery = { models: string[]; roles: Record<string, string> }
const isDiscovery = (value: unknown): value is Discovery =>
	isRecord(value) &&
	Array.isArray(value.models) &&
	value.models.every((model) => typeof model === "string") &&
	isRecord(value.roles) &&
	Object.values(value.roles).every((role) => typeof role === "string")
export const parseDiscovery = (text: string): Discovery => {
	const value: unknown = JSON.parse(text)
	if (!isDiscovery(value)) {
		throw new TypeError("invalid OMP profile discovery result")
	}
	return value
}

const insideSession = (path: string, sessions: string): boolean => {
	if (
		!path ||
		path.split("/").includes("..") ||
		!resolve(path).startsWith(`${realpathSync(sessions)}/`)
	) {
		return false
	}
	// OMP may not create the journal until its first message. Reject a
	// redirected target even if the last path components do not exist yet.
	let ancestor = resolve(path)
	while (!lstatSync(ancestor, { throwIfNoEntry: false })) {
		ancestor = dirname(ancestor)
	}
	return realpathSync(ancestor) === ancestor
}

const selectedTools = (
	state: JsonObject,
	expected: string[] | null,
): Set<string> => {
	const names = new Set<string>()
	if (!Array.isArray(state.dumpTools)) {
		throw new TypeError("omp did not report its runtime tools")
	}
	for (const tool of state.dumpTools) {
		if (!isRecord(tool) || typeof tool.name !== "string") {
			throw new Error("malformed runtime tool")
		}
		names.add(tool.name)
	}
	if (
		expected &&
		(expected.length !== names.size ||
			expected.some((tool) => !names.has(tool)))
	) {
		throw new Error(
			`runtime tools differ from requested roster: expected ${expected.join(",")}, observed ${[...names].sort().join(",")}`,
		)
	}
	return names
}

const readState = async (
	current: Profile,
	model: string,
	broker: Broker,
	models: string[],
): Promise<JsonObject> => {
	const token = broker.issue("0", models)
	try {
		current.writeModels(models, token)
		return await rpcState(
			current.command(model, broker.socket),
			dirname(current.agent),
		)
	} finally {
		current.revoke(broker, token)
	}
}

const probeState = async (
	current: Profile,
	model: string,
	broker: Broker,
	models: string[],
): Promise<Set<string>> => {
	const state = await readState(current, model, broker, models)
	const selected = isRecord(state.model) ? state.model : {}
	const provider =
		typeof selected.provider === "string"
			? selected.provider
			: JSON.stringify(selected.provider)
	const id =
		typeof selected.id === "string" ? selected.id : JSON.stringify(selected.id)
	const actual = `${provider}/${id}`
	if (actual !== model) {
		throw new Error(`omp selected ${actual}, expected ${model}`)
	}
	const path = state.sessionFile
	if (typeof path !== "string" || !insideSession(path, current.sessions)) {
		throw new Error(
			`omp selected session file ${JSON.stringify(path)}, expected a file under ${current.sessions}`,
		)
	}
	return selectedTools(state, current.tools)
}

export const preflight = async (
	root: string,
	built: Snapshot,
	model: string,
	{ broker, routing }: { broker: PricedBroker; routing: boolean },
): Promise<[string[], Record<string, string>]> => {
	const prepare = async (name: string, readOnly: boolean): Promise<Profile> => {
		const path = join(root, name)
		await prepareCopy({}, root, built, path)
		return new Profile(path, built, readOnly)
	}
	const current = await prepare("trial", false)
	const skill = built.installed ? built.skillFile(current.agent) : null
	const script = fileURLToPath(new URL("discovery.ts", import.meta.url))
	const modules = fileURLToPath(
		new URL("../../../node_modules", import.meta.url),
	)
	const view = current.view()
	const request = JSON.stringify({ model, skill, tools: current.tools })
	const result = await invoke([...BUN, script, request], {
		...view,
		ro: [current.overlay, script, modules],
	})
	const discovery = parseDiscovery(
		requireOutput(result, "OMP profile discovery"),
	)
	const models = [...new Set([model, ...discovery.models])].sort()
	const missing = models.filter((key) => !broker.priced(key))
	if (missing.length > 0) {
		throw new Error(
			`unavailable or unmeterable models: ${JSON.stringify(missing)}; check credentials, catalog pricing, thinking controls and required roles`,
		)
	}
	const tools = await probeState(current, model, broker, models)
	if (routing) {
		await probeState(await prepare("probe", true), model, broker, models)
	}
	return [models, tools.has("task") ? discovery.roles : {}]
}
