import { expect, test } from "bun:test"
import { mkdtemp, rm, symlink } from "node:fs/promises"
import { tmpdir } from "node:os"
import { resolve } from "node:path"

import bench from "../bench.ts"
import { outputLines } from "../bench/job.ts"

import type {
	ExtensionAsyncJobRunContext,
	ExtensionCommandContext,
	RegisteredCommand,
} from "@oh-my-pi/pi-coding-agent"

const root = Bun.fileURLToPath(new URL("../../../bench", import.meta.url))
const pair = {
	baseline: `${root}/profiles/base.json`,
	candidate: `${root}/profiles/author.json`,
	suite: `${root}/fixtures/development/suite.json`,
}
const plan = {
	...pair,
	budget: "1.20",
	cap: "0.10",
	jobs: 1,
	model: "scripted/trial",
	out: "unused",
	reps: 1,
	seed: 0,
}
const receipt = "a".repeat(64)

type Run = (job: ExtensionAsyncJobRunContext) => Promise<string>

type Session = {
	messages: string[]
	approvals: { details: string; title: string }[]
	jobs: Run[]
	submit: (text: string) => Promise<void>
}
const session = (overrides = {}): Session => {
	const messages: string[] = []
	const approvals: { details: string; title: string }[] = []
	const jobs: Run[] = []
	const commands = new Map<string, RegisteredCommand["handler"]>()
	bench({
		registerCommand: (name, spec) => {
			commands.set(name, spec.handler)
		},
		async sendUserMessage(text) {
			if (typeof text !== "string") throw new TypeError("expected text")
			messages.push(text)
		},
	})
	const ctx = {
		agent: { kind: "main" },
		cwd: import.meta.dir,
		hasUI: true,
		mode: "tui",
		startAsyncJob(_name: string, run: Run): string {
			jobs.push(run)
			return "bench-test"
		},
		ui: {
			async confirm(title: string, details: string): Promise<boolean> {
				approvals.push({ details, title })
				return false
			},
			notify: (text: string): void => {
				messages.push(text)
			},
		},
		...overrides,
	}
	const submit = async (text: string): Promise<void> => {
		const command = commands.get("bench")
		if (!command) throw new Error("Missing bench command")
		// eslint-disable-next-line @typescript-eslint/no-unsafe-type-assertion -- partial ExtensionCommandContext test double
		await command(text, ctx as unknown as ExtensionCommandContext)
	}
	return { approvals, jobs, messages, submit }
}

test("progress keeps empty lines, split CRLF, UTF-8 and a final partial line", async () => {
	const bytes = new TextEncoder().encode("\uFEFFfirst\r\n\ncafé\rnext\nlast")
	const stream = new ReadableStream<Uint8Array<ArrayBuffer>>({
		start(controller): void {
			for (const byte of bytes) controller.enqueue(Uint8Array.of(byte))
			controller.close()
		},
	})
	await expect(Array.fromAsync(outputLines(stream))).resolves.toStrictEqual([
		"\uFEFFfirst",
		"",
		"café",
		"next",
		"last",
	])
})

test.each([
	"",
	'interpret "a b"',
	`/bench --run ${JSON.stringify({ ...plan, receipt })}`,
	"look at $1\n--grade {}",
])("delivers the workflow without launching jobs for %j", async (query) => {
	const { submit, jobs, messages, approvals } = session()
	await submit(query)
	const prompt = messages.at(-1)
	expect(prompt).toContain(`${root}/references/trials.md`)
	expect(prompt).toContain("before creating or opening independent cases")
	expect(prompt).toEndWith(`Request: ${query}`)
	expect(jobs).toHaveLength(0)
	expect(approvals).toHaveLength(0)
})

test("only inspection and preflight can start without an operator UI", async () => {
	const { submit, approvals, jobs } = session({ hasUI: false, mode: "rpc" })
	await submit(`--inspect ${JSON.stringify(pair)}`)
	await submit(`--compare ${JSON.stringify(plan)}`)
	await expect(submit("--unknown {}")).rejects.toThrow("Use --inspect")
	expect(approvals).toHaveLength(0)
	expect(jobs).toHaveLength(2)
})

test("rejects extra approval flags, missing control values and malformed receipts", async () => {
	const { submit, approvals, jobs } = session()
	const extras = [{ approve: receipt }, { app: receipt }, { receipt }]
	await Promise.all(
		extras.map(async (extra) =>
			expect(
				submit(`--compare ${JSON.stringify({ ...plan, ...extra })}`),
			).rejects.toThrow("Unexpected option"),
		),
	)
	await expect(
		submit(`--run ${JSON.stringify({ ...plan, budget: undefined, receipt })}`),
	).rejects.toThrow("budget")
	await expect(
		submit(`--run ${JSON.stringify({ ...plan, receipt: "short" })}`),
	).rejects.toThrow("receipt")
	expect(jobs).toHaveLength(0)
	expect(approvals).toHaveLength(0)
})

test("judging requires an explicit reviewer role and planned calibration models before approval", async () => {
	const { submit, approvals, jobs } = session()
	await expect(
		submit('--grade {"out":"run","second":"vendor/model"}'),
	).rejects.toThrow("@role")
	const invalidModels = [undefined, [], ["@worker"], ["vendor/model", null]]
	await Promise.all(
		invalidModels.map(async (models) =>
			expect(
				submit(
					`--calibrate ${JSON.stringify({ suite: pair.suite, second: "@critic", models })}`,
				),
			).rejects.toThrow("provider/model"),
		),
	)
	expect(approvals).toHaveLength(0)
	expect(jobs).toHaveLength(0)
})

test("the full receipt and controls require fresh operator approval on every launch", async () => {
	const { submit, approvals, jobs } = session()
	const controls = { ...plan, receipt }
	const command = `--run ${JSON.stringify(controls)}`
	await submit(command)
	await submit(command)
	expect(approvals).toHaveLength(2)
	expect(approvals[0]?.details).toContain(JSON.stringify(controls, null, 2))
	expect(jobs).toHaveLength(0)
})

test.each([
	{ mode: "rpc" },
	{ agent: { kind: "sub" } },
	{ hasUI: false },
	{
		sessionModes: {
			getState: (): { plan: { status: string } } => ({
				plan: { status: "active" },
			}),
		},
	},
])("cannot authorize spending in %j", async (options) => {
	const { submit, jobs, approvals } = session(options)
	const commands = [
		`--run ${JSON.stringify({ ...plan, receipt })}`,
		'--calibrate {"suite":"suite.json"}',
		'--grade {"out":"run"}',
	]
	await Promise.all(
		commands.map(async (text) =>
			expect(submit(text)).rejects.toThrow("require"),
		),
	)
	expect(jobs).toHaveLength(0)
	expect(approvals).toHaveLength(0)
})

test("a real inspection runs offline from another project, passes paths literally and reports progress", async () => {
	const cwd = await mkdtemp(resolve(tmpdir(), "project-"))
	try {
		const suite = "$(false) ; --approve=not-a-flag"
		await symlink(pair.suite, resolve(cwd, suite))
		await Bun.write(
			resolve(cwd, "bunfig.toml"),
			'preload = ["./unexpected-preload.ts"]',
			{ createPath: false },
		)
		await Bun.write(
			resolve(cwd, "unexpected-preload.ts"),
			'throw new Error("Untrusted project preload")',
			{ createPath: false },
		)
		const { submit, jobs, approvals, messages } = session({ cwd })
		await submit(`--inspect ${JSON.stringify({ ...pair, suite })}`)
		expect(messages[0]).toContain("proc://bench-test")
		const progress: string[] = []
		const [run] = jobs
		if (!run) throw new Error("Inspection not started")
		const result = await run({
			jobId: "bench-test",
			isShutdown: () => false,
			signal: new AbortController().signal,
			async reportProgress(text) {
				progress.push(text)
			},
		})
		expect(result).toContain("checks verified on proof states")
		expect(progress.join("\n")).toContain("Baseline -> candidate")
		expect(approvals).toHaveLength(0)
	} finally {
		await rm(cwd, { force: true, recursive: true })
	}
})

test("cancellation interrupts an inspection at the first progress update", async () => {
	const { submit, jobs } = session()
	await submit(`--inspect ${JSON.stringify(pair)}`)
	const controller = new AbortController()
	const [run] = jobs
	if (!run) throw new Error("Inspection not started")
	await expect(
		run({
			jobId: "bench-test",
			isShutdown: () => false,
			signal: controller.signal,
			async reportProgress() {
				controller.abort(new Error("operator cancelled"))
			},
		}),
	).rejects.toThrow("operator cancelled")
})
