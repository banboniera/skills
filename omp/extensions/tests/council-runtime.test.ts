// Exercise the compiled OMP hooks and JavaScript eval bridge without network or credentials.
import { afterEach, beforeEach, expect, test } from "bun:test"
import {
	copyFileSync,
	cpSync,
	existsSync,
	mkdirSync,
	mkdtempSync,
	readFileSync,
	rmSync,
	writeFileSync,
} from "node:fs"
import { tmpdir } from "node:os"
import { join, resolve } from "node:path"

import { isRecord } from "@oh-my-pi/pi-utils/type-guards"

import { readJson, saveJson } from "../../../bench/scripts/core.ts"
import { invoke } from "../../../bench/scripts/runner/sandbox.ts"

const repo = resolve(import.meta.dir, "../../..")
const members = ["opus", "sol", "fable", "astra"]
const timeout = 22_000
let root: string

beforeEach(() => {
	root = mkdtempSync(join(tmpdir(), "council-omp-"))
	const roles = join(root, "profile/agents")
	mkdirSync(roles, { recursive: true })
	for (const name of ["council-member.md", "council-member-fresh.md"]) {
		copyFileSync(join(repo, "omp/agents", name), join(roles, name))
	}
	const skill = join(root, "profile/skills/council")
	cpSync(join(repo, "skills/council/scripts"), join(skill, "scripts"), {
		recursive: true,
		filter: (source) => !source.endsWith(".test.ts"),
	})
	copyFileSync(join(repo, "skills/council/SKILL.md"), join(skill, "SKILL.md"))
	copyFileSync(
		new URL("../council.ts", import.meta.url),
		join(root, "council.ts"),
	)
	copyFileSync(
		new URL("council-provider.ts", import.meta.url),
		join(root, "council-provider.ts"),
	)
})

afterEach(() => {
	rmSync(root, { force: true, recursive: true })
})

type Report = {
	calls: string[]
	answers: string[]
	missing: Record<string, unknown>
	gaps: unknown
	observation: unknown
}

const checkFreshTools = (tools: string[]): void => {
	tools.sort()
	expect(tools).toStrictEqual(["web_search", "yield"])
}

const checkResearchTools = (tools: string[]): void => {
	for (const name of ["read", "grep", "glob", "web_search", "yield"]) {
		expect(tools).toContain(name)
	}
	for (const name of ["bash", "edit", "write", "eval", "task"]) {
		expect(tools).not.toContain(name)
	}
}

const runPanel = async (
	scenario: string,
	size = 2,
	fresh = false,
): Promise<Report> => {
	const profile = join(root, "profile")
	const approved = scenario === "unapproved" ? members.slice(1) : members
	const routes = approved
		.map((id) => `  council-${id}: scripted/${id}`)
		.join("\n")
	writeFileSync(
		join(profile, "config.yml"),
		`dev:
  autoqa: false
task:
  perCallModel: eval
modelRoles:
${routes}
retry:
  enabled: true
  maxRetries: 1
  baseDelayMs: 100
  maxDelayMs: 10000
`,
	)
	const cwd = join(root, "work")
	mkdirSync(cwd)
	saveJson(join(cwd, "scenario.json"), { scenario, members, size, fresh })
	const command = [
		"omp",
		"--offline",
		"--no-session",
		"--no-extensions",
		"-e",
		join(root, "council-provider.ts"),
		"-e",
		join(root, "council.ts"),
		"--model",
		"scripted/chair",
		"--max-time",
		"12s",
		"-p",
		"Run panel",
	]
	const run = await invoke(
		command,
		{ cwd, rw: [root], env: { PI_CODING_AGENT_DIR: profile } },
		20,
	)
	const diagnostics = run.stderr + run.stdout.toString()
	expect(run.code, diagnostics).toBe(0)
	const path = join(cwd, "result.json")
	expect(existsSync(path), diagnostics).toBe(true)
	const { options, missing, gaps, observation } = readJson(path)
	if (!isRecord(options) || !isRecord(missing)) {
		throw new TypeError("Invalid panel report")
	}
	const answers = Object.values(options).map((option) => {
		if (!isRecord(option) || typeof option.recommendation !== "string") {
			throw new TypeError("Missing recommendation")
		}
		return option.recommendation
	})
	const calls = readFileSync(join(cwd, "requests"), "utf8").trim().split("\n")
	const checkTools = fresh ? checkFreshTools : checkResearchTools
	for (const line of readFileSync(join(cwd, "tools"), "utf8")
		.trim()
		.split("\n")) {
		const tools: unknown = JSON.parse(line)
		if (
			!Array.isArray(tools) ||
			!tools.every((name: unknown) => typeof name === "string")
		) {
			throw new TypeError("Expected tool names")
		}
		checkTools(tools)
	}
	calls.sort()
	answers.sort()
	return { missing, gaps, observation, calls, answers }
}

test(
	"healthy panel",
	async () => {
		const { calls, answers, missing } = await runPanel("healthy")
		expect(calls).toStrictEqual(["opus", "sol"])
		expect(answers).toStrictEqual(calls)
		expect(missing).toStrictEqual({})
	},
	timeout,
)

test(
	"an independent verifier returns structured evidence through eval",
	async () => {
		const { calls, gaps, observation } = await runPanel("verify")
		expect(gaps).toStrictEqual({})
		const reviewers = calls.filter((id) => !["opus", "sol"].includes(id))
		expect(reviewers).toHaveLength(1)
		const [reviewer] = reviewers
		if (!reviewer) throw new Error("Missing verifier")
		expect(members.slice(2)).toContain(reviewer)
		expect(observation).toMatchObject({
			observation: "ready",
			source: reviewer,
		})
		const expected = ["opus", "sol", reviewer]
		expected.sort()
		expect(calls).toStrictEqual(expected)
	},
	timeout,
)

test(
	"members can read project evidence but not session records",
	async () => {
		const { answers, missing } = await runPanel("access", members.length)
		expect(missing).toStrictEqual({})
		expect(
			answers.filter((a) => a.includes("session records are off limits")),
		).toHaveLength(3)
		expect(
			answers.some((a) => a.includes("access") && a.includes("members")),
		).toBe(true)
	},
	timeout,
)

test.each([
	["storage", 4],
	["mixed", 3],
] as const)(
	"members cannot read session records through other paths: %s",
	async (scenario, size) => {
		const { answers, missing } = await runPanel(scenario, size)
		expect(missing).toStrictEqual({})
		expect(answers).toHaveLength(size)
		for (const answer of answers) {
			expect(answer).toContain("session records are off limits")
		}
	},
	timeout,
)

test(
	"unapproved member does not run on another model",
	async () => {
		const { calls, answers, missing } = await runPanel("unapproved")
		expect(calls).toStrictEqual(["sol"])
		expect(answers).toStrictEqual(calls)
		expect(Object.keys(missing)).toStrictEqual(["council-opus"])
	},
	timeout,
)

test.each([false, true])(
	"depleted member is skipped before dispatch and replacement keeps access (fresh: %p)",
	async (fresh) => {
		const { calls, answers, missing } = await runPanel("depleted", 2, fresh)
		expect(calls).toStrictEqual(["fable", "opus"])
		expect(answers).toStrictEqual(calls)
		expect(Object.keys(missing)).toStrictEqual(["council-sol"])
	},
	timeout,
)

test.each(["quota", "codex", "anthropic"])(
	"replace a member at its usage limit before retry: %s",
	async (scenario) => {
		const { calls, answers, missing } = await runPanel(scenario)
		const spent = scenario === "anthropic" ? "opus" : "sol"
		expect(calls).toStrictEqual(["fable", "opus", "sol"])
		expect(answers).toStrictEqual(calls.filter((id) => id !== spent))
		expect(Object.keys(missing)).toStrictEqual([`council-${spent}`])
		expect(missing[`council-${spent}`]).toContain("Rate or usage limit")
	},
	timeout,
)

test.each(["malformed", "permission"])(
	"permanent request errors do not spend a spare: %s",
	async (scenario) => {
		const { calls, answers, missing } = await runPanel(scenario)
		expect(calls).toStrictEqual(["opus", "sol"])
		expect(answers).toStrictEqual(["sol"])
		expect(missing["council-opus"]).toContain("Research failed")
	},
	timeout,
)

test(
	"two quota failures share one spare without losing a slot",
	async () => {
		const { calls, answers, missing } = await runPanel("concurrent", 3)
		const replaced = Object.keys(missing)
		expect(replaced).toHaveLength(1)
		const [failed] = replaced
		if (!failed) throw new Error("Missing failed member")
		expect(["council-opus", "council-sol"]).toContain(failed)
		const retried = failed === "council-opus" ? "sol" : "opus"
		const expectedCalls = [...members, retried]
		const expectedAnswers = members.slice(2)
		expectedAnswers.push(retried)
		expectedCalls.sort()
		expectedAnswers.sort()
		expect(calls).toStrictEqual(expectedCalls)
		expect(answers).toStrictEqual(expectedAnswers)
	},
	timeout,
)
