import { afterEach, beforeEach, expect, test } from "bun:test"
import { mkdirSync, mkdtempSync, rmSync } from "node:fs"
import { tmpdir } from "node:os"
import { join } from "node:path"

import { saveJson } from "../scripts/core.ts"
import { pair } from "../scripts/suite/profiles.ts"
import { problems } from "../scripts/suite/suite.ts"

let root: string
let a: string
let b: string
beforeEach(() => {
	root = mkdtempSync(join(tmpdir(), "bench-calibration-"))
	a = join(root, "a.json")
	b = join(root, "b.json")
})
afterEach(() => {
	rmSync(root, { force: true, recursive: true })
})

test("noise cannot confirm or authorize a pilot", () => {
	const contract = {
		behavior: "Measure repeatability",
		calibration: true,
		min_effect: 0,
		max_cost_ratio: 1,
	}
	const item = {
		family: "fix",
		kind: "target",
		id: "fix",
		prompt: "Correct the total",
		checks: [{ name: "total", run: "test -f total" }],
		reference: { overlay: "good" },
		wrong: [{ overlay: "bad" }],
		source: "local",
		origin: "arithmetic",
		author: { agent: "owner", model: "human" },
	}
	const cases = [
		item,
		{ ...item, id: "gate", kind: "control", family: "other" },
	]
	expect(problems({ cases, contract })).toStrictEqual([])
	expect(problems({ cases, contract, confirm: true })).not.toStrictEqual([])
	expect(
		problems({ cases, contract: { ...contract, pilot: "Stop on regression" } }),
	).not.toStrictEqual([])
})

test("an empty directory is a real environment difference", () => {
	mkdirSync(join(root, "empty"))
	saveJson(a, {})
	saveJson(b, { files: { "project/build": "empty" } })
	expect(() => pair(a, b, join(root, "noise"), { calibration: true })).toThrow(
		"identical",
	)
})

test("only calibration accepts identical materialized profiles", () => {
	saveJson(a, { tools: ["read", "grep"] })
	saveJson(b, { tools: ["grep", "read"] })
	expect(() => pair(a, b, join(root, "experiment"))).toThrow("identical")
	const profiles = pair(a, b, join(root, "noise"), { calibration: true })
	expect(profiles.baseline.project).not.toBe(profiles.candidate.project)
	saveJson(b, { tools: ["read"] })
	expect(() =>
		pair(a, b, join(root, "different"), { calibration: true }),
	).toThrow("identical")
})
