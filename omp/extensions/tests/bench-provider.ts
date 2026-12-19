import { appendFileSync } from "node:fs"

import { createAssistantMessageEventStream } from "@oh-my-pi/pi-ai"

import bench from "../bench.ts"

import type { AssistantMessage, Context, Model } from "@oh-my-pi/pi-ai"
import type { ExtensionAPI } from "@oh-my-pi/pi-coding-agent"

// Loaded only inside the networkless Bench test profile.
const cost = { cacheRead: 0, cacheWrite: 0, input: 0, output: 0, total: 0 }

const streamSimple = (
	{ api, id, provider, compatConfig }: Model,
	context: Context,
): ReturnType<typeof createAssistantMessageEventStream> => {
	const messages = JSON.stringify(context.messages)
	appendFileSync(
		new URL("../../../requests", import.meta.url),
		`${JSON.stringify([id, messages, compatConfig])}\n`,
	)
	const stream = createAssistantMessageEventStream()
	const message: AssistantMessage = {
		api,
		content: [
			{
				text: messages.includes("<final_answer>red") ? "no" : "yes",
				type: "text",
			},
		],
		model: id,
		provider,
		role: "assistant",
		stopReason: "stop",
		timestamp: Date.now(),
		usage: { ...cost, cost, totalTokens: 0 },
	}
	if (id === "broken") {
		const error: AssistantMessage = {
			...message,
			stopReason: "error",
			errorMessage: "judge unavailable",
		}
		stream.push({ type: "error", reason: "error", error })
	} else {
		stream.push({ partial: message, type: "start" })
		stream.push({ message, reason: "stop", type: "done" })
	}
	return stream
}

const scripted = (pi: ExtensionAPI): void => {
	pi.registerProvider("scripted", {
		api: "scripted-bench",
		apiKey: "unused",
		baseUrl: "http://127.0.0.1:9/openrouter.ai/v1",
		models: ["operator", "reviewer", "broken"].map((id) => ({
			contextWindow: 128_000,
			cost,
			id,
			input: ["text"],
			maxTokens: 4000,
			name: id,
			reasoning: false,
		})),
		streamSimple,
	})
	// Exercise OMP's actual command handler, job manager and judge chain with a
	// test UI that can accept only this local fixture's two scripted judges.
	bench({
		sendUserMessage: async (content) => pi.sendUserMessage(content),
		registerCommand: (_name, spec) => {
			pi.registerCommand("grade-fixture", {
				handler: async (_args, ctx) =>
					spec.handler('--grade {"out":"run"}', {
						...ctx,
						mode: "tui",
						hasUI: true,
						ui: {
							...ctx.ui,
							notify: (text) => {
								ctx.ui.notify(text)
							},
							confirm: async (_title, details) =>
								/OMP judge: scripted\/(?:reviewer|broken(?:@first)?) /u.test(
									details,
								),
						},
					}),
			})
		},
	})
}

export default scripted
