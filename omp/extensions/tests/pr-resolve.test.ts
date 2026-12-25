import { expect, test } from "bun:test"

import { renderFeedback } from "../pr/feedback.ts"
import { trimLog } from "../pr/logs.ts"

test("links to a reviewed line can carry separate feedback", () => {
	const author = { login: "reviewer", __typename: "User" }
	const followUp = "- Also handle [empty inputs](/blob/abc/main.ts#L1)"
	const feedback = renderFeedback({
		pullRequest: {
			author,
			title: "Parse inputs",
			body: "",
			base: "main",
			viewer: "me",
			threadsTruncated: false,
			threads: [
				{
					id: "thread",
					isResolved: false,
					isOutdated: false,
					path: "main.ts",
					line: 1,
					comments: {
						nodes: [{ author, databaseId: 7, body: "Reject negative values." }],
					},
				},
			],
		},
		comments: [{ author, body: followUp }],
		reviews: [
			{
				author: { login: "coderabbitai", __typename: "Bot" },
				body: "<details><summary>Suggestions</summary>Check overflow (#discussion_r7)<details><summary>Prompt for AI</summary>Duplicate instructions</details></details>",
			},
		],
		checks: { failedChecks: [], pendingChecks: [] },
	})
	expect(feedback).toContain("Reject negative values.")
	expect(feedback).toContain(followUp)
	expect(feedback).toContain("Check overflow")
	expect(feedback).not.toContain("Duplicate instructions")
})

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

test("errors in cleanup and dependency frames retain their source context", () => {
	const log = [
		"Post job cleanup.",
		'  File "/lib/python3/site-packages/plugin.py", line 5',
		"    flush(output)",
		"    ^^^^^",
		"##[error]Permission denied",
	].join("\n")
	expect(trimLog(log)).toBe(log)
})

test("deep dependency stacks keep the caller and innermost failure", () => {
	const caller = '  File "main.py", line 7'
	const python = Array.from(
		{ length: 20 },
		(_, i) =>
			`  File "/lib/python3/site-packages/plugin.py", line ${i + 1}\n    call()\n    ^^^^^^`,
	)
	const error = "##[error]failed"
	const traceback = trimLog([caller, ...python, error].join("\n"))
	expect(traceback).toContain(caller)
	expect(traceback).toContain(
		"line 20\n    call()\n    ^^^^^^\n##[error]failed",
	)

	const failed = "    at parse (node_modules/parser/index.js:18)"
	const js = Array.from({ length: 50 }, (_, i) => `    at node:internal/${i}`)
	const stack = trimLog([failed, ...js, "    at main.js:7", error].join("\n"))
	expect(stack).toContain(failed)
	expect(stack).toContain("    at main.js:7\n##[error]failed")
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
