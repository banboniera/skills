import type { JsonObject } from "../../../bench/scripts/core.ts"
import type { Batch } from "../../../bench/scripts/results/grade.ts"
import type {
	Judge,
	JudgeOptions,
	JudgmentRequest,
	JudgmentResult,
	JudgmentState,
	Model,
	Questions,
} from "@oh-my-pi/pi-ai"
import type { ExtensionCommandContext } from "@oh-my-pi/pi-coding-agent"
import type { findScopedSettings as findSettings } from "@oh-my-pi/pi-coding-agent/config/settings"
import type { ChainJudge, JudgeKind } from "@oh-my-pi/pi-coding-agent/judgment"

export type Panel = {
	label: string
	second: string | undefined
	answer: (
		batch: Batch,
		state: JudgmentState,
		signal: AbortSignal,
	) => Promise<JsonObject | null>
}

// OMP supplies these host modules in its compiled binary, not standalone Bun.

const opinion = async (
	{ ctx, model }: { ctx: ExtensionCommandContext; model: Model },
	batch: Extract<Batch, { intent: "Checking uncertain answers" }>,
	state: JudgmentState,
	signal: AbortSignal,
): Promise<JsonObject | null> => {
	const { completeSimple } = await import("@oh-my-pi/pi-ai")
	const name = "submit_verdict"
	const result = await completeSimple(
		model,
		{
			messages: [
				{ content: JSON.stringify(state), role: "user", timestamp: Date.now() },
			],
			systemPrompt: [batch.system],
			tools: [
				{
					description: "Return the verdict and supporting evidence.",
					name,
					parameters: batch.schema,
				},
			],
		},
		{
			apiKey: ctx.modelRegistry.resolver(
				model,
				ctx.sessionManager.getSessionId(),
			),
			signal,
			toolChoice: { name, type: "tool" },
		},
	)
	const call = result.content.find(
		(block) => block.type === "toolCall" && block.name === name,
	)
	if (
		result.stopReason !== "toolUse" ||
		call?.type !== "toolCall" ||
		!result.provider ||
		!result.model
	) {
		return null
	}
	return { ...call.arguments, model: `${result.provider}/${result.model}` }
}

type Active = {
	open: (signal: AbortSignal) => Promise<Judge>
	primary: string
	reviewer: Model | undefined
	secondary: string | undefined
}
type Primary = {
	primary: Model
	chain: ChainJudge
	kind: JudgeKind
	registry: ExtensionCommandContext["modelRegistry"]
	sessionId: string
}
const openJudge = async (
	{ primary, chain, kind, registry, sessionId }: Primary,
	signal: AbortSignal,
): Promise<Judge> => {
	if (kind === "local") {
		const label = `local/${primary.id}`
		return {
			label,
			async judge<Q extends Questions>(
				request: JudgmentRequest<Q>,
				options?: JudgeOptions,
			): Promise<JudgmentResult<Q>> {
				return chain.withCandidate(async (candidate, backend) => {
					if (backend !== "local" || candidate.label !== label) {
						throw new Error("Approved local judge unavailable.")
					}
					return candidate.judge(request, options)
				}, options)
			},
		}
	}
	const { chatTextBackend, createNativeJudge, TextJudge } =
		await import("@oh-my-pi/pi-ai")
	if (!(await registry.getApiKey(primary, sessionId, { signal }))) {
		throw new Error("Approved judge unavailable.")
	}
	const apiKey = registry.resolver(primary, sessionId)
	if (kind === "native") {
		const headers = await registry.resolveModelHeaders(primary, signal)
		return createNativeJudge(primary, { apiKey, ...(headers && { headers }) })
	}
	return new TextJudge(chatTextBackend(primary, { apiKey, sessionId }))
}
const sessionSettings = async (
	ctx: ExtensionCommandContext,
): Promise<NonNullable<ReturnType<typeof findSettings>>> => {
	const [{ findScopedSettings }, { cfgSessionMaxCost }] = await Promise.all([
		import("@oh-my-pi/pi-coding-agent/config/settings"),
		import("@oh-my-pi/pi-coding-agent/session/settings"),
	])
	const settings = findScopedSettings(ctx.cwd)
	if (!settings) throw new Error("Missing OMP session settings.")
	// Extension contexts cannot debit the session's cost gate.
	if (cfgSessionMaxCost.get(settings) !== undefined) {
		throw new Error(
			"Cannot charge native Bench judgments to an OMP session cost cap.",
		)
	}
	return settings
}
const sessionJudges = async (
	ctx: ExtensionCommandContext,
	second?: string,
): Promise<Active> => {
	// Resolve against the active host session only; no independent provider setup.
	const [
		settings,
		{ cfgOffline, cfgNoJudge },
		{ resolveJudge, kindOf },
		{ formatModelStringWithRouting },
	] = await Promise.all([
		sessionSettings(ctx),
		import("@oh-my-pi/pi-coding-agent/config/auxiliary-model-policy"),
		import("@oh-my-pi/pi-coding-agent/judgment"),
		import("@oh-my-pi/pi-coding-agent/config/model-resolver"),
	])
	const registry = ctx.modelRegistry
	const sessionId = ctx.sessionManager.getSessionId()
	const chain = resolveJudge({
		purpose: "bench",
		registry,
		sessionId,
		...(ctx.model && { sessionModel: ctx.model }),
		settings,
	})
	const primary = chain.primaryModel()
	if (!primary) throw new Error("OMP has no available judge.")
	const reviewer = second ? ctx.models.resolve(second) : undefined
	if (
		second &&
		(!reviewer ||
			((cfgOffline.get(settings) || cfgNoJudge.get(settings)) &&
				reviewer.provider !== ctx.model?.provider))
	) {
		throw new Error(`Unavailable second judge: ${second}`)
	}
	// A chain can retry the same label on a different upstream.
	// Only on-device inference needs the host chain.
	const kind = kindOf(primary)
	return {
		open: async (signal) =>
			openJudge({ primary, chain, kind, registry, sessionId }, signal),
		primary: formatModelStringWithRouting(primary),
		reviewer,
		secondary: reviewer && formatModelStringWithRouting(reviewer),
	}
}

export const judges = async (
	ctx: ExtensionCommandContext,
	second?: string,
): Promise<Panel> => {
	const { open, primary, reviewer, secondary } = await sessionJudges(
		ctx,
		second,
	)
	let pending: Promise<Judge> | undefined
	const label = `OMP judge: ${primary} (no model fallback)${
		secondary && second
			? `; uncertain scores: ${second} (${secondary})`
			: "; no second judge"
	}`
	return {
		async answer(batch, state, signal): Promise<JsonObject | null> {
			if (!batch.questions) {
				if (!reviewer) throw new Error("No second judge approved.")
				return opinion({ ctx, model: reviewer }, batch, state, signal)
			}
			pending ??= open(signal)
			const judge = await pending
			const result = await judge.judge(
				{ questions: batch.questions, state },
				{ signal },
			)
			const served = result.gatewayRoute ?? result
			if (`${served.provider}/${served.model}` !== judge.label) return null
			return {
				answers: Object.fromEntries(
					Object.entries(result.answers).map(([id, answer]) => [
						id,
						answer.noul,
					]),
				),
				model: judge.label,
			}
		},
		label,
		second: secondary,
	}
}
