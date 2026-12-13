import type { ExtensionAPI, SessionStopEvent } from "@oh-my-pi/pi-coding-agent"

const DEFAULT_LIMIT = 10
const USAGE = `/repeat [N] instruction — stop at the goal or after N passes (default ${DEFAULT_LIMIT})`
const NUMBER = /^[+-]?\d+(?:\.\d+)?(?:\s+|$)/u
const NESTED = /^\/repeat(?:\s|$)/u
const NEWLINE = /[\r\n\u2028\u2029]/u

interface Run {
	instruction: string
	limit: number
	pass: number
	session: string
}

function parse(input: string) {
	const prefix = NUMBER.exec(input)
	const limit = prefix ? Number(prefix[0]) : DEFAULT_LIMIT
	if (!Number.isSafeInteger(limit) || limit < 1) return null
	const instruction = prefix ? input.slice(prefix[0].length) : input
	if (!instruction || NESTED.test(instruction)) return null
	return { instruction, limit }
}

function marker(run: Run) {
	return `Pass ${run.pass}/${run.limit} unmet: `
}

function prompt(run: Run) {
	return `${run.instruction}

Use the goal in the instruction above. Check it before starting. If unmet, do one pass and verify again. Carry progress forward; preserve scope, constraints and approvals.
If the goal is met or you are blocked, give a final answer with evidence, including earlier failures. Stop if the goal is unclear or cannot be verified.
Only if the goal is still unmet and another pass would help, end your reply with a line starting with "${marker(run)}" followed by the observed result.`
}

function shouldContinue(run: Run, event: SessionStopEvent) {
	const message = event.last_assistant_message
	if (
		event.signal.aborted ||
		message?.role !== "assistant" ||
		message.stopReason !== "stop"
	)
		return false
	const text = message.content
		.filter((part) => part.type === "text")
		.map((part) => part.text)
		.join("\n")
		.trim()
	const lastLine = text.slice(text.lastIndexOf("\n") + 1)
	return lastLine.startsWith(marker(run)) && !NEWLINE.test(lastLine)
}

function onReset(pi: ExtensionAPI, reset: () => void) {
	pi.on("input", reset)
	pi.on("session_clear", reset)
	pi.on("session_switch", reset)
	pi.on("session_branch", reset)
	pi.on("session_tree", reset)
	pi.on("session_shutdown", reset)
}

export default function repeat(pi: ExtensionAPI) {
	let run: Run | undefined
	function reset() {
		run = undefined
	}
	onReset(pi, reset)
	pi.on("session.compacting", (event): { context: string[] } | undefined => {
		if (!run || run.session !== event.sessionId) return undefined
		return { context: [prompt(run)] }
	})
	pi.on(
		"session_stop",
		(event, ctx): { decision: "block"; reason: string } | undefined => {
			if (!run || run.session !== event.session_id) return undefined
			if (shouldContinue(run, event)) {
				if (run.pass < run.limit) {
					run.pass += 1
					return { decision: "block", reason: prompt(run) }
				}
				ctx.ui.notify(`Goal unmet at the ${run.limit}-pass limit.`, "warning")
			}
			reset()
			return undefined
		},
	)
	pi.registerCommand("repeat", {
		description: USAGE,
		handler: async (args, ctx) => {
			const request = parse(args.trim())
			if (!request) {
				ctx.ui.notify(USAGE, "error")
				return
			}
			if (run || !ctx.isIdle() || ctx.agent.kind !== "main") {
				ctx.ui.notify("Start /repeat in an idle main session.", "warning")
				return
			}
			run = { ...request, pass: 1, session: ctx.sessionManager.getSessionId() }
			await pi.sendUserMessage(prompt(run)).catch((error) => {
				reset()
				throw error
			})
		},
	})
}
