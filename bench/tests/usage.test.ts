import { afterEach, beforeEach, expect, test } from "bun:test"
import {
	appendFileSync,
	mkdtempSync,
	readFileSync,
	rmSync,
	writeFileSync,
} from "node:fs"
import { tmpdir } from "node:os"
import { join } from "node:path"
import process from "node:process"
import { fileURLToPath } from "node:url"

import { saveJson } from "../scripts/core.ts"
import { validateUsage } from "../scripts/results/usage.ts"

import type { JsonObject } from "../scripts/core.ts"

let report: string, root: string, usage: string
let data: JsonObject & {
	candidate: { eligible: number; sampled: number; observations: JsonObject[] }
}
const prepare = (mean: unknown, fields: JsonObject = {}): void => {
	const raw = JSON.stringify({
		split: "dev",
		quality: "uncertain",
		mean,
		recommendation: "keep baseline",
		...fields,
	})
	writeFileSync(report, raw)
	data.report_sha256 = new Bun.CryptoHasher("sha256").update(raw).digest("hex")
	saveJson(usage, data)
}

const validate = (): ReturnType<typeof validateUsage> =>
	validateUsage(report, usage)

beforeEach(() => {
	root = mkdtempSync(join(tmpdir(), "usage-"))
	report = join(root, "report.json")
	usage = join(root, "usage.json")
	data = {
		sampling: "Every second eligible task",
		baseline: {
			eligible: 2,
			sampled: 1,
			observations: [{ id: "private1", accepted: true, repair_seconds: 12 }],
		},
		candidate: {
			eligible: 6,
			sampled: 3,
			observations: [
				{
					id: "private2",
					selected: true,
					accepted: true,
					reverted: true,
					corrections: 0,
					review_seconds: 3.5,
					repair_seconds: 0,
				},
				{
					id: "private3",
					selected: false,
					accepted: false,
					abandoned: true,
					corrections: 4,
					review_seconds: 2.5,
					repair_seconds: null,
				},
			],
		},
	}
	prepare(0.25)
})
afterEach(() => {
	rmSync(root, { recursive: true, force: true })
})

test("usage CLI keeps the report immutable and omits identifiers, with per-field denominators", () => {
	const before = readFileSync(report)
	const run = (): { exitCode: number | null; stderr: Buffer; stdout: Buffer } =>
		Bun.spawnSync([
			process.execPath,
			fileURLToPath(new URL("../scripts/bench.ts", import.meta.url)),
			"usage",
			"--report",
			report,
			"--usage",
			usage,
		])
	const result = run()
	expect(result.exitCode, result.stderr.toString()).toBe(0)
	expect(result.stdout.toString()).not.toContain("private")
	expect(readFileSync(report)).toStrictEqual(before)
	const output: unknown = JSON.parse(result.stdout.toString())
	expect(output).toMatchObject({
		candidate: {
			eligible: 6,
			sampled: 3,
			missing_rows: 1,
			metrics: {
				selected: { mean: 0.5 },
				accepted: { mean: 0.5 },
				corrections: { mean: 2 },
				review_seconds: { mean: 3 },
				reverted: { mean: 1, observed: 1, missing: 2 },
				repair_seconds: { mean: 0, observed: 1, missing: 2 },
			},
		},
		candidate_minus_baseline: { repair_seconds: -12 },
		acceptance_direction: "lower",
		same_direction: false,
	})
	appendFileSync(report, "\n")
	const invalid = run()
	expect(invalid.exitCode).toBe(1)
	expect(invalid.stdout.toString()).toBe("")
	expect(invalid.stderr.toString()).toContain("report_sha256")
})

test("confirmation agreement requires directional offline evidence", () => {
	for (const [split, evidence, expected] of [
		["dev", "improved", null],
		["confirm", "inconclusive", null],
		["confirm", "equivalent", null],
		["confirm", "improved", false],
		["confirm", "regressed", true],
	] as const) {
		prepare(evidence === "regressed" ? -0.2 : 0.2, { split, evidence })
		const result = validateUsage(report, usage)
		expect(result.confirmed_same_direction).toBe(expected)
		expect(result.same_direction).toBe(evidence === "regressed")
	}
	prepare(0)
	expect(validateUsage(report, usage).offline.direction).toBe("flat")
	prepare(null)
	expect(validateUsage(report, usage).same_direction).toBeNull()
})

test("invalid runs, calibration and diagnostics make no prediction", () => {
	for (const fields of [
		{ evidence: "invalid" },
		{ contract: { calibration: true } },
		{ contract: { diagnostic: "forced" } },
		{ contract: { diagnostic: "disabled" } },
	]) {
		prepare(1, fields)
		expect(validateUsage(report, usage)).toMatchObject({
			offline: { mean: 1, direction: null },
			same_direction: null,
			acceptance_direction: "lower",
		})
	}
})

test("only weighted roundoff is tolerated", () => {
	for (const sign of [-1, 1]) {
		prepare(sign * 1.0000000000005)
		expect(validateUsage(report, usage).offline.direction).toBe(
			sign === 1 ? "higher" : "lower",
		)
	}
	for (const value of [true, 1.000000000002, "0"]) {
		prepare(value)
		expect(validate).toThrow("mean")
	}
})

test("an unmeasured arm is not a tie", () => {
	data.candidate.observations = []
	prepare(0)
	expect(validateUsage(report, usage)).toMatchObject({
		same_direction: null,
		acceptance_direction: null,
		candidate_minus_baseline: { repair_seconds: null },
		candidate: {
			metrics: { repair_seconds: { mean: null, observed: 0, missing: 3 } },
		},
	})
})

test("contradictory, malformed, duplicate and private observations are excluded by rejection", () => {
	const rows = data.candidate.observations
	const [first] = rows
	for (const change of [
		{ id: " private1 " },
		{ accepted: false },
		{ abandoned: true },
		{ selected: 1 },
		{ review_seconds: -1 },
		{ repair_seconds: "NaN" },
		{ corrections: true },
		{ corrections: 1.5 },
		{ session: "private" },
	]) {
		rows[0] = { ...first, ...change }
		prepare(0)
		expect(validate).toThrow(/candidate.observations/u)
	}
})

test("account for sampling before comparing outcomes", () => {
	for (const sampled of [1, 7]) {
		data.candidate.sampled = sampled
		prepare(0)
		expect(validate).toThrow("sampled")
	}
	data.sampling = " "
	prepare(0)
	expect(validate).toThrow("sampling")
})
