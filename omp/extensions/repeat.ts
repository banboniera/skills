import { readFile } from "node:fs/promises"
import type { ExtensionAPI, SessionStopEvent } from "@oh-my-pi/pi-coding-agent"

const USAGE =
	"/repeat N TASK | /repeat until CONDITION max N TASK | /repeat until CONDITION -- TASK or /command (default max 10)"
const DEFAULT_LIMIT = 10
const COUNT = /^(?<limit>[1-9]\d*)\s+(?<task>.+)$/su
const UNTIL =
	/^until\s+(?<condition>.+?)\s+(?:max\s+(?<limit>\S+)|--)\s+(?<task>.+)$/su
const COMMAND = /^until\s+(?<condition>.+?)\s+(?<task>\/\S+.*)$/su
const NESTED = /^\/repeat(?:\s|$)/u
const NEWLINE = /[\r\n\u2028\u2029]/u
const CHECK = /^(?!p\d+\s)[^=;]+=(?:pass|fail|blocked|not run)$/u
const REPORT =
	"One plain line: copy a prefix below and append current checks only (lint=pass; tests=fail). Values: pass, fail, blocked, not run. Include an observed result."

interface Run {
	condition?: string
	correcting: boolean
	failures: string[]
	instructions: string
	limit: number
	pass: number
	session: string
	summary?: { original: string; rendered: string }
	task: string
}

function parse(args: string) {
	const fields = (COUNT.exec(args) ?? UNTIL.exec(args) ?? COMMAND.exec(args))
		?.groups
	if (!fields || NESTED.test(fields.task)) return null
	const limit = Number(fields.limit ?? DEFAULT_LIMIT)
	if (!Number.isSafeInteger(limit) || limit < 1) return null
	return { condition: fields.condition, limit, task: fields.task }
}

function label(run: Run) {
	return `Pass ${run.pass}/${run.limit}`
}

function progress(run: Run) {
	return `${run.pass - 1}/${run.limit} completed`
}

// Prompt and validator use the same set of legal transitions.
function choices(run: Run) {
	const current = label(run)
	const options = new Map<string, string>()
	if (run.condition) {
		if (run.pass === 1)
			options.set(`Pass 0/${run.limit} met:`, "Already true before work")
		options.set(`${current} met:`, "True after this pass")
		options.set(`${current} unmet:`, "False after this pass")
	} else {
		options.set(`${current} done:`, "Pass finished, even if a check failed")
	}
	options.set(
		`${current} blocked:`,
		"Cannot finish or verify; use name=blocked",
	)
	return options
}

function prompt(run: Run) {
	const { condition, instructions, task } = run
	const lines: string[] = []
	if (run.correcting) {
		lines.push(
			`Correct ${label(run)} only. Do not redo work or call tools. If uncertain, report blocked.`,
		)
	} else {
		lines.push(instructions, `Request: ${JSON.stringify({ condition, task })}`)
		const precheck =
			condition && run.pass === 1
				? "Check first. If already true, skip the task and report zero passes. Otherwise "
				: ""
		lines.push(
			`${label(run)}: ${precheck}run the task once${condition ? ", then check the condition" : ""}.`,
		)
	}
	lines.push(REPORT)
	for (const [prefix, meaning] of choices(run))
		lines.push(`${meaning} → ${prefix}`)
	return lines.join("\n")
}

function result(run: Run, text: string) {
	const line = text.trim()
	if (NEWLINE.test(line)) return null
	const prefix = line.slice(0, line.indexOf(":") + 1)
	if (!choices(run).has(prefix)) return null
	const checks = line
		.slice(prefix.length)
		.split(";")
		.map((check) => check.trim())
	if (checks.some((check) => !CHECK.test(check))) return null
	if (checks.every((check) => check.endsWith("=not run"))) return null
	const isBlocked = checks.some((check) => check.endsWith("=blocked"))
	if (isBlocked !== prefix.endsWith(" blocked:")) return null
	return {
		checks,
		isBlocked,
		isFinal: isBlocked || prefix.endsWith(" met:") || run.pass === run.limit,
		isUnmet: prefix.endsWith(" unmet:"),
	}
}

function nextPass(run: Run, checks: string[]) {
	for (const check of checks)
		if (check.endsWith("=fail")) run.failures.push(`p${run.pass} ${check}`)
	run.pass += 1
	run.correcting = false
	return { reason: prompt(run) }
}

function correct(run: Run) {
	if (run.correcting) return { warning: `Unverified result; ${progress(run)}.` }
	run.correcting = true
	return { reason: prompt(run) }
}

function advance(
	run: Run,
	event: SessionStopEvent,
): { reason?: string; warning?: string } {
	const message = event.last_assistant_message
	if (
		event.signal.aborted ||
		message?.role !== "assistant" ||
		message.stopReason !== "stop"
	)
		return { warning: `Repeat interrupted; ${progress(run)}.` }
	const text = message.content
		.filter((part) => part.type === "text")
		.map((part) => part.text)
		.join("\n")
	const report = result(
		run,
		text === run.summary?.rendered ? run.summary.original : text,
	)
	if (!report) return correct(run)
	if (report.isBlocked) return { warning: `Blocked; ${progress(run)}.` }
	if (report.isFinal)
		return report.isUnmet
			? { warning: `Condition unmet after ${run.pass} passes.` }
			: {}
	return nextPass(run, report.checks)
}

function onReset(pi: ExtensionAPI, reset: () => void) {
	pi.on("session_clear", reset)
	pi.on("session_switch", reset)
	pi.on("session_branch", reset)
	pi.on("session_tree", reset)
	pi.on("session_shutdown", reset)
}

function onContext(pi: ExtensionAPI, active: () => Run | undefined) {
	// Add history to the final message only. Never count it as current evidence.
	pi.on("assistant_message", ({ message }, ctx) => {
		const run = active()
		if (
			!run?.failures.length ||
			run.session !== ctx.sessionManager.getSessionId() ||
			message.stopReason !== "stop"
		)
			return {}
		const parts = message.content.filter((block) => block.type === "text")
		if (parts.length !== 1) return {}
		const [part] = parts
		const original = part.text
		if (!result(run, original)?.isFinal) return {}
		const rendered = `${original.trim()}; ${run.failures.join("; ")}`
		run.summary = { original, rendered }
		return {
			content: message.content.map((block) =>
				block === part ? { ...part, text: rendered } : block,
			),
		}
	})
	pi.on("session.compacting", (event): { context: string[] } | undefined => {
		const run = active()
		if (!run || run.session !== event.sessionId) return undefined
		return {
			context: [
				prompt(run),
				`Preserve progress (${progress(run)}), evidence, scope, approvals and pending work.`,
			],
		}
	})
}

export default function repeat(pi: ExtensionAPI) {
	let run: Run | undefined
	function reset() {
		run = undefined
	}
	onReset(pi, reset)
	onContext(pi, () => run)
	pi.on("input", (_event, ctx) => {
		if (run) ctx.ui.notify(`Repeat interrupted; ${progress(run)}.`, "warning")
		reset()
	})
	pi.on(
		"session_stop",
		(event, ctx): { decision: "block"; reason: string } | undefined => {
			if (!run || run.session !== event.session_id) return undefined
			const { reason, warning } = advance(run, event)
			if (reason) return { decision: "block", reason }
			reset()
			if (warning) ctx.ui.notify(warning, "warning")
			return undefined
		},
	)
	pi.registerCommand("repeat", {
		description: USAGE,
		handler: async (args, ctx) => {
			const request = parse(args.trim())
			if (!request) return ctx.ui.notify(USAGE, "error")
			if (run || !ctx.isIdle() || ctx.agent.kind !== "main")
				return ctx.ui.notify(
					"Start /repeat in an idle main session.",
					"warning",
				)
			const session = ctx.sessionManager.getSessionId()
			const instructions = await readFile(
				new URL("./repeat.md", import.meta.url),
				"utf8",
			)
			if (run || !ctx.isIdle() || session !== ctx.sessionManager.getSessionId())
				return ctx.ui.notify("Session changed; repeat not started.", "warning")
			run = {
				...request,
				correcting: false,
				failures: [],
				instructions,
				pass: 1,
				session,
			}
			return pi.sendUserMessage(prompt(run)).catch((error) => {
				reset()
				throw error
			})
		},
	})
}
