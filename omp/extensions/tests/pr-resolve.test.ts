import { expect, test } from "bun:test"

import { trimLog } from "../pr-resolve.ts"

test("overlapping errors share context without pulling in neighboring steps", () => {
	const failure = [
		"##[group]Run tests",
		"starting",
		"##[error]first",
		"detail",
		"##[error]second",
		"last detail",
	]
	const log = [
		"unrelated output",
		failure[0],
		"shell: bash",
		"##[endgroup]",
		...failure.slice(1),
		"##[group]Run cleanup",
		"##[endgroup]",
		"success",
	]
	expect(trimLog(log.join("\n"))).toBe(failure.join("\n"))
})

test("only a gap between error windows inserts an ellipsis", () => {
	const lead = Array.from({ length: 40 }, (_, i) => `context ${i}`)
	const first = ["##[error]first", "one", "two", "three"]
	const last = [...lead, "##[error]last"]
	expect(trimLog([...first, ...last].join("\n"))).toBe(
		[...first, ...last].join("\n"),
	)
	expect(trimLog([...first, "omitted", ...last].join("\n"))).toBe(
		[...first, "...", ...last].join("\n"),
	)
})
