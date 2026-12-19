import { mkdirSync, writeFileSync } from "node:fs"
import { join } from "node:path"
import process from "node:process"

import { saveJson } from "../scripts/core.ts"
import { runTrial } from "../scripts/runner/session.ts"
import { Snapshot } from "../scripts/suite/profiles.ts"

import type { JsonObject } from "../scripts/core.ts"
import type { Trial } from "../scripts/runner/session.ts"

type ProofInput = {
	overlay?: string
	session?: string
	fails?: string[]
}
export type FixtureCase = {
	id: string
	kind: string
	checks: { name: string; run: string }[]
	reference: ProofInput
	wrong: ProofInput[]
} & JsonObject

export const fixture = (
	root: string,
): { item: FixtureCase; suiteDir: string; built: Snapshot } => {
	const suiteDir = join(root, "suite")
	for (const [name, value] of Object.entries({
		good: "fixed",
		wrong: "broken",
	})) {
		mkdirSync(join(suiteDir, name), { recursive: true })
		writeFileSync(join(suiteDir, name, "answer.txt"), value)
	}
	writeFileSync(join(root, "policy.md"), "repo guidance")
	const spec = join(root, "profile.json")
	saveJson(spec, { files: { "project/dir/AGENTS.md": "policy.md" } })
	const built = new Snapshot(spec, join(root, "arm"), null)
	const item: FixtureCase = {
		id: "example",
		kind: "target",
		checks: [{ name: "fixed result", run: 'test "$(cat answer.txt)" = fixed' }],
		reference: { overlay: "good" },
		wrong: [{ overlay: "wrong" }],
	}
	return { item, suiteDir, built }
}

// A real sandbox and RPC process with an offline provider and fixed accounting.
export const withLauncher = async <T>(
	root: string,
	launcher: string,
	run: (socketPath: string) => Promise<T>,
): Promise<T> => {
	writeFileSync(join(root, "omp"), launcher, { mode: 0o700 })
	const socket = join(root, "meter.sock")
	const server = Bun.listen({
		unix: socket,
		socket: {
			data(peer) {
				peer.end()
			},
		},
	})
	const previous = process.env.PATH
	process.env.PATH = `${root}:${String(previous)}`
	try {
		return await run(socket)
	} finally {
		if (previous === undefined) delete process.env.PATH
		else process.env.PATH = previous
		server.stop(true)
	}
}

export const simulate = async (
	root: string,
	launcher: string,
	trial: Trial,
	{
		settle,
		cost = "0.12",
	}: { settle: (charge: string) => void; cost?: string | null | Error },
): ReturnType<typeof runTrial> =>
	withLauncher(root, launcher, async (socket) => {
		const broker = {
			socket,
			issue: (): string => "trial-token",
			exhausted: (): boolean => false,
			revoke: (): string | null => {
				if (Error.isError(cost)) throw cost
				return cost
			},
		}
		return runTrial(trial, broker, settle)
	})
