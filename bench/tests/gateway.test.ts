import { expect, test } from "bun:test"
import { mkdtemp, rm } from "node:fs/promises"
import { tmpdir } from "node:os"
import { join } from "node:path"
import process from "node:process"

import { isRecord } from "@oh-my-pi/pi-utils/type-guards"

import { Gateway } from "../scripts/spend/meter.ts"

import type { JsonObject } from "../scripts/core.ts"

const gateway = Bun.fileURLToPath(
	new URL("../scripts/spend/gateway.ts", import.meta.url),
)
const notFound = 404
const timeout = 20_000
const refused = [
	"primary",
	"@task",
	"trial/pri",
	"trial/*",
	"trial/unverified",
	"trial/unpriced",
]
const answer =
	'data: {"choices":[{"delta":{"content":"Local answer"},"finish_reason":"stop","index":0}],"usage":{"completion_tokens":2,"prompt_tokens":1,"total_tokens":3}}\n\ndata: [DONE]\n\n'

const request = (
	modelId: string,
): { body: JsonObject; id: string; path: string } => ({
	body: {
		context: { messages: [{ content: "Hello", role: "user", timestamp: 1 }] },
		modelId,
		options: {
			headers: { "x-trial-input": "untrusted" },
			reasoning: "medium",
		},
	},
	id: modelId,
	path: "/v1/pi/stream",
})

const localProvider = (attempts: string[]): Bun.Server<undefined> =>
	Bun.serve({
		async fetch(req) {
			if (req.method !== "POST") return new Response(null, { status: notFound })
			if (req.headers.has("x-trial-input")) {
				return new Response(null, { status: 403 })
			}
			const body: unknown = await req.json()
			if (
				body === null ||
				typeof body !== "object" ||
				!("model" in body) ||
				typeof body.model !== "string"
			) {
				return new Response(null, { status: 400 })
			}
			const { model } = body
			attempts.push(model)
			if (model === "broken") {
				return Response.json(
					{ error: { message: "rejected" } },
					{ status: 422 },
				)
			}
			const reply =
				model === "reserve" ? answer.replace(/,"usage":\{[^}]*\}/u, "") : answer
			return new Response(reply, {
				headers: { "content-type": "text/event-stream" },
			})
		},
		hostname: "127.0.0.1",
		port: 0,
	})

const configure = async (home: string, baseUrl: string): Promise<void> => {
	const provider = {
		api: "openai-completions",
		apiKey: "local-test",
		baseUrl,
		models: ["primary", "broken", "reserve", "unverified", "unpriced"].map(
			(id) => ({
				cost:
					id === "unpriced"
						? undefined
						: { cacheRead: 0, cacheWrite: 0, input: 1, output: 2 },
				id,
				maxTokens: 4096,
				name: id,
				reasoning: id === "unverified",
			}),
		),
	}
	const google = {
		...provider,
		api: "google-generative-ai",
		models: [{ ...provider.models[0], id: "long", maxTokens: 262_144 }],
	}
	await Bun.write(
		join(home, "models.yml"),
		JSON.stringify({ providers: { trial: provider, localgoogle: google } }),
	)
	await Bun.write(
		join(home, "config.yml"),
		JSON.stringify({
			retry: {
				fallbackChains: { default: ["trial/reserve"] },
				modelFallback: true,
			},
		}),
	)
}

const route = async (home: string): Promise<Map<string, JsonObject>> => {
	const requests = ["trial/primary", "trial/broken", ...refused].map((id) =>
		request(id),
	)
	const proc = Bun.spawn(
		[process.execPath, "--no-install", "--no-env-file", gateway],
		{
			cwd: home,
			env: { HOME: home, PI_CODING_AGENT_DIR: home },
			stdin: new Blob(requests.map((frame) => `${JSON.stringify(frame)}\n`)),
			stdout: "pipe",
			timeout: 15_000,
		},
	)
	const output = await proc.stdout.text()
	const lines = output.trim().split("\n")
	if (await proc.exited) throw new Error("Gateway exited abnormally")
	const replies = new Map<string, JsonObject>()
	for (const line of lines) {
		const frame: unknown = JSON.parse(line)
		if (isRecord(frame) && typeof frame.id === "string") {
			replies.set(frame.id, frame)
		}
	}
	return replies
}

test(
	"native OMP gateway serves exact IDs and never walks a fallback chain",
	async () => {
		const home = await mkdtemp(join(tmpdir(), "bench-router-"))
		const attempts: string[] = []
		const server = localProvider(attempts)
		try {
			await configure(home, server.url.href)
			const replies = await route(home)
			expect(replies.get("trial/primary")?.body).toContain("Local answer")
			expect(JSON.stringify(replies.get("trial/broken"))).toContain("rejected")
			for (const id of refused) {
				expect(replies.get(id)?.status, id).toBe(notFound)
			}
			expect(attempts.toSorted()).toStrictEqual(["broken", "primary"])
		} finally {
			await server.stop(true)
			await rm(home, { force: true, recursive: true })
		}
	},
	timeout,
)

test(
	"the Unix meter prices the native snapshot and charges only the approved local model",
	async () => {
		const home = await mkdtemp(join(tmpdir(), "bench-native-meter-"))
		const attempts: string[] = []
		const server = localProvider(attempts)
		try {
			await configure(home, server.url.href)
			const meter = await Gateway.open(
				join(home, "gateway.sock"),
				join(home, "gateway.log"),
				{
					env: { HOME: home, PI_CODING_AGENT_DIR: home },
				},
			)
			try {
				const model = "trial/primary"
				expect(meter.priced(model)).toBe(true)
				for (const id of refused) expect(meter.priced(id), id).toBe(false)
				const token = meter.issue("1", [model])
				const response = await fetch("http://localhost/v1/pi/stream", {
					unix: meter.socket,
					method: "POST",
					headers: {
						Authorization: `Bearer ${token}`,
						"x-trial-input": "untrusted",
					},
					body: JSON.stringify(request(model).body),
				})
				expect(response.status).toBe(200)
				await expect(response.text()).resolves.toContain("Local answer")
				// Preserve the decimal OMP reports for one input + two output tokens,
				// not a recomputed or rounded price.
				expect(meter.revoke(token)).toBe("0.0000049999999999999996")
				expect(attempts).toStrictEqual(["primary"])
				const long = meter.issue("1", ["localgoogle/long"])
				const catalog = await fetch("http://localhost/v1/pi/models", {
					unix: meter.socket,
					headers: { Authorization: `Bearer ${long}` },
				})
				await expect(catalog.json()).resolves.toMatchObject({
					models: [{ id: "long", maxTokens: 65_536 }],
				})
				expect(meter.revoke(long)).toBe("0")
				const unmeasured = meter.issue("1", ["trial/reserve"])
				const send = async (): Promise<Response> =>
					fetch("http://localhost/v1/pi/stream", {
						unix: meter.socket,
						method: "POST",
						headers: { Authorization: `Bearer ${unmeasured}` },
						body: JSON.stringify(request("trial/reserve").body),
					})
				const first = await send()
				await expect(first.text()).resolves.toContain("Local answer")
				await expect(send()).resolves.toHaveProperty("status", 402)
				expect(meter.revoke(unmeasured)).toBeNull()
				expect(attempts).toStrictEqual(["primary", "reserve"])
			} finally {
				await meter.close()
			}
		} finally {
			await server.stop(true)
			await rm(home, { force: true, recursive: true })
		}
	},
	timeout,
)
