// Exercise the compiled OMP extension loader and judge API without network or credentials.
import { afterEach, beforeEach, expect, test } from "bun:test"
import {
	copyFileSync,
	cpSync,
	mkdirSync,
	mkdtempSync,
	readFileSync,
	rmSync,
	symlinkSync,
	writeFileSync,
} from "node:fs"
import { tmpdir } from "node:os"
import { join, resolve } from "node:path"

import { isRecord } from "@oh-my-pi/pi-utils/type-guards"

import { readJson, saveJson } from "../../../bench/scripts/core.ts"
import { VERSION } from "../../../bench/scripts/results/run-index.ts"
import { argv } from "../../../bench/scripts/runner/sandbox.ts"
import { approvedIndex } from "../../../bench/tests/fixture.ts"
import { outputLines } from "../bench/job.ts"

import type { JsonObject } from "../../../bench/scripts/core.ts"

const extension = resolve(import.meta.dir, "..")
const bench = resolve(extension, "../../bench")
const timeout = 15_000
let root: string
let run: string

beforeEach(() => {
	root = mkdtempSync(join(tmpdir(), "bench-omp-"))
	const ext = join(root, "omp/extensions")
	mkdirSync(join(ext, "tests"), { recursive: true })
	for (const name of ["bench.ts", "bench.md", "tests/bench-provider.ts"]) {
		copyFileSync(join(extension, name), join(ext, name))
	}
	cpSync(join(extension, "bench"), join(ext, "bench"), { recursive: true })
	mkdirSync(join(root, "profile/extensions"), { recursive: true })
	symlinkSync(join(ext, "bench.ts"), join(root, "profile/extensions/bench.ts"))
	symlinkSync(bench, join(root, "bench"))
	run = join(root, "run/runs/hello/candidate-1")
	mkdirSync(run, { recursive: true })
	const hello = {
		prompt: "Private-skill. What color?",
		expectations: ["Says blue"],
		reference: { answer: "blue" },
		wrong: [{ answer: "red" }],
	}
	saveJson(
		join(root, "run/index.json"),
		approvedIndex({
			index_version: VERSION,
			split: "dev",
			cases: { hello },
			reps: 1,
			unit: { kind: "skill", name: "private-skill" },
			model: "trial/main",
		}),
	)
	saveJson(join(run, "result.json"), {
		case: "hello",
		arm: "candidate",
		rep: 1,
		status: "done",
	})
	writeFileSync(join(run, "final.md"), "My answer: blue.")
})

afterEach(() => {
	rmSync(root, { force: true, recursive: true })
})

const prompt = async (
	child: Bun.PipedSubprocess,
	message: string,
): Promise<JsonObject | undefined> => {
	await child.stdin.write(`${JSON.stringify({ type: "prompt", message })}\n`)
	await child.stdin.flush()
	let last: JsonObject | undefined
	for await (const line of outputLines(child.stdout)) {
		if (last) continue
		const frame: unknown = JSON.parse(line)
		if (!isRecord(frame)) throw new Error("Invalid RPC frame")
		if (frame.type === "agent_end" || frame.type === "extension_error") {
			last = frame
			await child.stdin.end()
		}
	}
	return last
}

type Request = [string, string, unknown]
const invoke = async (
	message: string,
	judge = "reviewer",
): Promise<Request[]> => {
	const profile = join(root, "profile")
	writeFileSync(
		join(profile, "config.yml"),
		`modelRoles:\n  judge: scripted/${judge}\nretry:\n  fallbackChains:\n    judge: ["scripted/broken@other"]\ndev:\n  autoqa: false\n`,
	)
	const command = [
		"omp",
		"--mode",
		"rpc",
		"--offline",
		"--no-session",
		"--no-extensions",
		"--no-skills",
		"-e",
		"omp/extensions/tests/bench-provider.ts",
		"-e",
		"profile/extensions/bench.ts",
		"--model",
		"scripted/operator",
	]
	const cmd = argv(command, {
		cwd: root,
		rw: [root],
		ro: [join(bench, "scripts")],
		env: { PI_CODING_AGENT_DIR: profile },
	})
	const child = Bun.spawn(cmd, {
		stdin: "pipe",
		stdout: "pipe",
		stderr: "pipe",
		timeout: 12_000,
		killSignal: "SIGKILL",
	})
	try {
		const [code, errors, last] = await Promise.all([
			child.exited,
			child.stderr.text(),
			prompt(child, message),
		])
		expect(code, errors).toBe(0)
		expect(last?.type, JSON.stringify(last)).toBe("agent_end")
	} finally {
		if (child.exitCode === null && child.signalCode === null) {
			child.kill("SIGKILL")
		}
	}
	return readFileSync(join(root, "requests"), "utf8")
		.trim()
		.split("\n")
		.map((line): Request => {
			const row: unknown = JSON.parse(line)
			if (
				!Array.isArray(row) ||
				typeof row[0] !== "string" ||
				typeof row[1] !== "string"
			) {
				throw new TypeError("Invalid fixture request")
			}
			return [row[0], row[1], row[2]]
		})
}

test(
	"linked extension delivers the request and original reference locations",
	async () => {
		const requests = await invoke('/bench interpret "two words"')
		const [first] = requests
		if (!first) throw new Error("Missing operator request")
		const messages: unknown = JSON.parse(first[1])
		if (
			!Array.isArray(messages) ||
			!isRecord(messages[0]) ||
			!Array.isArray(messages[0].content)
		) {
			throw new Error("Invalid operator request")
		}
		const text = messages[0].content
			.map((block: unknown) => {
				if (!isRecord(block) || typeof block.text !== "string") {
					throw new Error("Expected a text block")
				}
				return block.text
			})
			.join("\n")
		expect(text).toContain(join(root, "bench/references/trials.md"))
		expect(text).toContain('Request: interpret "two words"')
	},
	timeout,
)

test(
	"the OMP session sends only blinded proof and trial answers to the approved judge",
	async () => {
		const requests = await invoke("/grade-fixture")
		const states = requests
			.filter(([model]) => model === "reviewer")
			.map(([, body]) => body)
		expect(states).toHaveLength(3)
		expect(states.join("\n")).not.toMatch(/private-skill|candidate/iu)
		expect(states.at(-1)).toContain("My answer: blue.")
		const { expectations } = readJson(join(run, "grades.json"))
		if (!Array.isArray(expectations)) {
			throw new TypeError("Missing judge verdict")
		}
		const scores: unknown[] = expectations
		const [score] = scores
		if (!isRecord(score)) throw new Error("Invalid judge verdict")
		expect(score.passed).toBe(true)
		expect(score.judge).toBe("scripted/reviewer")
	},
	timeout,
)

test(
	"a broken judge never falls back to another upstream or the session model",
	async () => {
		const requests = await invoke("/grade-fixture", "broken@first")
		const proofs = requests.filter(([, body]) => body.includes("final_answer"))
		expect(proofs.length).toBeGreaterThan(0)
		for (const [model, , routing] of proofs) {
			expect(model).toBe("broken")
			expect(routing).toMatchObject({ openRouterRouting: { only: ["first"] } })
		}
		expect(readJson(join(run, "grades.json"))).toMatchObject({
			expectations: [{ passed: null }],
		})
	},
	timeout,
)
