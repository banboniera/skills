import { advance, parse, pause, prompt, receive } from "./repeat/run.ts"

import type { Run } from "./repeat/run.ts"
import type {
	ExtensionAPI,
	ExtensionContext,
	ToolResultEvent,
} from "@oh-my-pi/pi-coding-agent"

const USAGE =
	"/repeat [N] instruction — in an idle main session, work until the goal is met. Use a positive integer N to limit passes. Send /repeat alone to resume a saved run."
const COMMAND = /^\/(?<name>[^\s/]+)(?:\s+(?<args>[\s\S]*))?$/u
const LINE_BREAK = /\r?\n/gu

const ENTRY = "repeat-run"

type RepeatHost = Pick<
	ExtensionAPI,
	"appendEntry" | "on" | "registerCommand" | "sendUserMessage"
>

type RepeatState = {
	run: Run | null
	save: (run: Run | null) => void
	/** Idle until a background job or child wakes the run. */
	waiting: boolean
}

// `sendUserMessage` bypasses OMP's slash expansion. Render once, before adding
// the pass instructions, so neither those nor later summaries become arguments.
const expand = async (
	{ name, args = "" }: Record<string, string>,
	cwd: string,
): Promise<string | undefined> => {
	const { loadSlashCommands, renderFileSlashCommand } =
		await import("@oh-my-pi/pi-coding-agent/extensibility/slash-commands")
	const commands = await loadSlashCommands({ cwd })
	const command = commands.find((item) => item.name === name)
	if (!command || command.side) return undefined
	// OMP splits on spaces and tabs, but pasted path lists also use newlines.
	const input = name === "simplify" ? args.replaceAll(LINE_BREAK, " ") : args
	return renderFileSlashCommand(command, input)
}

const didChangeFile = (event: ToolResultEvent): boolean => {
	if (event.isError) return false
	if (event.toolName === "edit" || event.toolName === "ast_edit") return true
	return (
		event.toolName === "write" &&
		typeof event.input.path === "string" &&
		!event.input.path.includes("://")
	)
}

const isRun = (value: unknown): value is Run =>
	typeof value === "object" && value !== null && "instruction" in value

const trackSession = (pi: RepeatHost): RepeatState => {
	const state: RepeatState = {
		run: null,
		waiting: false,
		save(run) {
			if (state.run === run) return
			state.run = run
			pi.appendEntry(ENTRY, run)
		},
	}
	const restore = (_event: unknown, ctx: ExtensionContext): void => {
		const entry = ctx.sessionManager
			.getBranch()
			.findLast((item) => item.type === "custom" && item.customType === ENTRY)
		const run = entry?.type === "custom" ? entry.data : null
		// The unsaved part of the interrupted pass may have changed files.
		state.run = isRun(run) ? { ...run, edited: true } : null
		state.waiting = false
	}
	pi.on("session_start", restore)
	pi.on("session_switch", restore)
	pi.on("session_branch", restore)
	pi.on("session_tree", restore)
	pi.on("session_clear", () => {
		state.save(null)
	})
	// Forget without storing: the saved run resumes when the session reopens.
	pi.on("session_shutdown", () => {
		state.run = null
	})
	return state
}

const onTurn = (pi: RepeatHost, state: RepeatState): void => {
	pi.on("agent_end", ({ willContinue }, ctx) => {
		state.waiting = Boolean(willContinue)
		const { run } = state
		if (!willContinue && run?.status === "active") {
			state.save(pause(run, ctx))
		}
	})
	pi.on("input", ({ source, text }, ctx) => {
		const { run } = state
		if (!run || source === "extension") return
		const steering = state.waiting || !ctx.isIdle()
		state.save(receive(run, text.trim(), steering, ctx))
	})
	pi.on("tool_result", (event) => {
		const { run } = state
		if (!run) return
		run.worked = true
		run.edited ||= didChangeFile(event)
	})
	pi.on("session.compacting", (): { context: string[] } | undefined =>
		state.run?.status === "active"
			? { context: [prompt(state.run)] }
			: undefined,
	)
	pi.on(
		"session_stop",
		(event, ctx): { decision: "block"; reason: string } | undefined => {
			const { run } = state
			const reply = event.last_assistant_message
			// After an error, `agent_end` pauses the run.
			if (
				run?.status !== "active" ||
				reply?.role !== "assistant" ||
				reply.stopReason === "error"
			) {
				return undefined
			}
			const next = advance(run, reply, ctx)
			state.save(next)
			return next?.status === "active"
				? { decision: "block", reason: prompt(next) }
				: undefined
		},
	)
}

export default function repeat(pi: RepeatHost): void {
	const state = trackSession(pi)
	onTurn(pi, state)
	pi.registerCommand("repeat", {
		description: USAGE,
		handler: async (args, ctx) => {
			const input = args.trim()
			const run: Run | null = input
				? parse(input)
				: state.run && { ...state.run, status: "active" }
			if (!run) {
				ctx.ui.notify(USAGE, "error")
				return
			}
			const command = input ? COMMAND.exec(run.instruction) : null
			if (command?.groups) {
				const instruction = await expand(command.groups, ctx.cwd)
				if (!instruction?.trim()) {
					ctx.ui.notify(
						"Use plain text or a Markdown command that expands to a nonempty prompt. Side commands aren't supported.",
						"error",
					)
					return
				}
				run.instruction = instruction
			}
			// Check last: the user may have sent something while commands loaded.
			if (!ctx.isIdle() || ctx.agent.kind !== "main") {
				ctx.ui.notify("Send /repeat in an idle main session.", "warning")
				return
			}
			const saved = state.run
			state.save(run)
			try {
				await pi.sendUserMessage(prompt(run))
			} catch (error) {
				if (state.run === run) state.save(saved)
				throw error
			}
		},
	})
}
