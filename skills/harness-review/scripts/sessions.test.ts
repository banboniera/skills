import { afterEach, beforeEach, expect, test } from "bun:test"
import {
	appendFileSync,
	mkdirSync,
	mkdtempSync,
	readdirSync,
	readFileSync,
	rmSync,
	symlinkSync,
	utimesSync,
	writeFileSync,
} from "node:fs"
import { tmpdir } from "node:os"
import { basename, dirname, join } from "node:path"

import { isObject } from "./session-journal.ts"

import type { ScanReport } from "./session-facts.ts"
import type { Fields } from "./session-journal.ts"

const script = Bun.fileURLToPath(new URL("sessions.ts", import.meta.url))
const start = Date.UTC(2026, 0, 24)
const text = (value: string): Fields => ({ type: "text", text: value })
const call = (
	name: string,
	args: Fields = {},
	id = `call-${name}`,
): Fields => ({
	type: "toolCall",
	id,
	name,
	arguments: args,
})

let base: string
let project: string
let agent: string
let root: string
let env: Record<string, string>

class Log {
	public path: string
	public rows: [Fields, ...Fields[]]

	public constructor(
		path: string,
		id: string | null = "root",
		header: Fields = {},
	) {
		this.path = path
		this.rows = [
			{
				type: "session",
				version: 3,
				id,
				cwd: project,
				timestamp: new Date(start).toISOString(),
				...header,
			},
		]
	}

	public add(type: string, fields: Fields = {}): string {
		const n = this.rows.length
		const id = n.toString(16).padStart(8, "0")
		this.rows.push({
			type,
			id,
			timestamp: new Date(start + n * 1000).toISOString(),
			parentId: n > 1 ? this.rows.at(-1)?.id : null,
			...fields,
		})
		return id
	}

	public say(
		role: string,
		content: Fields[] = [],
		{ parentId, ...meta }: Fields = {},
	): string {
		const fields: Fields = { message: { role, content, ...meta } }
		if (parentId !== undefined) fields.parentId = parentId
		return this.add("message", fields)
	}

	public result(tool: string, meta: Fields = {}, value = "ok"): string {
		return this.say("toolResult", [text(value)], {
			toolCallId: `call-${tool}`,
			toolName: tool,
			...meta,
		})
	}

	public read(path: string, result: Fields = {}, value = "ok"): void {
		this.say("assistant", [call("read", { path })])
		this.result("read", result, value)
	}

	public worker(slot: string, id: string | null = "worker"): Log {
		return new Log(
			join(this.path.replace(/\.jsonl(?:\.gz)?$/u, ""), slot),
			id,
			{
				forkTrigger: "task",
			},
		)
	}

	public save(): void {
		mkdirSync(dirname(this.path), { recursive: true })
		const content = this.rows.map((row) => `${JSON.stringify(row)}\n`).join("")
		writeFileSync(
			this.path,
			this.path.endsWith(".gz") ? Bun.gzipSync(content) : content,
		)
	}
}

let log: Log

beforeEach(() => {
	base = mkdtempSync(join(tmpdir(), "triage-"))
	project = join(base, "project")
	mkdirSync(project)
	agent = join(base, "agent")
	root = join(agent, "sessions")
	log = new Log(
		join(
			root,
			`--${project.slice(1).replaceAll("/", "-")}--`,
			"private-root.jsonl",
		),
	)
	env = {
		HOME: base,
		PI_SESSION_FILE: "",
		PI_CODING_AGENT_DIR: agent,
		OMP_PROFILE: "",
	}
})

afterEach(() => {
	rmSync(base, { recursive: true, force: true })
})

type Report = Required<ScanReport> & {
	window: string[]
	current_base: Fields
	local_files: { agent: string[]; project: string[] }
}

const run = (...args: string[]): Bun.SyncSubprocess<"pipe", "pipe"> =>
	Bun.spawnSync(
		[
			process.execPath,
			script,
			"--project",
			project,
			"--since",
			"2026-01-24",
			"--until",
			"2026-01-25",
			...args,
		],
		{ cwd: base, env },
	)

const output = (...args: string[]): unknown => {
	const result = run(...args)
	expect(result.stderr.toString()).toBe("")
	expect(result.exitCode).toBe(0)
	return JSON.parse(result.stdout.toString())
}

const isReport = (value: unknown): value is Report =>
	isObject(value) &&
	(isObject(value.local_files) ||
		(isObject(value.coverage) && Array.isArray(value.leads)))
const cli = (...args: string[]): Report => {
	const report = output(...args)
	if (!isReport(report)) throw new Error("Expected a scan or inventory report")
	return report
}
const journal = (name: string, header: Fields = {}): Log =>
	new Log(join(dirname(log.path), `${name}.jsonl`), name, header)

const scan = (args: string[] = [], ...others: Log[]): Report => {
	for (const item of [log, ...others]) item.save()
	return cli(...args)
}

const snapshot = (): (string | Buffer)[][] => {
	const entries = readdirSync(root, { recursive: true, withFileTypes: true })
	return entries
		.filter((item) => item.isFile())
		.map((item) => [item.name, readFileSync(join(item.parentPath, item.name))])
}

test("summary retains ranked references and gaps when leads overflow", () => {
	log.add("session_init", { tools: ["read"], systemPrompt: "private" })
	log.result("read", {}, "orphan")
	for (let i = 0; i < 10; i++) {
		log.say("assistant", [call(`tool${i}`)])
		log.result(`tool${i}`, { isError: true })
	}
	log.say("assistant", [], { model: "fast", stopReason: "error" })
	log.say("assistant", [], { model: "fast", stopReason: "error" })
	const summary = scan()
	const full = cli("--full")
	expect(summary.coverage.gaps).toStrictEqual({ unlinked_result: 1 })
	expect(summary.coverage).toStrictEqual(full.coverage)
	expect(summary.window).toStrictEqual(full.window)
	expect(summary.leads).toStrictEqual(full.leads.slice(0, 10))
	expect(summary.omitted_leads).toBe(1)
	expect(summary.leads[0]?.signal).toBe("model-error")
	expect(full.leads.at(-1)?.subject).toBe("tool9")
	expect(full.recorded_contexts[0]?.tools).toStrictEqual(["read"])
	expect(summary).not.toHaveProperty("recorded_contexts")
	expect(JSON.stringify(full)).not.toContain("private")
})

test("metadata only, read-only, with scoped private evidence locator", () => {
	log.say("user", [text("private request")])
	log.say("assistant", [
		call("bash", { command: "private command" }),
		text("private reply"),
	])
	log.result("bash", { details: { exitCode: 2 } }, "private error")
	log.say("user", [text("No, I asked for private changes")])
	log.say("user", [text("No, do not count me")], {
		attribution: "agent",
		steering: true,
	})
	log.say("assistant", [call("private tool?api_key=x")])
	log.save()
	const before = snapshot()
	const report = cli()
	expect(JSON.stringify(report)).not.toContain("private")
	expect(JSON.stringify(report)).not.toContain(project)
	expect(snapshot()).toStrictEqual(before)
	expect(
		report.leads.find((row) => row.signal === "possible-correction")?.count,
	).toBe(1)
	const error = report.leads.find((row) => row.signal === "tool-error")
	expect(error?.subject).toBe("bash")
	const [source, line] = error?.refs[0]?.split(":") ?? []
	if (!source) throw new Error("Missing tool-error reference")
	expect(line).toBe("4")
	expect(source).toBe(Bun.SHA256.hash(log.path, "hex").slice(0, 12))
	expect(output("--locate", source)).toBe(log.path)
	expect(run("--locate", source, "--exclude", "private*").exitCode).toBe(2)
})

test("ranking uses breadth and prevents cross-branch retries", () => {
	const pivot = log.say("user", [text("work")])
	for (const id of ["first", "second", "third"]) {
		log.say("assistant", [call("read", { path: "same" }, id)])
		log.result("read", { toolCallId: id }, "é".repeat(9000))
	}
	log.say("assistant", [call("read", { path: "different" }, "fourth")])
	log.result("read", { toolCallId: "fourth" })
	log.say("assistant", [call("read", { path: "same" })], { parentId: pivot })
	log.result("read", { isError: true })
	log.say("user", [text("again")])
	log.read("same")
	const other = journal("other")
	other.read("different", { isError: true })
	const report = scan(["--full"], other)
	expect(report.leads[0]?.families).toBe(2)
	expect(
		report.leads.map((row) => [row.signal, row.subject, row.count]),
	).toStrictEqual([
		["tool-error", "read", 2],
		["large-result", "read", 3],
		["repeat-call", "read", 2],
	])
	expect(report.tools.read?.max_text_bytes).toBe(18_000)
	expect(report.tools.read?.calls).toBe(7)
})

test("multi-chunk results count Unicode bytes and preserve the next entry", () => {
	log.say("assistant", [call("bash")])
	log.result("bash", {}, "𝄞".repeat(40_000))
	log.say("assistant", [call("read")])
	log.result("read", {}, "é\uD800")
	const report = scan(["--full"])
	expect(report.coverage.gaps).toStrictEqual({})
	expect(report.tools.bash?.max_text_bytes).toBe(160_000)
	expect(report.tools.read?.max_text_bytes).toBe(3)
	expect(report.leads.map((row) => row.signal)).toStrictEqual(["large-result"])
})

test("worker inventory is not receipt and reads require success", () => {
	const worker = log.worker("Worker.jsonl")
	worker.add("session_init", {
		agent: "worker",
		tools: ["read", "lsp"],
		mountedTools: ["lsp"],
		skills: ["unused", "check"],
		hiddenSkills: ["check"],
		systemPrompt: ["<skills>\n- unused: private policy\n</skills>"],
	})
	worker.read("skill://failed", { isError: true })
	worker.read(
		"skill://check;skill://missing",
		{
			details: {
				notes: ["Could not read skill://missing: private"],
				displayReadTargets: ["skill://check", "skill://missing"],
			},
		},
		"private body",
	)
	worker.read("skill://part:1-4")
	worker.add("custom_message", {
		customType: "skill-prompt",
		content: "Skill: /private/auto/SKILL.md",
	})
	worker.add("custom_message", {
		customType: "skill-prompt",
		details: { name: "explicit" },
		attribution: "user",
		content: "private prompt",
	})
	worker.add("custom_message", {
		customType: "skill-prompt",
		details: { name: "excluded" },
		excludeFromContext: true,
	})
	worker.add("ttsr_injection", { injectedRules: ["guard"] })
	const report = scan(["--full"], worker)
	expect(JSON.stringify(report)).not.toContain("private")
	expect(report.access["skill:check"]?.uri).toBe(1)
	expect(report.access["skill:explicit"]?.invoked).toBe(1)
	expect(report.access["skill:auto"]?.autoload).toBe(1)
	expect(report.access["rule:guard"]?.injection).toBe(1)
	expect(report.access["skill:part"]).toStrictEqual({ refs: [], uri_range: 1 })
	const keys = Object.keys(report.access)
	keys.sort()
	expect(keys).toStrictEqual([
		"rule:guard",
		"skill:auto",
		"skill:check",
		"skill:explicit",
		"skill:part",
	])
	expect(report.recorded_contexts).toHaveLength(1)
	expect(report.recorded_contexts[0]).toMatchObject({
		mounted: ["lsp"],
		listed_skills: ["unused"],
		hidden_skills: ["check"],
	})
})

test("contexts merge across prompt sizes, not setups or missing prompts", () => {
	const setup = { agent: "task", tools: ["read"] }
	log.add("session_init", { ...setup, systemPrompt: "private" })
	log.add("session_init", { ...setup, systemPrompt: "private memory" })
	log.add("session_init", { ...setup, systemPrompt: "secret" })
	log.add("session_init", setup)
	log.add("session_init", { ...setup, advisor: "on" })
	const source = Bun.SHA256.hash(log.path, "hex").slice(0, 12)
	const report = scan(["--full"])
	expect(report.recorded_contexts).toStrictEqual([
		{
			...setup,
			count: 4,
			prompt_observations: 3,
			min_prompt_bytes: 6,
			max_prompt_bytes: 14,
			max_prompt_ref: `${source}:3`,
			refs: [`${source}:2`, `${source}:3`, `${source}:4`],
		},
		{
			...setup,
			advisor: "on",
			count: 1,
			prompt_observations: 0,
			refs: [`${source}:6`],
		},
	])
	expect(JSON.stringify(report)).not.toContain("private")
})

test("mixed skill prompts retain calls, not listings or unrelated assistant prose", () => {
	log.say("assistant", [
		text('[IMPORTANT: User invoked the "ignored" skill'),
		call("read", { path: "skill://listing" }),
	])
	log.result("read", {}, "Available skills:\n- ignored")
	log.say(
		"assistant",
		[
			text("Skill: /private/auto/SKILL.md"),
			call("read", { path: "skill://actual" }),
		],
		{ synthetic: true },
	)
	log.say("toolResult", [text(""), text("é".repeat(8192))], {
		toolCallId: "call-read",
		toolName: "other",
	})
	const report = scan(["--full"])
	expect(report.access).toMatchObject({
		"skill:auto": { autoload: 1 },
		"skill:actual": { uri: 1 },
	})
	expect(Object.keys(report.access)).toStrictEqual([
		"skill:auto",
		"skill:actual",
	])
	expect(report.tools.read).toMatchObject({
		calls: 2,
		results: 2,
		max_text_bytes: 16_385,
	})
	expect(JSON.stringify(report)).not.toContain("private")
})

test("an earlier assistant without calls enables corrections, not sibling retries", () => {
	const pivot = log.say("assistant", [text("private")])
	log.say("user", [text("No, I asked for something else")])
	log.say("assistant", [
		{ type: "toolCall", name: "bash", arguments: { a: 1, b: 2 } },
		{ type: "toolCall", name: "bash", arguments: { b: 2, a: 1 } },
		{ type: "toolCall", name: "bash", arguments: { b: 3, a: 1 } },
	])
	log.say("assistant", [call("bash", { a: 1, b: 2 })], { parentId: pivot })
	const report = scan(["--since", "2026-01-24T00:00:02Z"])
	expect(
		report.leads.map(({ signal, count }) => [signal, count]),
	).toStrictEqual([
		["possible-correction", 1],
		["repeat-call", 1],
	])
})

test("fork copies do not inflate spend and missing usage is not zero", () => {
	log.say("assistant", [text("done")], {
		model: "fast",
		usage: { totalTokens: 10, cost: { total: 0.125 } },
		duration: 20,
	})
	const fork = journal("fork", { parentSession: log.path, forkTrigger: "fork" })
	fork.rows.push(...log.rows.slice(1))
	fork.add("model_usage", {
		purpose: "ttsr",
		model: "judge",
		usage: { input: 7, output: 2, cost: { total: 0 } },
		duration: 100,
	})
	fork.say("assistant", [], {
		model: "fast",
		stopReason: "error",
		errorMessage: "private reason",
	})
	const report = scan(["--full"], fork)
	const chat = report.usage.fast?.assistant
	if (!chat) throw new Error("Missing assistant usage")
	expect(chat.requests).toBe(2)
	expect(chat.totalTokens).toStrictEqual({ sum: 10, observations: 1 })
	expect(chat.cost).toStrictEqual({ sum: 0.125, observations: 1 })
	expect(chat.duration_ms?.sum).toBe(20)
	const judge = report.usage.judge?.ttsr
	if (!judge) throw new Error("Missing ttsr usage")
	expect(judge.input?.sum).toBe(7)
	expect(judge.cost?.observations).toBe(1)
	expect(judge).not.toHaveProperty("totalTokens")
	expect(report.leads[0]?.signal).toBe("model-error")
})

test("copied worker prefix preserves new results and repeats", () => {
	const fork = journal("z", { id: "fork", parentSession: "root" })
	const slot = "Team/Worker.jsonl"
	const original = log.worker(slot)
	original.say("assistant", [call("read", { path: "skill://check" })], {
		model: "fast",
		usage: { totalTokens: 12 },
	})
	const copy = fork.worker(slot)
	copy.rows.push(...original.rows.slice(1))
	copy.result("read")
	copy.say("assistant", [call("read", { path: "skill://check" })], {
		model: "fast",
	})
	const independent = fork.worker("Other.jsonl")
	independent.rows.push(...original.rows.slice(1))
	const report = scan(["--full"], fork, original, copy, independent)
	expect(report.coverage).toMatchObject({
		workers: 3,
		copies_skipped: 1,
		gaps: {},
	})
	expect(report.coverage.gaps).toStrictEqual({})
	expect(report.tools.read?.calls).toBe(3)
	expect(report.usage.fast?.assistant?.totalTokens?.sum).toBe(24)
	expect(report.access["skill:check"]?.uri).toBe(1)
	expect(report.leads.map((row) => [row.signal, row.count])).toStrictEqual([
		["repeat-call", 1],
	])
})

test("matching worker names do not hide independent activity", () => {
	const fork = journal("z", { id: "fork", parentSession: "root" })
	const workers: Log[] = []
	for (const owner of [log, fork]) {
		const [{ id: ownerId }] = owner.rows
		if (typeof ownerId !== "string") throw new Error("Missing session id")
		for (const [name, id] of [
			["distinct", ownerId],
			["missing", null],
			["diverged", "same"],
		] as const) {
			const worker = owner.worker(`${name}.jsonl`, id)
			const totalTokens = name === "diverged" && owner === fork ? 2 : 1
			worker.say("assistant", [], { model: "fast", usage: { totalTokens } })
			workers.push(worker)
		}
	}
	const report = scan(["--full"], fork, ...workers)
	expect(report.coverage.copies_skipped).toBe(0)
	expect(report.usage.fast?.assistant?.totalTokens?.sum).toBe(7)
})

test("archived parent path links through forward reference", () => {
	const original = log.path
	log.path += ".gz"
	log.say("assistant", [call("read", { path: "same" })])
	const fork = journal("a", { id: "fork", parentSession: original })
	fork.rows.push(...log.rows.slice(1))
	const child = journal("z", { id: "child", continuationOf: "fork" })
	child.rows.push(...fork.rows.slice(1))
	child.say("assistant", [call("read", { path: "same" })])
	const report = scan(["--full"], fork, child)
	expect(report.coverage).toMatchObject({ families: 1, copies_skipped: 2 })
	expect(report.tools.read?.calls).toBe(2)
	expect(report.leads[0]?.signal).toBe("repeat-call")
	expect(JSON.stringify(report)).not.toContain("private")
})

test("shared workers stay private when either main is skipped", () => {
	const archive = new Log(`${log.path}.gz`, "archived")
	const worker = log.worker("Worker.jsonl")
	log.add("compaction")
	archive.add("compaction")
	worker.add("reset_boundary")
	for (const item of [log, archive, worker]) item.save()
	const id = Bun.SHA256.hash(worker.path, "hex").slice(0, 12)
	expect(output("--locate", id)).toBe(worker.path)
	for (const main of [log.path, archive.path]) {
		for (const live of [true, false]) {
			env.PI_SESSION_FILE = live ? main : ""
			const args = live ? [] : ["--exclude", basename(main)]
			expect(run("--locate", id, ...args).exitCode).toBe(2)
			const report = cli(...args)
			expect(report.coverage).toMatchObject({ workers: 0, transcripts: 1 })
			expect(report.leads.map((row) => row.signal)).toStrictEqual([
				"compaction",
			])
		}
	}
})

test("live worker under an aliased profile reserves the main before the worker exists", () => {
	log.add("compaction")
	log.save()
	const alias = join(base, "alias")
	symlinkSync(agent, alias)
	env.PI_SESSION_FILE = log.worker("future.jsonl").path.replace(agent, alias)
	const report = cli()
	expect(report.coverage.live_skipped).toBe(1)
	expect(report.leads).toStrictEqual([])
})

test("worker entries with equivalent JSON but different bytes remain distinct across gzip chunks", () => {
	const worker = log.worker("nested/worker.jsonl")
	worker.say("assistant", [call("read", { path: "same" })])
	worker.result("read", {}, "é".repeat(90_000))
	worker.save()
	const content = readFileSync(worker.path, "utf8").replace(
		'"role":"toolResult"',
		'"role": "toolResult"',
	)
	writeFileSync(`${worker.path}.gz`, Bun.gzipSync(content))
	const report = scan(["--full"])
	expect(report.coverage.copies_skipped).toBe(1)
	expect(report.coverage.gaps).toStrictEqual({})
	expect(report.tools.read).toMatchObject({
		calls: 1,
		results: 2,
		max_text_bytes: 180_000,
	})
	expect(report.leads.map((row) => [row.signal, row.count])).toStrictEqual([
		["large-result", 2],
	])
})

test("archived twin preserves parent lookup and counts usage once", () => {
	log.say("assistant", [], { model: "fast", usage: { totalTokens: 110 } })
	const archive = new Log(`${log.path}.gz`)
	archive.rows = log.rows
	const fork = journal("z", { id: "child", parentSession: "root" })
	fork.rows.push(...log.rows.slice(1))
	fork.say("assistant", [], { model: "fast", usage: { totalTokens: 23 } })
	const report = scan(["--full"], archive, fork)
	expect(report.coverage.families).toBe(1)
	expect(report.coverage).not.toHaveProperty("lineage")
	expect(report.usage.fast?.assistant?.totalTokens).toStrictEqual({
		sum: 133,
		observations: 2,
	})
	for (const path of [archive.path, log.path]) {
		expect(
			cli("--full", "--sessions", path).usage.fast?.assistant?.requests,
		).toBe(1)
	}
})

test("same header and event ID do not merge divergent archives", () => {
	const archive = new Log(`${log.path}.gz`)
	log.say("assistant", [], { model: "fast", usage: { totalTokens: 12 } })
	archive.say("assistant", [], { model: "fast", usage: { totalTokens: 21 } })
	const report = scan(["--full"], archive)
	expect(report.coverage.families).toBe(2)
	expect(report.usage.fast?.assistant?.totalTokens?.sum).toBe(33)
})

test("worker archive counts shared entries once without a fork", () => {
	const worker = log.worker("nested/worker.jsonl")
	worker.say("assistant", [], { model: "fast", usage: { totalTokens: 19 } })
	const archive = log.worker("nested/worker.jsonl.gz")
	archive.rows.push(...worker.rows.slice(1))
	worker.say("assistant", [], { model: "fast", usage: { totalTokens: 7 } })
	const report = scan(["--full"], worker, archive)
	expect(report.coverage).toMatchObject({ workers: 2, copies_skipped: 1 })
	expect(report.usage.fast?.assistant?.totalTokens?.sum).toBe(26)
})

test("corrupt deflate stream does not hide healthy usage", () => {
	log.say("assistant", [], { model: "fast", usage: { totalTokens: 17 } })
	log.save()
	const broken = Buffer.from("1f8b08000000000000ff07", "hex")
	writeFileSync(`${log.path}.gz`, broken)
	const worker = log.worker("bad.jsonl.gz")
	mkdirSync(dirname(worker.path))
	writeFileSync(worker.path, broken)
	const report = cli("--full")
	expect(report.coverage.gaps).toStrictEqual({ unreadable: 2 })
	expect(report.usage.fast?.assistant?.totalTokens?.sum).toBe(17)
})

test("exact parent wins over archive and worker tree is scanned once", () => {
	const archive = new Log(`${log.path}.gz`, "archived")
	log.add("compaction")
	archive.add("reset_boundary")
	const fork = journal("z", { id: "fork", parentSession: log.path })
	fork.rows.push(...log.rows.slice(1))
	const worker = log.worker("Worker.jsonl")
	worker.add("compaction")
	const report = scan([], archive, fork, worker)
	expect(report.coverage).toMatchObject({
		families: 2,
		workers: 1,
		copies_skipped: 1,
	})
	expect(report.leads[0]?.families).toBe(1)
})

test("uncertain lineage does not merge independent journals", () => {
	const others = [
		journal("duplicate", { id: "root" }),
		journal("a", { parentSession: "root" }),
		journal("b", { parentSession: "root" }),
		journal("c", { parentSession: "private-missing" }),
		journal("d", { parentSession: "private-missing" }),
		journal("e", { parentSession: "f" }),
		journal("f", { parentSession: "e" }),
		journal("g", { parentSession: "external", forkTrigger: "task" }),
	]
	for (const item of [log, ...others]) item.add("compaction")
	const report = scan([], ...others)
	expect(report.coverage.lineage).toStrictEqual({
		ambiguous_parent: 2,
		unresolved_parent: 2,
		parent_cycle: 2,
	})
	expect(report.coverage.families).toBe(9)
	expect(report.leads[0]?.count).toBe(9)
	expect(JSON.stringify(report)).not.toContain("private")
})

test("range aliases are excerpts not skill loads", () => {
	for (const target of ["skill://check", "private/check/SKILL.md"]) {
		for (const selector of [
			"L10-L40",
			"1..4",
			"1..",
			"L2+L3",
			"raw:L5",
			"1-30,:-3:raw",
		]) {
			log.read(`${target}:${selector}`)
		}
	}
	const report = scan(["--full"])
	expect(report.access).toStrictEqual({
		"skill:check": { refs: [], uri_range: 6, path_range: 6 },
	})
})

test("skill targets count once and raw or ranged reads leave room for load refs", () => {
	for (const target of [
		"skill://check",
		"private/check/SKILL.md",
		"skill://check:1-4",
		"private/check/SKILL.md:3-8",
		"skill://check:raw:1-2",
		"private/check/SKILL.md:raw",
		"skill://check:raw",
	]) {
		log.read(target)
	}
	log.read("skill://check:1", { isError: true })
	log.read("skill://check;skill://check:2", {
		details: {
			notes: ["Could not read skill://check:2: private"],
			displayReadTargets: ["skill://check", "skill://check:2"],
		},
	})
	const report = scan(["--full"])
	const source = Bun.SHA256.hash(log.path, "hex").slice(0, 12)
	expect(report.access).toStrictEqual({
		"skill:check": {
			refs: [`${source}:3`, `${source}:5`, `${source}:19`],
			uri: 2,
			path: 1,
			uri_raw: 1,
			path_raw: 1,
			uri_range: 2,
			path_range: 1,
		},
	})
	expect(JSON.stringify(report)).not.toContain("private")
	expect(cli()).not.toHaveProperty("access")
})

test("forks resolve forward references but not ambiguous IDs", () => {
	const fork = journal("a", { id: "child", parentSession: "middle" })
	const middle = journal("b", { id: "middle", continuationOf: "root" })
	for (const item of [log, middle, fork]) item.add("compaction")
	const copies = [
		journal("c", { id: "duplicate" }),
		journal("d", { id: "duplicate" }),
	]
	const ambiguous = journal("e", { id: "other", parentSession: "duplicate" })
	for (const item of [...copies, ambiguous]) item.add("reset_boundary")
	const report = scan([], fork, middle, ...copies, ambiguous)
	expect(report.coverage).toMatchObject({ copies_skipped: 2, families: 4 })
	expect(
		report.leads.map((lead) => [lead.signal, lead.families]),
	).toStrictEqual([
		["reset_boundary", 3],
		["compaction", 1],
	])
})

test("copied calls link new results and sibling overrides are local", () => {
	const pivot = log.say("assistant", [
		call("read", { path: "skill://original" }),
	])
	const fork = journal("z", { id: "fork", parentSession: "root" })
	fork.rows.push(...log.rows.slice(1))
	fork.read("skill://override")
	fork.say("toolResult", [text("ok")], {
		toolCallId: "call-read",
		parentId: pivot,
	})
	const report = scan(["--full"], fork)
	expect(report.coverage.copies_skipped).toBe(1)
	expect(report.coverage.gaps).toStrictEqual({})
	expect(report.tools.read?.calls).toBe(2)
	expect(Object.keys(report.access)).toStrictEqual([
		"skill:override",
		"skill:original",
	])
})

test("window, exclusions, live tree and project boundary", () => {
	log.read("skill://valid")
	log.add("compaction")
	log.save()
	utimesSync(log.path, 1, 1)
	for (const name of ["sibling", "excluded", "live"]) {
		const other = journal(name, {
			cwd: name === "sibling" ? `${project}-other` : project,
		})
		other.say("assistant", [call(name)])
		other.result(name, { isError: true })
		other.save()
		if (name === "live") env.PI_SESSION_FILE = other.worker("Agent.jsonl").path
	}
	const report = cli(
		"--since",
		"2026-01-24T00:00:02Z",
		"--until",
		"2026-01-24T00:00:03Z",
		"--exclude",
		"excluded*",
		"--full",
	)
	expect(report.leads).toStrictEqual([])
	expect(report.access["skill:valid"]?.uri).toBe(1)
	expect(report.coverage).toMatchObject({
		transcripts: 1,
		live_skipped: 1,
		excluded: 1,
	})
	expect(report.tools.read?.calls).toBe(0)
})

test("out of window journal still reports broken ancestry", () => {
	log.add("compaction", { parentId: "missing" })
	log.add("compaction", { id: "cycle", parentId: "cycle" })
	const report = scan(["--since", "2026-01-24T12:00:00Z"])
	expect(report.coverage.transcripts).toBe(0)
	expect(report.coverage.gaps).toStrictEqual({
		missing_parent: 1,
		unreachable: 1,
	})
	expect(report.leads).toStrictEqual([])
})

test("explicit file can be outside scope but directory scan cannot", () => {
	log.rows[0].cwd = `${project}/../other`
	log.add("compaction")
	expect(scan().coverage.transcripts).toBe(0)
	expect(cli("--sessions", log.path).leads[0]?.signal).toBe("compaction")
})

test("unavailable current context does not hide history", () => {
	log.add("compaction")
	expect(scan(["--current"]).current_base.status).toBe("unset")
	env.PI_SESSION_FILE = join(root, "stale.jsonl")
	const report = cli("--current")
	expect(report.current_base.status).toBe("missing")
	expect(report.coverage.transcripts).toBe(1)
	env.PI_SESSION_FILE = log.path
	expect(cli("--current", "--inventory-only").current_base.status).toBe(
		"no_session_init",
	)
})

test("partial read counts only linked targets in request order", () => {
	log.read("skill://a; skill://b; skill://c", {
		details: {
			displayReadTargets: ["skill://c", "skill://b", "skill://a"],
			displayReadTargetLinks: ["c", null, "a"],
		},
	})
	expect(Object.keys(scan(["--full"]).access)).toStrictEqual([
		"skill:a",
		"skill:c",
	])
})

test("namespaced skill read needs whole skill evidence", () => {
	log.read("skill://tools/verify", {
		details: { resolvedPath: "/skills/verify/SKILL.md" },
	})
	log.read("skill://tools/guide.md", {
		details: { resolvedPath: "/skills/tools/guide.md" },
	})
	const { access } = scan(["--full"])
	expect(Object.keys(access)).toStrictEqual(["skill:tools/verify"])
	expect(access["skill:tools/verify"]?.uri).toBe(1)
})

test("truncated and compressed journals", () => {
	log.say("assistant", [call("edit")])
	log.result("edit", { isError: true }, "private")
	log.save()
	appendFileSync(log.path, "{private")
	const archive = new Log(
		join(dirname(log.path), "archive.jsonl.gz"),
		"archive",
	)
	archive.add("custom_message", {
		customType: "tool-call-loop-redirect",
		content: "private",
	})
	archive.save()
	const report = cli()
	expect(report.coverage.gaps.malformed).toBe(1)
	expect(
		report.leads.map((row) => [row.signal, row.subject, row.count]),
	).toStrictEqual([
		["loop-redirect", "harness", 1],
		["tool-error", "edit", 1],
	])
})

test("only inventory lists current files and keeps distinct masked entries", () => {
	for (const path of [
		join(project, ".omp/config.yml"),
		join(agent, "hooks/pre/guard.ts"),
		join(agent, "skills/private a/SKILL.md"),
		join(agent, "skills/private b/SKILL.md"),
		join(agent, "skills/check/SKILL.md"),
		join(project, ".omp/skills/check/SKILL.md"),
		join(project, "AGENTS.md"),
	]) {
		mkdirSync(dirname(path), { recursive: true })
		writeFileSync(path, "private")
	}
	const report = cli("--inventory-only")
	expect(JSON.stringify(report)).not.toContain("private")
	expect(report).not.toHaveProperty("coverage")
	expect(report.local_files).toStrictEqual({
		agent: [
			"hooks/pre/guard.ts",
			"skills/?/SKILL.md",
			"skills/?/SKILL.md",
			"skills/check/SKILL.md",
		],
		project: [".omp/config.yml", ".omp/skills/check/SKILL.md", "AGENTS.md"],
	})
	expect(cli("--full")).not.toHaveProperty("local_files")
})

test("current base is separate from sample and uses latest snapshot", () => {
	log.add("session_init", { tools: ["old"] })
	log.add("session_init", {
		tools: ["read"],
		readOnly: true,
		modelRole: "slow",
		systemPrompt: "private",
		compactionThreshold: { thresholdPercent: 80, private: "secret" },
	})
	log.say("assistant", [call("read", { path: "private" })])
	env.PI_SESSION_FILE = log.path
	const report = scan(["--current", "--full"])
	expect(report.current_base).toMatchObject({
		status: "available",
		tools: ["read"],
		modelRole: "slow",
		readOnly: true,
	})
	expect(JSON.stringify(report)).not.toContain("private")
	expect(report.coverage.live_skipped).toBe(1)
	expect(report.tools).toStrictEqual({})
})

test("named file ignores neighbors and orphan does not inherit read", () => {
	const pivot = log.say("user", [text("review")])
	log.say("assistant", [call("read", { path: "skill://hidden" })])
	log.say("toolResult", [text("not that body")], {
		toolCallId: "call-read",
		toolName: "read",
		parentId: pivot,
	})
	const other = journal("other")
	other.add("compaction")
	const report = scan(["--sessions", log.path, "--full"], other)
	expect(report.leads).toStrictEqual([])
	expect(report.access).toStrictEqual({})
	expect(report.coverage.gaps.unlinked_result).toBe(1)
})

test("job failure and guard are distinct from tool failure", () => {
	log.say("assistant", [call("bash", { command: "private" })])
	const parentId = log.result(
		"bash",
		{ details: { async: { state: "running", jobId: "one" } } },
		"running",
	)
	log.add("custom", {
		customType: "job_result",
		data: {
			toolName: "bash",
			result: { details: { exitCode: 2, async: { jobId: "one" } } },
		},
	})
	log.add("custom_message", {
		customType: "async-result",
		parentId,
		details: { jobs: [{ type: "bash", jobId: "one", exitCode: 2 }] },
	})
	log.add("custom", {
		customType: "tool_approval_resolved",
		data: { toolName: "edit", approved: false },
	})
	expect(
		scan().leads.map((row) => [row.signal, row.subject, row.count]),
	).toStrictEqual([
		["approval-block", "edit", 1],
		["job-error", "bash", 1],
	])
})

test("invalid records are gaps without discarding adjacent entries or exposing secrets", () => {
	log.add("session_init", {
		tools: ["sk-private", "ghp_private", "github_pat_private", false, "read"],
	})
	const id = log.say("assistant", [call("__proto__")], { model: "constructor" })
	log.result("__proto__", { isError: true })
	log.add("compaction", { id })
	log.add("compaction", { parentId: 5 })
	log.add("compaction", { timestamp: "2026-02-31" })
	log.add("compaction", { timestamp: "private" })
	log.save()
	appendFileSync(log.path, Buffer.from([255, 10]))
	appendFileSync(log.path, "[]\nnull\n{}\n")
	const missing = journal("invalid", { cwd: "private" })
	missing.save()
	const report = cli("--full")
	expect(report.coverage.gaps).toStrictEqual({
		missing_header_or_cwd: 1,
		malformed: 4,
		bad_entry_id: 2,
		bad_timestamp: 2,
	})
	expect(report.tools).toMatchObject({
		["__proto__"]: {
			calls: 1,
			results: 1,
		},
	})
	expect(report.leads).toMatchObject([
		{ signal: "tool-error", subject: "__proto__", count: 1 },
	])
	expect(report.usage).toHaveProperty(
		["constructor", "assistant", "requests"],
		1,
	)
	expect(report.recorded_contexts[0]?.tools).toStrictEqual(["?", "read"])
	expect(JSON.stringify(report)).not.toContain("private")
})

test("microsecond UTC boundaries preserve exact timestamps and reject invalid windows", () => {
	log.add("compaction", { timestamp: "2026-01-24T00:00:00.000001" })
	log.add("reset_boundary", { timestamp: "2026-01-24T00:00:00.000002Z" })
	const report = scan([
		"--since",
		"2026-01-24T01:00:00.000001+01:00",
		"--until",
		"2026-01-24T00:00:00.000002Z",
	])
	expect(report.window).toStrictEqual([
		"2026-01-24T00:00:00.000001+00:00",
		"2026-01-24T00:00:00.000002+00:00",
	])
	expect(report.leads.map((row) => row.signal)).toStrictEqual(["compaction"])
	for (const args of [
		["--until", "2026-01-24"],
		["--since", "private"],
		["--since", "2026-W04-6"],
		["--since", "20260124"],
		["--since", "2026-01-24x12:00:00"],
		["--since", "2026-01-24T12:00:00+24:00"],
		["--full", "--inventory-only"],
	]) {
		const result = run(...args)
		expect(result.exitCode).toBe(2)
		expect(result.stdout.toString()).toBe("")
		expect(result.stderr.toString()).not.toContain("private")
	}
})

test("repeated globs cross directories; symlinks and unrelated buckets are not scanned", () => {
	expect(cli().coverage.gaps).toStrictEqual({ missing_session_root: 1 })
	const worker = log.worker("team/a.jsonl")
	const loose = new Log(join(root, "loose.jsonl"), "loose")
	const unrelated = new Log(join(root, "elsewhere", "unrelated.jsonl"), "other")
	for (const item of [worker, loose, unrelated]) {
		item.add("compaction")
		item.save()
	}
	symlinkSync(unrelated.path, join(root, "symlink.jsonl"))
	symlinkSync(dirname(unrelated.path), join(dirname(worker.path), "copy"))
	const report = scan([
		"--exclude",
		"lo?se.jsonl",
		"--exclude",
		"*/private-root/*/[a-z].jsonl",
	])
	expect(report.coverage).toMatchObject({
		excluded: 2,
		workers: 0,
		transcripts: 0,
	})
	expect(report.leads).toStrictEqual([])
})
