import { Flag, is } from "@oh-my-pi/pi-ai/error"

import type { ExtensionAPI } from "@oh-my-pi/pi-coding-agent"

const HEALTH_TIMEOUT_MS = 1000
const MEMBER = /^council-member(?:-fresh)?$/u
const SESSION_URL = /\b(?:agent|history|proc|session):\/\//iu
const SESSION_STORE =
	/\.omp\/(?:profiles\/[^/]+\/)?agent\/(?:sessions|blobs|(?:history|transcripts)\.db)\b/iu
// Council marks slots with an eligible substitute. OMP suffixes duplicate IDs.
const REPLACEABLE = /^CouncilReserve(?:-\d+)?$/u

const guardSessionRecords = (omp: ExtensionAPI): void => {
	omp.on("tool_call", (event, ctx) => {
		// Search tools also accept lists of paths. Match targets, not search terms.
		const path = "path" in event.input && event.input.path
		return ctx.agent.kind === "sub" &&
			MEMBER.test(ctx.agent.name) &&
			typeof path === "string" &&
			(SESSION_URL.test(path) || SESSION_STORE.test(path))
			? { block: true, reason: "Council: session records are off limits" }
			: undefined
	})
}

const checkQuota = (omp: ExtensionAPI): void => {
	omp.on(
		"before_subagent_spawn",
		async (
			event,
			ctx,
		): Promise<{ block: true; reason: string } | undefined> => {
			// Don't infer exhaustion for a list of routes from its first model.
			const [pattern] = event.patterns
			if (
				event.invocationKind !== "eval" ||
				!MEMBER.test(event.agent) ||
				!REPLACEABLE.test(event.spawnKey ?? "") ||
				event.patterns.length !== 1 ||
				pattern === undefined
			) {
				return undefined
			}
			const model = ctx.models.resolve(pattern)
			if (!model) return undefined
			try {
				const health = await ctx.modelRegistry.authStorage.health.model(
					model.provider,
					{
						baseUrl: model.baseUrl,
						modelId: model.id,
						reserveFraction: 0,
						signal: AbortSignal.timeout(HEALTH_TIMEOUT_MS),
					},
				)
				return health.state === "depleted"
					? { block: true, reason: "Council: model quota exhausted" }
					: undefined
			} catch {
				// A failed probe isn't proof of depletion. Leave routing to OMP.
				omp.logger.warn(
					"Council: quota check unavailable; using normal dispatch",
				)
				return undefined
			}
		},
	)
}

export default function council(omp: ExtensionAPI): void {
	guardSessionRecords(omp)
	checkQuota(omp)
	omp.on("auto_retry_start", (event, ctx) => {
		if (
			ctx.agent.kind !== "sub" ||
			!MEMBER.test(ctx.agent.name) ||
			!REPLACEABLE.test(ctx.agent.id)
		) {
			return
		}
		// Keep immediate credential rotation and non-quota recovery intact.
		if (event.delayMs > 0 && is(event.errorId, Flag.UsageLimit)) ctx.abort()
	})
}
