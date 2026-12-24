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
const CANCEL =
	/^(?:please\s+)?\/?(?:stop|cancel|abort|pause)(?:\s+(?:repeating|\/?repeat|now))?[.!]*$/iu
const NEWLINE = /[\r\n\u2028\u2029]/u
const COMMAND = /^\/(?<name>[^\s/]+)(?:\s+(?<args>[\s\S]*))?$/u
const LINE_BREAK = /\r?\n/gu
const ITERATIVE = /^\/?(?:simplify|refine|improve|trim-comments)(?:\s|$)/iu

const PASS_DEFAULTS = { edited: false, review: false, steered: false }

type Run = typeof PASS_DEFAULTS & {
	instruction: string
	iterative: boolean
	limit: number
	pass: number
	paused: boolean
}

const parse = (input: string): Pick<Run, "instruction" | "limit"> | null => {
	const prefix = NUMBER.exec(input)
	const limit = prefix ? Number(prefix[0]) : DEFAULT_LIMIT
	if (!Number.isSafeInteger(limit) || limit < 1) return null
	const instruction = prefix ? input.slice(prefix[0].length) : input
	if (!instruction || NESTED.test(instruction)) return null
	return { instruction, limit }
}

// `sendUserMessage` bypasses OMP's slash expansion. Render once, before adding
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
Use only evidence from ${pass}. Do not edit, run commands or repeat the task. If unsure, report blocked.`
		: `${run.instruction}

${pass}: Follow later user instructions. If the user stops or replaces the task, stop this pass.
If the user asks a question, answer it before continuing the pass.
Preserve progress, scope, constraints and approvals. Never repeat completed side effects.
Do not make cosmetic changes for their own sake or undo earlier improvements.
For iterative work, reassess the full scope on every pass. For a concrete goal, check whether it is already met.
If work remains, do one pass and verify the result.`
	const goal = run.iterative
		? "This task is iterative."
		: "For a concrete goal, report done as soon as you verify it is met. Open-ended improvements are iterative."
	const choices = VERDICTS.map(
		([status, explanation]) => verdictPrefix(pass, status) + explanation,
	)
	return `${action}

Choose the verdict
If you cannot proceed or verify the result, report blocked.
${goal}
For iterative work:
- Report unmet after any meaningful improvement, even if all checks pass.
- Report done only if this pass reassessed the full scope and found no worthwhile change.

Report the verdict
Skip this section only if the user stopped or replaced the task. A question or clarification alone does not end the pass.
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
		...PASS_DEFAULTS,
		iterative: ITERATIVE.test(request.instruction),
		pass: 1,
		paused: false,
	}
}

const advance = (
	run: Run,
	event: SessionStopEvent,
	ctx: ExtensionContext,
): Run | undefined => {
	const result = verdict(run, event)
	if (result === "missing") {
		// After user input, an ordinary answer may belong to a different task.
		// Only a verdict for this pass authorizes another one.
		if (!run.steered && !run.review) return { ...run, review: true }
		ctx.ui.notify("Stopped: no valid pass verdict. Goal unverified.", "warning")
		return undefined
	}

	// Iterative work converges only after a pass that changes no files.
	const needsCleanPass = result === "done" && run.iterative && run.edited
	if (result !== "unmet" && !needsCleanPass) return undefined
	if (run.pass >= run.limit) {
		ctx.ui.notify(`Goal unmet at the ${run.limit}-pass limit.`, "warning")
		return undefined
	}
	return { ...run, ...PASS_DEFAULTS, pass: run.pass + 1 }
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

type RepeatState = { run: Run | undefined }

const onLifecycle = (pi: RepeatHost, state: RepeatState): void => {
	const reset = (): void => {
		state.run = undefined
	}
	// Idle also means paused while a background job or child can wake the run.
	pi.on("agent_end", ({ willContinue }) => {
		if (!willContinue) reset()
		else if (state.run) state.run.paused = true
	})
	pi.on("agent_start", () => {
		if (state.run) state.run.paused = false
	})
	pi.on("input", ({ text }, ctx) => {
		const { run } = state
		if (!run) return
		if ((!run.paused && ctx.isIdle()) || CANCEL.test(text.trim())) reset()
		else run.steered = true
	})
	pi.on("session_clear", reset)
	pi.on("session_switch", reset)
	pi.on("session_branch", reset)
	pi.on("session_tree", reset)
	pi.on("session_shutdown", reset)
	pi.on("tool_result", (event) => {
		if (state.run) state.run.edited ||= didChangeFile(event)
	})
	pi.on("session.compacting", (): { context: string[] } | undefined =>
		state.run ? { context: [prompt(state.run)] } : undefined,
	)
	pi.on(
		"session_stop",
		(event, ctx): { decision: "block"; reason: string } | undefined => {
			if (!state.run) return undefined
			const next = advance(state.run, event, ctx)
			state.run = next
			return next ? { decision: "block", reason: prompt(next) } : undefined
		},
	)
}

export default function repeat(pi: RepeatHost): void {
	const state: RepeatState = { run: undefined }
	onLifecycle(pi, state)
	pi.registerCommand("repeat", {
		description: USAGE,
		handler: async (args, ctx) => {
			const current = start(args, ctx, Boolean(state.run))
			if (!current) return
			state.run = current
			try {
				const instruction = await expand(current.instruction, ctx.cwd)
				// Input or a session change may reset the run while commands load.
				if (state.run !== current) return
				if (!instruction?.trim()) {
					state.run = undefined
					ctx.ui.notify("Expected a regular Markdown command.", "error")
					return
				}
				current.instruction = instruction
				await pi.sendUserMessage(prompt(current))
			} catch (error) {
				if (state.run === current) state.run = undefined
				throw error
			}
		},
	})
}
