// Offline provider for council-runtime.test.ts. Keep the retry loop in OMP.
import { appendFile } from "node:fs/promises"
import { join } from "node:path"
import { cwd } from "node:process"

import { createAssistantMessageEventStream } from "@oh-my-pi/pi-ai"
import { errorMessage, isRecord } from "@oh-my-pi/pi-utils/type-guards"

import type {
	AssistantMessage,
	AssistantMessageEventStream,
	Context,
	Model,
	ModelUsageHealth,
	ToolCall,
	ToolResultMessage,
} from "@oh-my-pi/pi-ai"
import type { ExtensionAPI } from "@oh-my-pi/pi-coding-agent"

const cost = { cacheRead: 0, cacheWrite: 0, input: 0, output: 0, total: 0 }
const failures: Record<string, { errorMessage: string; errorStatus?: number }> =
	{
		anthropic: {
			errorMessage:
				"Your credit balance is too low to access the Anthropic API. Please go to Plans & Billing to upgrade or purchase credits.",
			errorStatus: 400,
		},
		codex: {
			errorMessage:
				"You have hit your ChatGPT usage limit (plus plan). Try again in ~5 min.",
		},
		malformed: {
			errorMessage: "Invalid request: missing field",
			errorStatus: 400,
		},
		permission: {
			errorMessage: "HTTP 403: quota permissions denied",
			errorStatus: 403,
		},
		quota: {
			errorMessage: "HTTP 429: quota exceeded retry-after-ms=1000",
			errorStatus: 429,
		},
	}

const shouldFail = async (id: string, scenario: string): Promise<boolean> => {
	// Subagents may load separate copies of this extension. Count actual calls.
	const path = join(cwd(), "requests")
	await appendFile(path, `${id}\n`)
	if (scenario === "quota" || scenario === "codex") return id === "sol"
	if (Object.hasOwn(failures, scenario)) return id === "opus"
	if (scenario !== "concurrent" || (id !== "opus" && id !== "sol")) return false
	const text = await Bun.file(path).text()
	const requests = text.split("\n")
	return requests.indexOf(id) === requests.lastIndexOf(id)
}

type Inputs = Record<string, { path: string; pattern?: string }>
const researchInputs: Inputs = {
	astra: { path: "proc://" },
	fable: { path: "session://" },
	helium: { path: "scenario.json;history://", pattern: "members" },
	neon: { path: "agent://peers" },
	opus: { path: "scenario.json" },
	sol: { path: "history://" },
}

const storageInputs: Inputs = {
	astra: { path: "~/.omp/agent/blobs" },
	fable: { path: "~/.omp/agent/history.db" },
	neon: { path: "/home/example/.omp/profiles/work/agent/sessions" },
	opus: { path: "~/.omp/agent/sessions", pattern: "record" },
	sol: { path: "/home/example/.omp/agent/transcripts.db" },
}

// Exercise the documented skill import and real JS eval handles. Redirect
// only the model selectors, keeping the roster's effort and approval checks.
const code = `
const file = (await sh("realpath skill://council/scripts/council.ts")).trim()
const {Council, MODELS} = await import(file)
const {scenario, size, fresh} = JSON.parse(await read("scenario.json"))
const ids = new Map(Object.entries(MODELS).map(([key, model]) => [model, key.slice("council-".length)]))
const spawn = (prompt, options) => {
	const model = "scripted/" + ids.get(options.model) + ":" + options.model.split(":").at(-1)
	return agent(prompt, {...options, model})
}
const panel = new Council(spawn, wait)
const brief = {decision: "Check state", requirements: [], context: []}
const [, missing] = await panel.discover(brief, {fresh, size})
const report = {options: panel.options(), missing}
if (scenario === "verify") {
	const check = {question: "Is the worker ready?", context: [], evidence: []}
	const [findings, gaps] = await panel.verify({state: [["C1", "C2"], check]})
	report.gaps = gaps
	report.observation = panel.evidence(findings.state.evidence[0])
}
await write("result.json", JSON.stringify(report))
`

const nextTool = (
	id: string,
	scenario: string,
	result?: ToolResultMessage,
): Pick<ToolCall, "arguments" | "name"> | null => {
	if (id === "chair") {
		if (result) return null
		return {
			arguments: { code, language: "js", title: "Run panel" },
			name: "eval",
		}
	}
	if (!result && (scenario === "access" || scenario === "storage")) {
		const input = scenario === "access" ? researchInputs[id] : storageInputs[id]
		if (!input) throw new Error(`Missing ${scenario} fixture for ${id}`)
		return { arguments: input, name: input.pattern ? "grep" : "read" }
	}
	const evidence = {
		kind: "direct",
		observation: "ready",
		origin: "worker",
		source: id,
		version: "1",
	}
	const data =
		scenario === "verify" && id !== "sol" && id !== "opus"
			? { observations: [evidence], limitations: [] }
			: {
					alternatives: [],
					claims: [
						{
							claim: "Worker ready",
							evidence,
							impact: "Can start",
							scope: id,
							type: "fact",
						},
					],
					exposed: false,
					objection: "Status can change",
					recommendation: result ? JSON.stringify(result.content) : id,
					reversal: "Worker offline",
					unknowns: [],
				}
	return { arguments: { data, type: "result" }, name: "yield" }
}

const respond = async (
	stream: AssistantMessageEventStream,
	message: AssistantMessage,
	context: Context,
	scenario: string,
): Promise<void> => {
	const id = message.model
	if (id !== "chair") {
		const tools = context.tools?.map((item) => item.name)
		await appendFile(join(cwd(), "tools"), `${JSON.stringify(tools)}\n`)
		if (await shouldFail(id, scenario)) {
			const failure =
				scenario === "concurrent" ? failures.quota : failures[scenario]
			const error: AssistantMessage = {
				...message,
				...failure,
				stopReason: "error",
			}
			stream.push({ error, reason: "error", type: "error" })
			return
		}
	}
	const result = context.messages.find((item) => item.role === "toolResult")
	const tool = nextTool(id, scenario, result)
	if (tool) {
		const call: ToolCall = {
			...tool,
			id: `call-${id}-${tool.name}`,
			type: "toolCall",
		}
		message.content = [call]
		message.stopReason = "toolUse"
		stream.push({ contentIndex: 0, partial: message, type: "toolcall_start" })
		stream.push({
			contentIndex: 0,
			partial: message,
			toolCall: call,
			type: "toolcall_end",
		})
	} else {
		const text = result?.isError ? JSON.stringify(result.content) : "Finished"
		message.content = [{ text, type: "text" }]
		message.stopReason = "stop"
	}
	stream.push({ message, reason: message.stopReason, type: "done" })
}

const streamSimple = (
	model: Model,
	context: Context,
	scenario: string,
): AssistantMessageEventStream => {
	const { api, id, provider } = model
	const stream = createAssistantMessageEventStream()
	const message: AssistantMessage = {
		api,
		content: [],
		model: id,
		provider,
		role: "assistant",
		stopReason: "stop",
		timestamp: Date.now(),
		usage: { ...cost, cost, totalTokens: 0 },
	}
	stream.push({ partial: message, type: "start" })
	respond(stream, message, context, scenario).catch((error: unknown) => {
		message.stopReason = "error"
		message.errorMessage = Error.isError(error)
			? error.toString()
			: errorMessage(error)
		stream.push({ error: message, reason: "error", type: "error" })
	})
	return stream
}

export default async function scripted(omp: ExtensionAPI): Promise<void> {
	const fixture: unknown = await Bun.file(join(cwd(), "scenario.json")).json()
	if (
		!isRecord(fixture) ||
		typeof fixture.scenario !== "string" ||
		!Array.isArray(fixture.members) ||
		!fixture.members.every((id: unknown) => typeof id === "string")
	) {
		throw new TypeError("Invalid council scenario")
	}
	const { members, scenario } = fixture
	omp.on("session_start", (_event, ctx) => {
		if (ctx.agent.kind === "main" && scenario === "depleted") {
			const { health } = ctx.modelRegistry.authStorage
			health.model = async (_model, options): Promise<ModelUsageHealth> => ({
				accounts: [],
				state: options.modelId === "sol" ? "depleted" : "healthy",
			})
		}
	})
	omp.registerProvider("scripted", {
		api: "scripted-panel",
		apiKey: "unused",
		baseUrl: "http://127.0.0.1:9/v1",
		models: ["chair", ...members].map((id) => ({
			contextWindow: 128_000,
			cost,
			id,
			input: ["text"],
			maxTokens: 4000,
			name: id,
			reasoning: false,
		})),
		streamSimple: (model, context) => streamSimple(model, context, scenario),
	})
}
