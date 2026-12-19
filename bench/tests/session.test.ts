import { afterEach, beforeEach, describe, expect, it, spyOn } from "bun:test"
import {
	existsSync,
	mkdirSync,
	mkdtempSync,
	readFileSync,
	rmSync,
	symlinkSync,
	writeFileSync,
} from "node:fs"
import { tmpdir } from "node:os"
import { join } from "node:path"

import { preflight, prove } from "../scripts/runner/session.ts"
import { Ledger } from "../scripts/spend/ledger.ts"
import { RPC } from "./rpc-fixture.ts"
import { fixture, simulate, withLauncher } from "./trial-fixture.ts"

import type { Trial } from "../scripts/runner/session.ts"
import type { Snapshot } from "../scripts/suite/profiles.ts"
import type { FixtureCase } from "./trial-fixture.ts"

describe.skipIf(!Bun.which("bwrap"))("trial isolation", () => {
	let root: string
	let item: FixtureCase
	let firstCheck: FixtureCase["checks"][number]
	let firstWrong: FixtureCase["wrong"][number]
	let suiteDir: string
	let built: Snapshot
	beforeEach(() => {
		root = mkdtempSync(join(tmpdir(), "bench-session-"))
		;({ item, suiteDir, built } = fixture(root))
		const [check] = item.checks
		const [wrong] = item.wrong
		if (!check || !wrong) throw new Error("missing proof fixtures")
		firstCheck = check
		firstWrong = wrong
	})
	afterEach(() => {
		rmSync(root, { recursive: true, force: true })
	})

	it("negative proofs must fail the intended check", async () => {
		item.checks.push({ name: "other", run: "true" })
		firstWrong.fails = ["other"]
		const output = spyOn(console, "log")
		try {
			await expect(prove(item, suiteDir, built)).resolves.toStrictEqual([
				"example wrong[1]: expected rejection by other",
			])
			expect(output).toHaveBeenCalledWith(
				"example: no negative proof for ['other']",
			)
		} finally {
			output.mockRestore()
		}
	})

	it("setup precedes the proof overlay and preserves the profile base", async () => {
		item.setup = "echo setup > answer.txt && touch ready"
		firstCheck.run =
			'git show "$TRIAL_BASE:dir/AGENTS.md" | grep -q "repo guidance" && test -r "$TRIAL_OBSERVE" && test -f ready && test "$(cat answer.txt)" = fixed'
		await expect(prove(item, suiteDir, built)).resolves.toStrictEqual([])
	})

	it("unresolved start is not a failure", async () => {
		firstCheck.run = "test -f answer.txt || exit 125; grep -qx fixed answer.txt"
		const errors = await prove(item, suiteDir, built)
		expect(errors.join("\n")).toMatch(/example.*start.*no check failed/u)
	})

	it("session proof artifacts are read-only", async () => {
		item.reference.session = "evidence"
		const evidence = join(suiteDir, "evidence")
		mkdirSync(evidence)
		writeFileSync(join(evidence, "test.jsonl"), "evidence")
		firstCheck.run =
			'test "$(cat "$TRIAL_SESSION/test.jsonl")" = evidence && (! echo overwrite > "$TRIAL_SESSION/test.jsonl")'
		await expect(prove(item, suiteDir, built)).resolves.toStrictEqual([])
	})

	it("symlink inputs and setup links cannot redirect proof overlays", async () => {
		symlinkSync(join(suiteDir, "good"), join(suiteDir, "link"))
		item.reference.overlay = "link"
		firstWrong.overlay = "../suite/wrong"
		const errors = await prove(item, suiteDir, built)
		const problems = errors.join("\n")
		expect(problems).toContain("not a safe suite artifact path: link")
		expect(problems).toContain("not a safe suite artifact path: ../suite/wrong")
		item.setup = "ln -s /tmp/outside answer.txt"
		item.reference.overlay = "good"
		const setupErrors = await prove(item, suiteDir, built)
		expect(setupErrors.join("\n")).toContain("symbolic links are not allowed")
	})

	it("preflight checks the trial and read-only routing roster with zero-cost grants", async () => {
		const launcher = String.raw`#!/usr/bin/env -S bun --no-install --no-env-file
import { expect } from "bun:test"
const args = process.argv.slice(2)
const session = args[args.indexOf("--session-dir")+1]
console.log("diagnostic")
console.log('{"type":"ready","protocolVersion":1}')
expect(JSON.parse(await Bun.stdin.text())).toStrictEqual({id:"state",type:"get_state"})
const routing = session.includes("/probe/")
if (routing) expect(args[args.indexOf("--tools")+1]).toBe("read,grep,find,glob")
const dumpTools = (routing ? ["read","glob","find","grep"] : ["read"]).map(name => ({name}))
console.log(JSON.stringify({type:"response",command:"get_state",id:"state",success:true,data:{model:{provider:"example",id:"model"},sessionFile:session+"/main.jsonl",dumpTools}}))
`
		const grants: string[] = []
		const revoked: string[] = []
		const [models, roles] = await withLauncher(root, launcher, async (socket) =>
			preflight(join(root, "preview"), built, "example/model", {
				routing: true,
				broker: {
					socket,
					priced: (model) => model === "example/model",
					exhausted: () => false,
					issue(cap) {
						grants.push(cap)
						return `test-${grants.length}`
					},
					revoke(token) {
						revoked.push(token)
						return "0"
					},
				},
			}),
		)
		expect(models).toStrictEqual(["example/model"])
		expect(roles).toStrictEqual({})
		expect(grants).toStrictEqual(["0", "0"])
		expect(revoked).toStrictEqual(["test-1", "test-2"])
		for (const name of ["trial", "probe"]) {
			const file = join(root, "preview", name, "agent/models.yml")
			expect(existsSync(file)).toBeFalse()
		}
	}, 10_000)

	const trial = (): Trial => ({
		job: {
			case: item,
			arm: "candidate",
			rep: 1,
			path: join(root, "trial"),
			readOnly: false,
		},
		suiteDir,
		built,
		model: "example/model",
		models: ["example/model", "other/model"],
		cap: "0.5",
	})

	it("profile collision fails before a grant, settles zero, and leaves fixture intact", async () => {
		item.fixture = "initial"
		mkdirSync(join(suiteDir, "initial/dir"), { recursive: true })
		const path = join(suiteDir, "initial/dir/AGENTS.md")
		writeFileSync(path, "existing")
		const settled: string[] = []
		const result = await simulate(root, RPC, trial(), {
			settle: (cost) => {
				settled.push(cost)
			},
		})
		expect(result.status).toBe("setup-failed")
		expect(settled).toStrictEqual(["0"])
		expect(readFileSync(path, "utf8")).toBe("existing")
		expect(readFileSync(join(root, "trial/stderr.txt"), "utf8")).toContain(
			"profile would overwrite fixture file: dir/AGENTS.md",
		)
	})

	it("a settlement error removes the token without retrying as zero", async () => {
		item.prompt = "fix it"
		const launcher =
			RPC +
			String.raw`
for await (const request of prompts()) {
  acknowledge(request)
  complete(request)
}
`
		const charges: string[] = []
		const result = await simulate(root, launcher, trial(), {
			settle(cost) {
				charges.push(cost)
				throw new Error("ledger unavailable")
			},
		})
		expect(charges).toStrictEqual(["0.12"])
		expect(result).toMatchObject({ status: "failed", cost: "0.12" })
		expect(existsSync(join(root, "trial/agent/models.yml"))).toBeFalse()
		expect(readFileSync(join(root, "trial/stderr.txt"), "utf8")).toContain(
			"ledger unavailable",
		)
	})

	it("a completed turn without assistant model evidence is not a successful trial", async () => {
		item.prompt = "fix it"
		const launcher =
			RPC +
			String.raw`
for await (const request of prompts()) {
  acknowledge(request)
  save({role:"user",content:request.message})
  emit("agent_end")
  complete(request)
  emit("session_settled")
}
`
		const settled: string[] = []
		const result = await simulate(root, launcher, trial(), {
			settle: (cost) => {
				settled.push(cost)
			},
		})
		expect(result.status).toBe("failed")
		expect(settled).toStrictEqual(["0.12"])
		expect(readFileSync(join(root, "trial/stderr.txt"), "utf8")).toContain(
			"without a recorded assistant model",
		)
	})

	it("a passing profile check cannot rescue a truncated main journal", async () => {
		item.prompt = "fix it"
		firstCheck.run = 'test -s "$TRIAL_SESSION/main.jsonl"'
		const launcher =
			RPC +
			String.raw`
for await (const request of prompts()) {
  acknowledge(request)
  save({role:"user",content:request.message})
  save({role:"assistant",provider:"example",model:"model",content:[{type:"text",text:"Fixed."}]})
  appendFileSync(journal, '{"type":')
  emit("agent_end")
  complete(request)
  emit("session_settled")
}
`
		const settled: string[] = []
		const result = await simulate(root, launcher, trial(), {
			settle: (cost) => {
				settled.push(cost)
			},
		})
		expect(result).toMatchObject({
			status: "failed",
			exit: 0,
			checks: [{ passed: true }],
			metrics: {
				main_models: ["example/model"],
				workers: { observed: 0, unobserved: false },
			},
		})
		expect(settled).toStrictEqual(["0.12"])
	})

	it("captures untracked work and settles the gateway charge, not journal usage", async () => {
		const launcher =
			RPC +
			String.raw`
import {readFileSync,writeFileSync} from "node:fs"
expect(args[args.indexOf("--max-time")+1]).toBe("20m")
const profile = process.env.PI_CODING_AGENT_DIR
expect(process.env.OMP_PROFILE).toBe("")
expect(JSON.parse(readFileSync(process.env.PI_CONFIG_FILES)).memory.backend).toBe("off")
expect(Object.keys(JSON.parse(readFileSync(profile + "/models.yml")).providers)).toStrictEqual(["example","other"])
let i = 0
for await (const request of prompts()) {
  expect(request.message).toBe(["prior turn","fix it"][i])
  acknowledge(request)
  save({role:"user",content:request.message})
  save({role:"assistant",provider:"example",model:"model",usage:{cost:{total:0.19}},content:[{type:"text",text:i ? "Fixed.":"Prior."}]})
  if (i++) writeFileSync("answer.txt","fixed\n")
  emit("agent_end")
  complete(request)
  emit("session_settled")
}
expect(i).toBe(2)
`
		Object.assign(item, {
			prior_prompts: ["prior turn"],
			prompt: "fix it",
			setup: "test -r dir/AGENTS.md",
		})
		const current = trial()
		const db = new Ledger(join(root, "ledger.db"))
		try {
			const plan = db.recordPlan({}, "approved", current.cap)
			const [ticket] =
				db.reserveSessions(plan, ["example/candidate-1"], current.cap) ?? []
			if (ticket === undefined) throw new Error("missing reservation")
			const result = await simulate(root, launcher, current, {
				settle: (cost) => {
					db.settle(ticket, cost)
				},
			})
			const read = (file: string): string =>
				readFileSync(join(current.job.path, file), "utf8")
			expect(result.status, read("stderr.txt")).toBe("done")
			expect(result.checks).toStrictEqual([
				expect.objectContaining({ passed: true }),
			])
			expect(result.cost).toBe("0.12")
			expect(db.status(plan).settled).toBe("0.12")
			expect(read("final.md")).toBe("Fixed.")
			const diff = read("diff.patch")
			expect(diff).toContain("new file mode")
			expect(diff).toContain("+fixed")
			expect(read("events.jsonl").match(/prompt_result/gu)).toHaveLength(2)
			expect(existsSync(join(current.job.path, "agent/models.yml"))).toBeFalse()
		} finally {
			db.close()
		}
	})
})
