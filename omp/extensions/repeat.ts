import type {
	ExtensionAPI,
	ExtensionCommandContext,
	ExtensionContext,
	SessionStopEvent,
	ToolResultEvent,
} from "@oh-my-pi/pi-coding-agent"

const DEFAULT_LIMIT = 10
const USAGE = `/repeat [N] instruction — stop at the goal or after N passes (default ${DEFAULT_LIMIT})`
const NUMBER = /^[+-]?\d+(?:\.\d+)?(?:\s+|$)/u
const NESTED = /^\/repeat(?:\s|$)/u
const NEWLINE = /[\r\n\u2028\u2029]/u
const COMMAND = /^\/(?<name>[^\s/]+)(?:\s+(?<args>[\s\S]*))?$/u
const LINE_BREAK = /\r?\n/gu
const ITERATIVE = /^\/?(?:simplify|refine|improve|trim-comments)(?:\s|$)/iu

type Run = {
	edited: boolean
	instruction: string
	iterative: boolean
	limit: number
	pass: number
	review: boolean
	session: string
}

const parse = (input: string): Pick<Run, "instruction" | "limit"> | null => {
	const prefix = NUMBER.exec(input)
	const limit = prefix ? Number(prefix[0]) : DEFAULT_LIMIT
	if (!Number.isSafeInteger(limit) || limit < 1) return null
	const instruction = prefix ? input.slice(prefix[0].length) : input
	if (!instruction || NESTED.test(instruction)) return null
	return { instruction, limit }
}

// SendUserMessage bypasses OMP's slash expansion. Render once, before adding
// the pass instructions, so neither those nor later summaries become arguments.
const expand = async (
	instruction: string,
	cwd: string,
): Promise<string | undefined> => {
	const invocation = COMMAND.exec(instruction)?.groups
	if (!invocation) return instruction
	const { name, args = "" } = invocation
	// This Bun-only host module is unavailable in standalone Node sessions.
	const { loadSlashCommands, renderFileSlashCommand } =
		await import("@oh-my-pi/pi-coding-agent/extensibility/slash-commands")
	const commands = await loadSlashCommands({ cwd })
	const command = commands.find((item) => item.name === name)
	if (!command || command.side) return undefined
	// OMP splits on spaces and tabs, but pasted path lists also use newlines.
	const input = name === "simplify" ? args.replaceAll(LINE_BREAK, " ") : args
	return renderFileSlashCommand(command, input)
}

const VERDICTS = [
	["unmet", "what improved or what remains and why another pass helps"],
	["done", "evidence the goal is met"],
	[
		"blocked",
		"missing approval, unclear goal, unverifiable result or other blocker",
	],
] as const

const passLabel = (run: Run): string => `Pass ${run.pass}/${run.limit}`

const verdictPrefix = (pass: string, status: string): string =>
	`${pass} ${status}: `

const prompt = (run: Run): string => {
	const pass = passLabel(run)
	const action = run.review
		? `Read-only verdict correction
Do not edit, run commands, or repeat the task. Base your verdict on the evidence from the previous pass. If unsure, report blocked.`
		: `${run.instruction}

${pass}: Preserve progress, the original scope, constraints and approvals. Never repeat completed side effects.
First check whether the goal is met. If not, do one pass and verify the result.`
	const goal = run.iterative
		? "Reassess the full scope for worthwhile improvements each pass."
		: "For a concrete goal, finish as soon as you verify that it is met. For open-ended improvements, reassess the full scope each pass."
	const choices = VERDICTS.map(
		([status, explanation]) => verdictPrefix(pass, status) + explanation,
	)
	return `${action}

When to finish
${goal}
For iterative work:
- Report unmet after any meaningful improvement, even if all checks pass.
- Report done only after a full pass finds no worthwhile change.

Do not make cosmetic changes for their own sake or undo earlier improvements.

Verdict
Give evidence for your verdict. Include earlier failures in the final report.
End with exactly one of these lines. Replace only the explanation after the colon:
${choices.join("\n")}`
}

const verdict = (
	run: Run,
	event: SessionStopEvent,
): (typeof VERDICTS)[number][0] | "stop" | "missing" => {
	const message = event.last_assistant_message
	if (
		event.signal.aborted ||
		message?.role !== "assistant" ||
		message.stopReason !== "stop"
	) {
		return "stop"
	}
	const text = message.content
		.filter((part) => part.type === "text")
		.map((part) => part.text)
		.join("\n")
		.trim()
	const lastLine = text.slice(text.lastIndexOf("\n") + 1)
	if (NEWLINE.test(lastLine)) return "missing"
	const pass = passLabel(run)
	for (const [status] of VERDICTS) {
		if (lastLine.startsWith(verdictPrefix(pass, status))) return status
	}
	return "missing"
}

const start = (
	args: string,
	ctx: ExtensionCommandContext,
	isBusy: boolean,
): Run | undefined => {
	const request = parse(args.trim())
	if (!request) {
		ctx.ui.notify(USAGE, "error")
		return undefined
	}
	if (isBusy || !ctx.isIdle() || ctx.agent.kind !== "main") {
		ctx.ui.notify("Start /repeat in an idle main session.", "warning")
		return undefined
	}
	return {
		...request,
		edited: false,
		iterative: ITERATIVE.test(request.instruction),
		pass: 1,
		review: false,
		session: ctx.sessionManager.getSessionId(),
	}
}

const advance = (
	run: Run,
	event: SessionStopEvent,
	ctx: ExtensionContext,
): Run | undefined => {
	const result = verdict(run, event)
	if (result === "missing") {
		if (!run.review) return { ...run, review: true }
		ctx.ui.notify("Stopped: no valid pass verdict. Goal unverified.", "warning")
	} else if (
		result === "unmet" ||
		// Iterative work converges only after a pass that changes no files.
		(result === "done" && run.iterative && run.edited)
	) {
		if (run.pass < run.limit) {
			return { ...run, edited: false, pass: run.pass + 1, review: false }
		}
		ctx.ui.notify(`Goal unmet at the ${run.limit}-pass limit.`, "warning")
	}
	return undefined
}

const didChangeFile = (event: ToolResultEvent): boolean => {
	if (event.isError) return false
	if (event.toolName === "edit") return true
	return (
		event.toolName === "write" &&
		typeof event.input.path === "string" &&
		!event.input.path.includes("://")
	)
}

type RepeatHost = Pick<
	ExtensionAPI,
	"on" | "registerCommand" | "sendUserMessage"
>

const onReset = (pi: RepeatHost, reset: () => void): void => {
	pi.on("input", reset)
	pi.on("session_clear", reset)
	pi.on("session_switch", reset)
	pi.on("session_branch", reset)
	pi.on("session_tree", reset)
	pi.on("session_shutdown", reset)
}

export const install = (pi: RepeatHost): void => {
	let run: Run | undefined
	const reset = (): void => {
		run = undefined
	}
	onReset(pi, reset)
	pi.on("tool_result", (event, ctx) => {
		if (run?.session === ctx.sessionManager.getSessionId()) {
			run.edited ||= didChangeFile(event)
		}
	})
	pi.on("session.compacting", (event): { context: string[] } | undefined => {
		if (run?.session !== event.sessionId) return undefined
		return { context: [prompt(run)] }
	})
	pi.on(
		"session_stop",
		(event, ctx): { decision: "block"; reason: string } | undefined => {
			if (run?.session !== event.session_id) return undefined
			run = advance(run, event, ctx)
			return run ? { decision: "block", reason: prompt(run) } : undefined
		},
	)
	pi.registerCommand("repeat", {
		description: USAGE,
		handler: async (args, ctx) => {
			const current = start(args, ctx, Boolean(run))
			if (!current) return
			run = current
			try {
				const instruction = await expand(current.instruction, ctx.cwd)
				// Input or a session change may reset the run while commands load.
				if (run !== current) return
				if (!instruction?.trim()) {
					reset()
					ctx.ui.notify("Expected a regular Markdown command.", "error")
					return
				}
				current.instruction = instruction
				await pi.sendUserMessage(prompt(current))
			} catch (error) {
				if (run === current) reset()
				throw error
			}
		},
	})
}

export default function repeat(pi: ExtensionAPI): void {
	install(pi)
}
