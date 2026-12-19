// These prompt phrases trigger false 429 RESOURCE_EXHAUSTED responses from
// Antigravity (oh-my-pi #19333, #19609). ACP skips before_provider_request,
// so per-turn rewrites persist across mid-turn provider fallbacks.
import type { ExtensionAPI } from "@oh-my-pi/pi-coding-agent"

const REWRITES: [string, string][] = [
	[
		"You are omp's trusted coding assistant.",
		"You are omp's coding assistant.",
	],
	// The edit tool docs line "Touch displayed changed lines only; `…`, `..`, collapsed `N-M:` …" (omp 19.4.x).
	["`…`, `..`, collapsed", "elision markers (ellipsis or two dots), collapsed"],
]

export default function antigravityPromptCompat(omp: ExtensionAPI): void {
	omp.on(
		"before_agent_start",
		(event, ctx): { systemPrompt: string[] } | undefined => {
			if (ctx.model?.provider !== "antigravity-cli") return undefined
			const systemPrompt = event.systemPrompt.map((text) => {
				let rewritten = text
				for (const [from, to] of REWRITES) {
					rewritten = rewritten.replaceAll(from, to)
				}
				return rewritten
			})
			return systemPrompt.some((text, i) => text !== event.systemPrompt[i])
				? { systemPrompt }
				: undefined
		},
	)
}
