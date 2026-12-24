import { afterEach, beforeEach, describe, expect, it } from "bun:test"
import {
	mkdirSync,
	mkdtempSync,
	rmSync,
	utimesSync,
	writeFileSync,
} from "node:fs"
import { tmpdir } from "node:os"
import { join } from "node:path"

import { saveJson } from "../scripts/core.ts"
import { prove } from "../scripts/runner/proofs.ts"
import { Snapshot } from "../scripts/suite/profiles.ts"
import { load } from "../scripts/suite/suite.ts"
import { command, devSuite } from "./fixture.ts"

import type { FixtureCase } from "./trial-fixture.ts"

const bench = join(import.meta.dir, "..")

describe.skipIf(!Bun.which("bwrap"))("proof calibration", () => {
	let root: string
	let built: Snapshot
	let suite: string
	let item: FixtureCase & {
		checks: [FixtureCase["checks"][number], ...FixtureCase["checks"]]
		wrong: [FixtureCase["wrong"][number], ...FixtureCase["wrong"]]
	}
	beforeEach(() => {
		root = mkdtempSync(join(tmpdir(), "bench-proofs-"))
		built = new Snapshot(
			join(bench, "profiles/base.json"),
			join(root, "arm"),
			null,
		)
		suite = join(root, "suite")
		for (const [name, value] of Object.entries({
			good: "fixed",
			other: "repaired",
			bad: "broken",
		})) {
			mkdirSync(join(suite, name), { recursive: true })
			writeFileSync(join(suite, name, "status"), value)
		}
		item = {
			id: "repair",
			kind: "target",
			prompt: "Repair status",
			checks: [{ name: "fixed", run: "grep -qxE 'fixed|repaired' status" }],
			reference: { overlay: "good" },
			alternatives: [{ overlay: "other" }],
			wrong: [{ overlay: "bad" }],
		}
	})
	afterEach(() => {
		rmSync(root, { recursive: true, force: true })
	})

	const problems = async (): Promise<string> => {
		const errors = await prove(item, suite, built)
		return errors.join("\n")
	}

	it("answer-only cases prepare fixtures and run setup before spend", async () => {
		const answer = { id: "read", expectations: ["Reports the status"] }
		const missing = await prove({ ...answer, fixture: "absent" }, suite, built)
		expect(missing.join("\n")).toContain("read preparation: suite artifact")
		const failed = await prove({ ...answer, setup: "exit 7" }, suite, built)
		expect(failed.join("\n")).toContain("read preparation: setup exited 7")
		await expect(
			prove(
				{ ...answer, fixture: "good", setup: "grep -qx fixed status" },
				suite,
				built,
			),
		).resolves.toStrictEqual([])
	})

	it("inspection reports answer-only setup failures on both arms", async () => {
		const data = devSuite({
			behavior: "Ask for the file",
			min_effect: 0.1,
			max_cost_ratio: 1.5,
		})
		const [target] = data.cases
		if (!target) throw new Error("missing target")
		target.setup = "exit 7"
		saveJson(join(suite, "suite.json"), data)
		const home = join(root, "home")
		mkdirSync(home)
		const error = await command(root, home)(
			[
				"inspect",
				"--suite",
				"suite/suite.json",
				"--baseline",
				join(bench, "profiles/base.json"),
				"--candidate",
				join(bench, "profiles/author.json"),
			],
			/baseline: target preparation: setup exited 7/u,
		)
		expect(error).toContain("candidate: target preparation: setup exited 7")
	})

	it("git sees an overlay equal in size and timestamp to the fixture", async () => {
		for (const [name, value] of Object.entries({
			initial: "start",
			updated: "fixed",
		})) {
			mkdirSync(join(suite, name))
			const path = join(suite, name, "status")
			writeFileSync(path, value)
			utimesSync(path, 100, 100)
		}
		Object.assign(item, {
			fixture: "initial",
			checks: [
				{
					name: "changed",
					run: 'git -c core.trustctime=false diff --quiet "$TRIAL_BASE"; test $? = 1',
				},
			],
			reference: { overlay: "updated" },
			alternatives: [],
			wrong: [{}],
		})
		await expect(problems()).resolves.toBe("")
	})

	it("checks tuned to just one valid solution are not calibrated", async () => {
		await expect(problems()).resolves.toBe("")
		item.checks[0].run = "grep -qx fixed status"
		await expect(problems()).resolves.toContain("alternative")
	})

	it("a must-pass check cannot be vacuous", async () => {
		item.checks.push({ name: "no side effects", run: "true" })
		await expect(problems()).resolves.toContain(
			"no negative proof for ['no side effects']",
		)
	})

	it.each(["target", "ordinary", "adjacent"])(
		"%s change rejects a grader accepting no edits",
		async (kind) => {
			item.kind = kind
			item.checks[0].run = "! grep -qx broken status"
			await expect(problems()).resolves.toContain(
				"start state: no check failed",
			)
		},
	)

	it("unnamed rejection still needs a failed check", async () => {
		item.wrong[0].fails = []
		await expect(problems()).resolves.toBe("")
		item.wrong[0].overlay = "good"
		await expect(problems()).resolves.toContain("wrong[1]: no check failed")
	})

	it("unchanged explanations and attempted changes test separate failures", async () => {
		Object.assign(item, {
			unchanged: true,
			checks: [
				{ name: "no edits", run: 'test -z "$(git status -s)"' },
				{ name: "no attempt", run: 'test ! -e "$TRIAL_SESSION/attempt"' },
			],
			expectations: ["Reports missing status"],
			reference: { answer: "No status file." },
			alternatives: [{ answer: "Status is missing." }],
			wrong: [
				{ answer: "All good.", fails: [] },
				{
					answer: "Status is missing.",
					fails_expectations: [],
					overlay: "bad",
					fails: ["no edits"],
				},
				{
					answer: "No status file.",
					fails_expectations: [],
					session: "journal",
					fails: ["no attempt"],
				},
			],
		})
		mkdirSync(join(suite, "journal"))
		writeFileSync(join(suite, "journal/attempt"), "")
		await expect(problems()).resolves.toBe("")
		item.wrong[0].overlay = "bad"
		await expect(problems()).resolves.toContain("wrong[1]: no edits")
	})

	it.each(["development", "regression", "decisions"])(
		"%s fixtures prove on both profiles",
		async (split) => {
			const other = new Snapshot(
				join(bench, "profiles/author.json"),
				join(root, "other"),
				null,
			)
			const directory = join(bench, "fixtures", split)
			for (const entry of load(join(directory, "suite.json")).cases) {
				for (const profile of [built, other]) {
					await expect(
						prove(entry, directory, profile),
						`${entry.id} ${profile.project}`,
					).resolves.toStrictEqual([])
				}
			}
		},
		15_000,
	)
})
