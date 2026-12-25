import type { AssistantMessage } from "@oh-my-pi/pi-ai"
import type { ExtensionContext } from "@oh-my-pi/pi-coding-agent"

const NUMBER = /^[+-]?\d+(?:\.\d+)?(?:\s+|$)/u
const CANCEL =
	/^(?:please\s+)?\/?(?:stop|cancel|abort|pause)(?:\s+(?:repeating|\/?repeat|now))?[.!]*$/iu
const RESUME =
	/^(?:please\s+)?(?:continue|proceed|resume|go on|keep going)(?:\s+(?:repeating|working|please))?[.!]*$/iu
const ITERATIVE = /^\/?(?:simplify|refine|improve|trim-comments)(?:\s|$)/iu
const ENDING = /^[*_`]*Goal (?<status>met|blocked|dropped):[*_`]*\s*\S/iu
const MAX_IDLE_PASSES = 2
const PASS_DEFAULTS = { edited: false, idlePasses: 0, worked: false }

export type Run = typeof PASS_DEFAULTS & {
	instruction: string
	iterative: boolean
	limit: number | null
	pass: number
	/** Paused runs need an explicit resume; blocked runs accept any reply. */
	status: "active" | "blocked" | "paused"
}

/** A new run from the command's arguments, or null if they are invalid. */
export const parse = (input: string): Run | null => {
	const prefix = NUMBER.exec(input)
	const limit = prefix ? Number(prefix[0]) : null
	if (limit !== null && (!Number.isSafeInteger(limit) || limit < 1)) return null
	const instruction = prefix ? input.slice(prefix[0].length) : input
	if (!instruction) return null
	return {
		...PASS_DEFAULTS,
		instruction,
		iterative: ITERATIVE.test(instruction),
		limit,
		pass: 1,
		status: "active",
	}
}

export const prompt = (run: Run): string => {
	const limit = run.limit === null ? "" : ` of ${run.limit}`
	const goal = run.iterative
		? "Reassess the full scope. Make and verify worthwhile changes. Declare the goal met only after a full pass with no file edits and nothing worthwhile left to change."
		: "Check the goal. Do and verify any remaining work. For open-ended tasks, declare the goal met only when a full pass finds nothing worthwhile left to change."
	const unfinished =
		run.pass === run.limit
			? "This is the last pass. Report progress across all passes, failures and remaining work. Omit the goal verdict."
			: "After the work for this pass, end your turn with one short sentence to start the next pass. No report or verdict yet. Replies alone don't advance the pass counter."
	return `${run.instruction}

# Repeat until the goal is met (pass ${run.pass}${limit})

Follow later user instructions. Stop work on this task if the user cancels or replaces it. Answer questions before continuing.
Preserve progress, scope, constraints and approvals. Never repeat completed side effects, undo improvements or make cosmetic changes for their own sake.
Use \`ask\` for decisions. Get required approvals before acting. If an answer or approval is missing, defer what depends on it and continue independent work.

${goal}

If the user hasn't stopped or replaced the task and you can still work toward an unmet goal: ${unfinished}

Otherwise report across all passes, including failures. Put exactly one of these verdicts on the last line, with specifics after the colon:
Goal met: evidence
Goal blocked: what you need from the user, only if no useful work can proceed without it
Goal dropped: how the user stopped or replaced the task`
}

const ending = (reply: AssistantMessage): string | undefined => {
	const last = reply.content.findLast(
		(part) => part.type === "text" && part.text.trim() !== "",
	)
	if (last?.type !== "text") return undefined
	const text = last.text.trim()
	const line = text.slice(text.lastIndexOf("\n") + 1)
	return ENDING.exec(line)?.groups?.status?.toLowerCase()
}

export const pause = (
	run: Run,
	ctx: ExtensionContext,
	reason?: string,
): Run => {
	const cause = reason ? `: ${reason}` : ""
	ctx.ui.notify(`Repeat paused${cause}. Send /repeat to resume.`, "warning")
	return { ...run, status: "paused" }
}

/** The run after a turn ends: another pass, a paused run, or none once it is over. */
export const advance = (
	run: Run,
	reply: AssistantMessage,
	ctx: ExtensionContext,
): Run | null => {
	const status = ending(reply)
	if (status === "dropped") return null
	if (status === "blocked") return { ...run, status: "blocked" }
	// Iterative work converges only after a pass that changes no files.
	if (status === "met" && !(run.iterative && run.edited)) return null
	// Answering the user or adding a remark is not a pass.
	if (!run.worked && status !== "met") {
		const idlePasses = run.idlePasses + 1
		return idlePasses < MAX_IDLE_PASSES
			? { ...run, idlePasses }
			: pause({ ...run, idlePasses: 0 }, ctx, "no work in the last turns")
	}
	if (run.pass === run.limit) {
		ctx.ui.notify(`Goal unmet at the ${run.pass}-pass limit.`, "warning")
		return null
	}
	return { ...run, ...PASS_DEFAULTS, pass: run.pass + 1 }
}

export const receive = (
	run: Run,
	text: string,
	steering: boolean,
	ctx: ExtensionContext,
): Run | null => {
	if (CANCEL.test(text)) return null
	if (steering) return run
	if (run.status === "blocked" || RESUME.test(text)) {
		return { ...run, status: "active" }
	}
	// A new message after an interruption may be a different task.
	return run.status === "active" ? pause(run, ctx) : run
}
