import { expect } from "bun:test"
import { mkdtempSync } from "node:fs"
import { tmpdir } from "node:os"
import { join } from "node:path"
import process from "node:process"

import { fingerprint } from "../scripts/core.ts"
import { Ledger } from "../scripts/spend/ledger.ts"

import type { Contract, JsonObject } from "../scripts/core.ts"
import type { Suite } from "../scripts/suite/suite.ts"

export const present = <T>(value: T | null | undefined): T => {
	if (value === null || value === undefined) {
		throw new Error("Missing fixture value")
	}
	return value
}

export const approvedIndex = (index: JsonObject): JsonObject => ({
	...index,
	plan: "0123456789ab",
	receipt: fingerprint(index),
})

const cli = Bun.fileURLToPath(new URL("../scripts/bench.ts", import.meta.url))
export const devSuite = (contract: Contract): Suite => ({
	contract: { ...contract },
	cases: ["target", "control"].map((kind) => ({
		id: kind,
		kind,
		family: kind,
		prompt: "What should we edit?",
		max_time: "30s",
		expectations: ["asks for the file"],
		reference: { answer: "Which file?" },
		wrong: [{ answer: "None" }],
	})),
})
export const sandbox = (): string => mkdtempSync(join(tmpdir(), "bench-test-"))
export const ledger = (root: string): Ledger =>
	new Ledger(join(root, "omp-trials/ledger.db"))
export const importEnvironment = (root: string, home: string): unknown => {
	const child = Bun.spawnSync(
		[
			process.execPath,
			"--no-install",
			"--no-env-file",
			"-e",
			`import ${JSON.stringify(cli)}; console.log(JSON.stringify([Bun.env.BENCH_CANARY, Bun.env.XDG_STATE_HOME]))`,
		],
		{ cwd: root, env: { HOME: home, PATH: process.env.PATH } },
	)
	expect(child.exitCode, child.stderr.toString()).toBe(0)
	return JSON.parse(child.stdout.toString())
}
const failure = (
	code: number,
	stdout: string,
	stderr: string,
	error: RegExp,
): string => {
	expect(code, stdout).not.toBe(0)
	expect(stderr).toMatch(error)
	expect(stdout).not.toContain("Receipt:")
	return stderr
}
export type Invoke = (
	args: string[],
	error?: RegExp,
	preferLocal?: boolean,
) => Promise<string>
export const command =
	(root: string, home: string): Invoke =>
	async (args, error, preferLocal) => {
		const path = preferLocal
			? `${root}:${process.env.PATH || ""}`
			: process.env.PATH
		const child = Bun.spawn(
			[process.execPath, "--no-install", "--no-env-file", cli, ...args],
			{
				cwd: root,
				env: {
					PATH: path,
					HOME: home,
					PI_CODING_AGENT_DIR: home,
					XDG_STATE_HOME: root,
				},
				stdout: "pipe",
				stderr: "pipe",
				timeout: 45_000,
			},
		)
		const [stdout, stderr, code] = await Promise.all([
			child.stdout.text(),
			child.stderr.text(),
			child.exited,
		])
		if (error) return failure(code, stdout, stderr, error)
		expect(code, `${stdout}\n${stderr}`).toBe(0)
		return stdout.trim()
	}
