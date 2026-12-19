import { describe, expect, it } from "bun:test"
import { mkdtemp, rm } from "node:fs/promises"
import { tmpdir } from "node:os"
import { join } from "node:path"
import process from "node:process"
import { fileURLToPath } from "node:url"

import { parseDiscovery } from "../scripts/runner/preflight.ts"

const script = fileURLToPath(
	new URL("../scripts/runner/discovery.ts", import.meta.url),
)
const model = "vendor/main"

// A fresh process for each Settings singleton, with no inherited profile or keys.
const probe = async (
	home: string,
	skill: string | null,
): Promise<ReturnType<typeof parseDiscovery>> => {
	const env = Object.fromEntries(
		["HOME", "PI_CODING_AGENT_DIR"].map((key) => [key, home]),
	)
	const request = JSON.stringify({
		model,
		skill: skill && join(home, skill),
		tools: ["task"],
	})
	const child = globalThis.Bun.spawn(
		[process.execPath, "--no-install", "--no-env-file", script, request],
		{ cwd: home, env, stderr: "pipe", timeout: 15_000 },
	)
	const [status, error, output] = await Promise.all([
		child.exited,
		child.stderr.text(),
		child.stdout.text(),
	])
	if (status !== 0) throw new Error(error)
	return parseDiscovery(output)
}

const discover = async (
	config: object,
	files: Record<string, string>,
	skill: string | null = null,
): Promise<ReturnType<typeof parseDiscovery>> => {
	const home = await mkdtemp(join(tmpdir(), "bench-discovery-"))
	try {
		const inputs = { "config.yml": JSON.stringify(config), ...files }
		await Promise.all(
			Object.entries(inputs).map(async ([file, text]) =>
				globalThis.Bun.write(join(home, file), text),
			),
		)
		return await probe(home, skill)
	} finally {
		await rm(home, { force: true, recursive: true })
	}
}

const worker = (name: string, selector = `@${name}`): string =>
	`---\nname: ${name}\ndescription: Check\nmodel: "${selector}"\n---\nCheck.`

describe("profile discovery in OMP", () => {
	it("counts matching workers but includes every model in approval", async () => {
		const modelRoles = {
			disabled: "vendor/disabled",
			forced: "vendor/forced",
			missing: "vendor/missing",
			multiple: "vendor/multiple",
			redirected: "vendor/redirected",
			shadowed: "vendor/shadowed",
			valid: "vendor/valid:high",
		}
		const task = {
			agentModelOverrides: {
				forced: "@forced",
				multiple: ["@multiple", "@valid"],
				redirected: "@valid",
			},
			disabledAgents: ["disabled"],
		}
		const found = await discover(
			{ modelRoles, task },
			{
				".omp/agents/local.md": worker("shadowed", "@valid"),
				"agents/disabled.md": worker("disabled"),
				"agents/forced.md": worker("forced", "@valid"),
				"agents/multiple.md": worker("multiple"),
				"agents/redirected.md": worker("redirected"),
				"agents/shadowed.md": worker("shadowed"),
				"agents/valid.md": worker("valid"),
			},
		)
		expect(found.roles).toStrictEqual({
			forced: "vendor/forced",
			valid: "vendor/valid",
		})
		expect(found.models.toSorted()).toStrictEqual(
			Object.keys(modelRoles).map((role) => `vendor/${role}`),
		)
	})

	it("refuses a role with multiple billing targets", async () => {
		await expect(
			discover({ modelRoles: { worker: [model, "vendor/other"] } }, {}),
		).rejects.toThrow(/modelRoles.worker requires one exact provider\/model/u)
	})

	it("excludes a configured worker when spawn depth is zero", async () => {
		const found = await discover(
			{ modelRoles: { worker: model }, task: { maxRecursionDepth: 0 } },
			{ "agents/worker.md": worker("worker") },
		)
		expect(found.roles).toStrictEqual({})
	})

	it("requires the precise skill file, not just its name", async () => {
		const path = "skills/demo/SKILL.md"
		const text = "---\nname: demo\ndescription: Run checks.\n---\nCheck."
		const found = await discover({}, { [path]: text }, path)
		expect(found.models).toStrictEqual([])
		await expect(
			discover({}, { ".omp/skills/demo/SKILL.md": text }, path),
		).rejects.toThrow(/expected a discoverable skill named demo/u)
	})
})
