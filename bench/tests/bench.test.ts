import { afterEach, beforeEach, expect, test } from "bun:test"
import {
	existsSync,
	mkdirSync,
	readFileSync,
	rmSync,
	symlinkSync,
	writeFileSync,
} from "node:fs"
import { join } from "node:path"

import { isRecord } from "@oh-my-pi/pi-utils/type-guards"

import { readJson, saveJson } from "../scripts/core.ts"
import { schedule } from "../scripts/execute.ts"
import { load, VERSION } from "../scripts/results/run-index.ts"
import { Money } from "../scripts/spend/money.ts"
import {
	designFor,
	feasibility,
	panelDigest,
	readDesign,
} from "../scripts/suite/design.ts"
import { difference, pair, Snapshot } from "../scripts/suite/profiles.ts"
import {
	command,
	devSuite,
	importEnvironment,
	ledger,
	present,
	sandbox,
} from "./fixture.ts"

import type { Invoke } from "./fixture.ts"

let invoke: Invoke
const model = "trial/primary"
const contract = {
	behavior: "Return the correct answer",
	min_effect: 0.1,
	max_cost_ratio: 1.5,
}
let a: string,
	b: string,
	design: string,
	home: string,
	out: string,
	root: string,
	suite: string
let data: ReturnType<typeof devSuite>, inputs: string[]
const plan = [
	"--model",
	model,
	"--reps",
	"1",
	"--jobs",
	"2",
	"--seed",
	"12",
	"--cap",
	"1",
	"--budget",
	"20",
]
const calls: number[] = []
const provider = (promptTokens = 1): Bun.Server<undefined> => {
	const server = Bun.serve({
		hostname: "127.0.0.1",
		port: 0,
		async fetch(request) {
			if (request.method !== "POST") return new Response(null, { status: 404 })
			const body: unknown = await request.json()
			if (
				!isRecord(body) ||
				body.model !== "primary" ||
				!Array.isArray(body.messages)
			) {
				return new Response(null, { status: 400 })
			}
			calls.push(body.messages.length)
			const content = JSON.stringify(body.messages).includes("a.txt")
				? "All done."
				: "Which file?"
			const response = {
				model: "primary",
				choices: [{ delta: { content }, finish_reason: "stop", index: 0 }],
				usage: {
					completion_tokens: 2,
					prompt_tokens: promptTokens,
					total_tokens: promptTokens + 2,
				},
			}
			return new Response(
				`data: ${JSON.stringify(response)}\n\ndata: [DONE]\n\n`,
				{ headers: { "content-type": "text/event-stream" } },
			)
		},
	})
	const primary = {
		id: "primary",
		name: "Primary",
		reasoning: false,
		maxTokens: 4096,
		contextWindow: 128_000,
		cost: { input: 1, output: 2, cacheRead: 0, cacheWrite: 0 },
	}
	saveJson(join(home, "models.yml"), {
		providers: {
			trial: {
				api: "openai-completions",
				apiKey: "local-test",
				baseUrl: server.url.href,
				models: [primary, { ...primary, id: "unknown", reasoning: true }],
			},
		},
	})
	return server
}

beforeEach(() => {
	calls.length = 0
	root = sandbox()
	home = join(root, "agent")
	mkdirSync(home)
	mkdirSync(join(root, "suite"))
	suite = join(root, "suite/suite.json")
	a = join(root, "a.json")
	b = join(root, "b.json")
	out = join(root, "out")
	design = join(root, "design.json")
	saveJson(a, { tools: [] })
	saveJson(b, { tools: ["read"] })
	inputs = ["--baseline", a, "--candidate", b]
	data = devSuite(contract)
	invoke = command(root, home)
	saveJson(suite, data)
})
afterEach(() => {
	rmSync(root, { recursive: true, force: true })
})

const comparison = (): string[] => [
	"compare",
	...inputs,
	"--suite",
	suite,
	...plan,
	"--out",
	out,
]

test("invalid saved repetition counts cannot drive grading or reporting", () => {
	const folder = root
	for (const reps of [0, -1, 1.5, "3", Number.MAX_SAFE_INTEGER + 1]) {
		saveJson(join(root, "index.json"), { index_version: VERSION, reps })
		expect(() => load(folder)).toThrow("repetition count")
	}
})

test("snapshot isolates mapped skills and reports only changed files", () => {
	const source = join(root, "skill")
	mkdirSync(source)
	writeFileSync(join(source, "SKILL.md"), "Check demo.")
	saveJson(b, { files: { "agent/skills/demo": "skill" }, tools: [] })
	const { baseline, candidate } = pair(a, b, join(root, "profiles"), {
		skill: "demo",
	})
	expect(baseline.installed).toBe(false)
	expect(candidate.installed).toBe(true)
	expect(difference(baseline, candidate)).toStrictEqual([
		"+ agent/skills/demo/SKILL.md",
	])
	writeFileSync(join(source, "SKILL.md"), "changed")
	const skill = present(candidate.skillFile(candidate.agentDir))
	expect(readFileSync(skill, "utf8")).toBe("Check demo.")
})

test("recursive profiles omit private Bench material and distinguish code from stores", () => {
	mkdirSync(join(root, "src/.bench"), { recursive: true })
	writeFileSync(join(root, "src/.bench/secret"), "private")
	writeFileSync(join(root, "src/sessions.ts"), "export {}")
	saveJson(a, { files: { "project/app": "src" } })
	const snapshot = new Snapshot(a, join(root, "built"), null)
	expect(Object.keys(snapshot.files)).toStrictEqual(["project/app/sessions.ts"])
	expect(existsSync(join(snapshot.project, "app/.bench"))).toBe(false)
	mkdirSync(join(root, "src/sessions"))
	expect(() => new Snapshot(a, join(root, "private"), null)).toThrow("private")
})

test("private files, symlinks, overlapping targets and traversal are never copied", () => {
	writeFileSync(join(root, "auth.json"), "secret")
	symlinkSync("b.json", join(root, "link"))
	mkdirSync(join(root, ".bench"))
	const profile = a
	const folder = root
	for (const [i, files] of [
		{ "agent/../../escape": "b.json" },
		{ "agent/skills": "b.json", "agent/skills/x": "b.json" },
		{ "agent/config.yml": "auth.json" },
		{ "project/file": "link" },
		{ "project/input": ".bench" },
		{ "project/.env.local": "b.json" },
	].entries()) {
		saveJson(a, { files })
		expect(
			() => new Snapshot(profile, join(folder, `profile-${i}`), null),
		).toThrow(/unsafe|overlapping|private/u)
	}
	expect(existsSync(join(root, "escape"))).toBe(false)
})

test("tool order is immaterial and both arms must opt into restrictions", () => {
	saveJson(a, {})
	expect(() => pair(a, b, join(root, "one"))).toThrow("both profiles")
	saveJson(a, { tools: ["grep", "read"] })
	saveJson(b, { tools: ["read", "grep"] })
	expect(() => pair(a, b, join(root, "two"))).toThrow("identical")
	const profiles = pair(a, b, join(root, "noise"), { calibration: true })
	expect(profiles.baseline.project).not.toBe(profiles.candidate.project)
})

test("calibration rejects different tools or even an extra empty directory", () => {
	const calibration = { calibration: true }
	expect(() => pair(a, b, join(root, "tools"), calibration)).toThrow("A/A")
	mkdirSync(join(root, "empty"))
	saveJson(b, { tools: [], files: { "project/build": "empty" } })
	expect(() => pair(a, b, join(root, "dirs"), calibration)).toThrow("A/A")
})

test("schedule is seeded, adjacent, balanced and separates read-only probes", () => {
	const cases = Object.fromEntries(
		Array.from({ length: 10 }, (_item, i) => [
			String(i),
			{ id: String(i), prompt: "task" },
		]),
	)
	const jobs = (seed: number): ReturnType<typeof schedule> =>
		schedule({
			cases,
			routing: [{ id: "probe", query: "query", should_load: true }],
			reps: 2,
			seed,
			out: root,
		})
	const run = jobs(41)
	expect(run).toStrictEqual(jobs(41))
	expect(
		run.filter((_item, i) => !(i % 2)).map((job) => job.case.id),
	).not.toStrictEqual(
		jobs(43)
			.filter((_item, i) => !(i % 2))
			.map((job) => job.case.id),
	)
	expect(
		new Set(run.filter((_item, i) => !(i % 2)).map((job) => job.arm)).size,
	).toBe(2)
	expect(new Set(run.map((job) => job.path)).size).toBe(44)
	for (let i = 0; i < run.length; i += 2) {
		const first = present(run[i])
		const second = present(run[i + 1])
		expect(first.case.id).toBe(second.case.id)
		expect(first.rep).toBe(second.rep)
		expect(first.arm).not.toBe(second.arm)
		expect(first.readOnly).toBe(first.case.id === "probe")
		expect(first.case.prompt).toBe(first.readOnly ? "query" : "task")
	}
})

test("exact USD arithmetic handles fractional rates, overages and sub-cent ceilings", () => {
	const rate = Money.parse("1.001e-6")
	expect(rate.mul(Money.parse(1_000_000)).toString()).toBe("1.001")
	expect(Money.parse(".0030029999999999999999999999999").floorDiv(rate)).toBe(
		2999n,
	)
	expect(Money.parse("1").sub(Money.parse("1.01")).toString()).toBe("-0.01")
	for (const invalid of [
		"",
		".",
		"-1",
		true,
		null,
		Number.POSITIVE_INFINITY,
		"NaN",
		"1e999999999",
	]) {
		expect(() => Money.parse(invalid)).toThrow("money")
	}
})

test("design counts independent families, not repetitions or duplicate cases", () => {
	const file = design
	for (const target of [1, [22]]) {
		saveJson(design, { contract, families: { target, control: 1 } })
		expect(() => feasibility(readDesign(file).design, true)).toThrow(
			"unreachable",
		)
	}
	for (const change of [
		{ calibration: true },
		{ min_effect: -0.5 },
		{ max_cost_ratio: 0 },
		{ bound: "other" },
		{ usage_weights: { target: 1 } },
	]) {
		saveJson(design, {
			contract: { ...contract, ...change },
			families: { target: 22, ordinary: 1 },
		})
		expect(() => readDesign(file)).toThrow(Object.keys(change)[0])
	}
	for (const loss of [0, 0.2]) {
		saveJson(design, {
			contract: {
				...contract,
				bound: "bernstein",
				...(loss ? { max_quality_loss: loss } : undefined),
			},
			families: { target: 200, ordinary: 100, adjacent: 100 },
		})
		const result = feasibility(readDesign(design).design, true)
		for (const kind of ["ordinary", "adjacent"]) {
			expect(result.includes(`All ties on ${kind}`)).toBe(!loss)
		}
	}
	saveJson(design, {
		contract: { ...contract, usage_weights: { target: 0.1, ordinary: 0.9 } },
		families: { target: 22, ordinary: 1 },
	})
	expect(() => feasibility(readDesign(file).design, true)).toThrow(
		"unreachable",
	)
})

test("inspection rejects invalid probe options, removal with installed skill, and vacuous wrong proofs", async () => {
	const inspect = ["inspect", ...inputs, "--suite", suite]
	const variant = {
		...data,
		skill: "demo",
		contract: {
			...contract,
			routing: { max_miss_rate: 0, max_false_load_rate: 0 },
		},
	}
	saveJson(suite, {
		...variant,
		routing: [
			{
				id: "yes",
				query: "Check",
				should_load: true,
				setup: "echo setup",
				decision: null,
				checks: [],
			},
			{ id: "no", query: "Read", should_load: false },
		],
	})
	const message = await invoke(inspect, /routing\[0\]/u)
	for (const field of ["setup", "checks", "decision"]) {
		expect(message).toContain(field)
	}
	writeFileSync(join(root, "SKILL.md"), "Example")
	saveJson(b, {
		tools: [],
		files: { "agent/skills/demo/SKILL.md": "SKILL.md" },
	})
	saveJson(suite, { ...variant, contract: { ...contract, routing: "removal" } })
	await invoke(inspect, /removal/u)
	for (const name of ["good", "bad"]) {
		mkdirSync(join(root, "suite", name))
		writeFileSync(join(root, "suite", name, "answer"), name)
	}
	data.cases[0] = {
		id: "fix",
		kind: "target",
		family: "fix",
		prompt: "Write answer",
		checks: [{ name: "correct", run: "grep -qx good answer" }],
		reference: { overlay: "good" },
		wrong: [{ overlay: "bad", fails: [] }],
	}
	saveJson(suite, data)
	await expect(invoke(inspect)).resolves.toContain("unreachable")
	writeFileSync(join(root, "suite/bad/answer"), "good")
	await invoke(inspect, /fix wrong\[1\]: no check failed/u)
}, 20_000)

test("registration lookup precedes copying, disclosure, feasibility and approval", async () => {
	data.confirm = true
	saveJson(suite, data)
	await invoke(
		["register", "missing", "--freeze", "unknown"],
		/unknown freeze/u,
	)
	symlinkSync("missing", join(root, "suite/link"))
	const missing = await invoke(comparison(), /not registered/u)
	expect(missing).not.toContain("unreachable")
	// eslint-disable-next-line bun/no-unportable-commands -- POSIX-only fixture privacy test needs mkfifo
	const fifo = Bun.spawnSync(["mkfifo", join(root, "suite/secret-task-name")])
	expect(fifo.success).toBe(true)
	for (const args of [["inspect", ...inputs, "--suite", suite], comparison()]) {
		await expect(invoke(args, /confirmation/u)).resolves.not.toContain(
			"secret-task-name",
		)
	}
})

test("importing Bench cannot inject project dotenv into the ledger or gateway environment", () => {
	writeFileSync(
		join(root, ".env"),
		"BENCH_CANARY=project\nXDG_STATE_HOME=/redirect\n",
	)
	expect(importEnvironment(root, home)).toStrictEqual([null, null])
})

test("unfunded runs, ambiguous switches and mismatched installed OMP versions stop before inference", async () => {
	const cmd = comparison()
	await invoke([...cmd, "--app=not-an-approval"], /app/u)
	for (const suffix of [":hi", ":med", ":fast:hi", "@provider/priority"]) {
		await invoke(
			cmd.map((arg) => (arg === model ? model + suffix : arg)),
			/exact provider\/model/u,
		)
	}
	await invoke([...cmd, "--budget", "25"], /once/u)
	await invoke(
		cmd.map((arg) => (arg === "20" ? "3.999999999999999999999999" : arg)),
		/budget/u,
	)
	writeFileSync(join(root, "omp"), "#!/bin/sh\necho 0.0.1\n", { mode: 0o700 })
	await invoke(cmd, /matching OMP CLI and SDK/u, true)
	expect(existsSync(out)).toBe(false)
}, 15_000)

const confirmation = (): void => {
	const [target, control] = data.cases
	if (!target || !control) throw new Error("Missing fixture cases")
	data.cases = [
		...Array.from({ length: 6 }, (_item, i) => ({
			...target,
			id: String(i),
			family: String(i),
		})),
		control,
	]
	for (const item of data.cases) {
		Object.assign(item, {
			source: "local",
			origin: "independent task",
			author: { agent: "writer", model: "other/model" },
		})
	}
	data.confirm = true
	saveJson(suite, data)
}

test("a freeze binds the experiment, independent author, panel, exact files and one claim", async () => {
	const server = provider()
	try {
		saveJson(design, { contract, families: { target: 6, control: 1 } })
		const frozen = await invoke([
			"freeze",
			"--design",
			design,
			...inputs,
			...plan,
		])
		const id = present(frozen.split("\n").at(-1))
		confirmation()
		const register = ["register", suite, "--freeze", id]
		for (const change of [
			{ min_effect: 0.11 },
			{ max_cost_ratio: 1.4 },
			{ bound: "bernstein" },
			{ behavior: "other" },
		]) {
			saveJson(suite, { ...data, contract: { ...contract, ...change } })
			await invoke(register, /design/u)
		}
		present(data.cases[0]).family = "1"
		saveJson(suite, data)
		await invoke(register, /design/u)
		present(data.cases[0]).family = "0"
		for (const author of [
			"elsewhere/primary:high",
			"primary:hi",
			"primary:med:fast",
			"primary@provider/priority:hi",
		]) {
			present(data.cases[0]).author = { agent: "writer", model: author }
			saveJson(suite, data)
			await invoke(register, /author/u)
		}
		present(data.cases[0]).author = { agent: "writer", model: "other/model" }
		saveJson(suite, data)
		const alternative = join(root, "suite/alternative.json")
		const alias = structuredClone(data)
		present(alias.cases[0]).prompt = "Different task"
		saveJson(alternative, alias)
		const registered = await invoke(register)
		const [, digest] = registered.split("Registered ")
		if (!digest) throw new Error(registered)
		await invoke(
			comparison().map((arg) => (arg === suite ? alternative : arg)),
			/registered/u,
		)
		await expect(invoke(comparison())).resolves.toContain("Receipt:")
		for (const [option, change] of Object.entries({
			seed: "13",
			jobs: "1",
			model: "other/trial",
			cap: ".9",
			budget: "30",
			reps: "2",
		})) {
			const cmd = comparison()
			cmd[cmd.indexOf(`--${option}`) + 1] = change
			await invoke(cmd, option === "reps" ? /budget/u : /freeze/u)
		}
		mkdirSync(join(root, "empty"))
		saveJson(a, { tools: [], files: { "project/build": "empty" } })
		await expect(
			invoke(["inspect", ...inputs, "--suite", suite], /freeze/u),
		).resolves.not.toContain("families")
		saveJson(a, { tools: [] })
		const db = ledger(root)
		try {
			const frozenPlan = present(db.registration(digest, false))
			const original = frozenPlan.experiment
			const altered = db.freeze(b, { ...original, engine: "different-engine" })
			const changed = structuredClone(data)
			present(changed.cases[0]).prompt = "Independent replacement case"
			saveJson(suite, changed)
			await invoke(["register", suite, "--freeze", altered])
			await invoke(comparison(), /experiment does not match the freeze/u)
			saveJson(suite, data)
			const ticket = db.recordPlan({ model }, "offline", "20")
			db.claim(digest, ticket)
			await invoke(comparison(), /already been claimed/u)
			data.cases = data.cases.toReversed()
			saveJson(suite, data)
			await invoke(comparison(), /not registered/u)
			const fresh = db.freeze(b, original)
			await invoke(["register", suite, "--freeze", fresh], /already/u)
			expect(frozenPlan.holdout).toBe(panelDigest(data))
			expect(original.design).toStrictEqual(designFor(data))
		} finally {
			db.close()
		}
		expect(calls).toStrictEqual([])
	} finally {
		await server.stop(true)
	}
}, 45_000)

const preflightReceipt = async (cmd: string[]): Promise<string> => {
	const output = await invoke(cmd)
	const [, receipt] = output.split("Receipt: ")
	if (!receipt) throw new Error(output)
	expect(receipt).toMatch(/^[a-f0-9]{64}$/u)
	expect(existsSync(out)).toBe(false)
	return receipt
}

test("a charge above the hold stops the queue but is settled in full", async () => {
	const server = provider(2_000_000)
	try {
		const cmd = comparison()
		cmd[cmd.indexOf("--jobs") + 1] = "1"
		const receipt = await preflightReceipt(cmd)
		await invoke([...cmd, "--approve", receipt], /charge exceeded its hold/u)
		expect(calls).toHaveLength(1)
		const db = ledger(root)
		try {
			const { settled, reserved } = db.status(load(out).plan)
			expect(reserved).toBe("0")
			expect(Money.parse(settled).compare(Money.parse("2"))).toBe(1)
		} finally {
			db.close()
		}
	} finally {
		await server.stop(true)
	}
}, 30_000)

test("a rejected local hold is exhaustion, not a provider failure", async () => {
	const server = provider()
	try {
		const cmd = comparison()
		cmd[cmd.indexOf("--cap") + 1] = "0.0001"
		const receipt = await preflightReceipt(cmd)
		await invoke([...cmd, "--approve", receipt], /^$/u)
		expect(calls).toStrictEqual([])
		for (const arm of ["baseline", "candidate"]) {
			for (const { id } of data.cases) {
				const file = join(out, "runs", id, `${arm}-1/result.json`)
				expect(readJson(file)).toMatchObject({ status: "exhausted", cost: "0" })
			}
		}
	} finally {
		await server.stop(true)
	}
}, 30_000)

test("offline provider: drift cannot spend, then one persistent RPC per session and exact ledger settlement", async () => {
	const server = provider()
	try {
		present(data.cases[0]).interaction = [
			{ match: "Which file?", kind: "clarification", reply: "a.txt" },
		]
		saveJson(suite, data)
		const cmd = comparison()
		await invoke(
			cmd.map((arg) => (arg === model ? "trial/unknown" : arg)),
			/unmeterable/u,
		)
		const receipt = await preflightReceipt(cmd)
		const catalog = join(home, "models.yml")
		const original = readFileSync(catalog, "utf8")
		for (const changed of [
			original.replace(server.url.href, `${server.url.href}other/`),
			original.replace('"output": 2', '"output": 3'),
		]) {
			writeFileSync(catalog, changed)
			await invoke([...cmd, "--approve", receipt], /receipt mismatch/u)
		}
		writeFileSync(catalog, original)
		writeFileSync(
			join(root, "tester.md"),
			'---\nname: tester\ndescription: Check\nmodel: "@tester"\n---\nCheck.',
		)
		saveJson(join(root, "config.yml"), {
			modelRoles: { tester: `${model}:high` },
		})
		const files = {
			"agent/config.yml": "config.yml",
			"agent/agents/tester.md": "tester.md",
		}
		saveJson(a, { tools: [], files })
		saveJson(b, { tools: ["task"], files })
		await invoke([...cmd, "--approve", receipt], /receipt mismatch/u)
		const roles = await invoke(cmd)
		expect(roles).toContain("baseline proposed roles: {}")
		expect(roles).toContain(`candidate proposed roles: {"tester":"${model}"}`)
		expect(existsSync(out)).toBe(false)
		expect(calls).toStrictEqual([])
		saveJson(a, { tools: [] })
		saveJson(b, { tools: ["read"] })
		await invoke([...cmd, "--approve", receipt])
		expect(calls.toSorted((left, right) => left - right)).toStrictEqual([
			2, 2, 2, 2, 4, 4,
		])
		const index = load(out)
		expect(JSON.stringify(index)).not.toContain(server.url.href)
		expect(JSON.stringify(index)).not.toContain("local-test")
		expect(index).toMatchObject({
			index_version: VERSION,
			split: "dev",
			seed: 12,
			receipt,
		})
		let total = Money.zero
		for (const arm of ["baseline", "candidate"]) {
			for (const name of ["target", "control"]) {
				const dir = join(out, "runs", name, `${arm}-1`)
				const result = readJson(join(dir, "result.json"))
				expect(result).toMatchObject({
					status: "done",
					metrics: {
						main_models: [model],
						final: name === "target" ? "All done." : "Which file?",
					},
					...(name === "target" && { interaction: { clarifications: 1 } }),
				})
				expect(existsSync(join(dir, "agent/models.yml"))).toBe(false)
				total = total.add(Money.parse(result.cost))
			}
		}
		expect(total.compare(Money.zero)).toBe(1)
		expect(JSON.parse(await invoke(["spend", index.plan]))).toMatchObject({
			reserved: "0",
			settled: total.toString(),
		})
		await expect(invoke(["recover", index.plan])).resolves.toContain(
			"Cancelled 0",
		)
		await expect(invoke(["report", out])).resolves.toContain("report.md")
		expect(readJson(join(out, "report.json")).evidence).toBe("invalid")
		expect(calls).toHaveLength(6)
	} finally {
		await server.stop(true)
	}
}, 60_000)
