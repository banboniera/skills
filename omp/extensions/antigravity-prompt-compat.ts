// Google's Antigravity backend answers some omp prompt phrases with a false 429 RESOURCE_EXHAUSTED
// (oh-my-pi #19333, #19609). Each rewrite below was bisected from the real prompt and verified.
// ACP transports skip before_provider_request, so this runs per turn: a mid-turn fallback to
// another provider keeps the (meaning-equivalent) reworded prompt.
import type { ExtensionAPI } from "@oh-my-pi/pi-coding-agent"

const REWRITES: [string, string][] = [
	[
		"You are omp's trusted coding assistant.",
		"You are omp's coding assistant.",
	],
	// The edit tool docs line "Touch displayed changed lines only; `…`, `..`, collapsed `N-M:` …" (omp 19.4.x).
	[
		"`…`, `..`, collapsed",
		"elision markers (ellipsis or two dots), collapsed",
	],
]

export default function antigravityPromptCompat(omp: ExtensionAPI) {
	omp.on("before_agent_start", (event, ctx) => {
		if (ctx.model?.provider !== "antigravity-cli") return
		const systemPrompt = event.systemPrompt.map((text) =>
			REWRITES.reduce((out, [from, to]) => out.replaceAll(from, to), text),
		)
		if (systemPrompt.every((text, i) => text === event.systemPrompt[i])) return
		return { systemPrompt }
	})
}
