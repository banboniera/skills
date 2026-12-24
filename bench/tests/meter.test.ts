import { expect, test } from "bun:test"
import { existsSync, statSync } from "node:fs"
import { mkdtemp, rm } from "node:fs/promises"
import { tmpdir } from "node:os"
import { join } from "node:path"

import { isRecord } from "@oh-my-pi/pi-utils/type-guards"

import { Grant, priceOf, streamCost } from "../scripts/spend/grant.ts"
import { Gateway } from "../scripts/spend/meter.ts"
import { Money } from "../scripts/spend/money.ts"
import { present } from "./fixture.ts"

const catalogModel = {
	provider: "test-provider",
	id: "test-model",
	name: "Test Model",
	maxTokens: 4096,
	cost: { input: 1, cacheWrite: 2, cacheRead: 0.25, output: 5 },
}
const otherModel = { ...catalogModel, id: "other-model", name: "Other Model" }
const unpriced = { provider: "test-provider", id: "unpriced", maxTokens: 1024 }
const model = "test-provider/test-model"
const price = present(priceOf(catalogModel))

const terminal = (fields: object = {}, kind = "done"): string => {
	const message = {
		provider: catalogModel.provider,
		model: catalogModel.id,
		usage: { cost: { total: 0.01 } },
		...fields,
	}
	return `data: ${JSON.stringify({ type: kind, [kind === "done" ? "message" : "error"]: message })}\n\n`
}

test("refuses invalid or incomplete prices, including scheduled rates", () => {
	const { cost } = catalogModel
	for (const card of [
		undefined,
		{ input: 1 },
		{ ...cost, input: -1 },
		{ ...cost, output: "NaN" },
		{ ...cost, longContext: { output: 1 } },
		{ ...cost, timeBased: { offPeakMultiplier: -1 } },
		{ ...cost, timeBased: { effectiveRates: [null] } },
	]) {
		expect(priceOf({ ...catalogModel, cost: card })).toBeNull()
	}
	for (const maxTokens of [0, -1, 1.5, true, "1000"]) {
		expect(priceOf({ ...catalogModel, maxTokens })).toBeNull()
	}
})

test("reserves for long contexts, future rates and the higher of peak and off-peak prices", () => {
	const { cost } = catalogModel
	const future = { ...cost, longContext: { ...cost, output: 20 } }
	const card = { ...cost, longContext: { ...cost, cacheRead: 9 } }
	for (const [offPeakMultiplier, write, output] of [
		[0.5, "0.000009", "0.00002"],
		[2, "0.000018", "0.00004"],
	] as const) {
		const timeBased = { effectiveRates: [future], offPeakMultiplier }
		const rates = present(
			priceOf({ ...catalogModel, cost: { ...card, timeBased } }),
		)
		expect(rates.write.toString()).toBe(write)
		expect(rates.output.toString()).toBe(output)
		expect(rates.maxTokens).toBe(4096)
	}
})

test("preflight denies even a free call and unmeasured pending work cannot settle", () => {
	const free = present(
		priceOf({
			...catalogModel,
			cost: { input: 0, cacheWrite: 0, cacheRead: 0, output: 0 },
		}),
	)
	expect(new Grant("0").reserve(free, 100, 2048)).toBeNull()
	const grant = new Grant("1")
	expect(grant.reserve(free, 100, 2048)?.tokens).toBe(2048)
	expect(grant.revoke()).toBeNull()
	expect(grant.reserve(free, 100, 2048)).toBeNull()
})

test("reduces output tokens without rounding up even a sub-cent admission boundary", () => {
	const grant = new Grant("0.0082")
	const hold = present(grant.reserve(price, 100, 4096))
	expect(hold.tokens).toBe(1600)
	expect(hold.held.toString()).toBe("0.0082")
	expect(grant.reserve(price, 100, 4096)).toBeNull()
	expect(
		new Grant("0.005319999999999999999999999999999999").reserve(
			price,
			100,
			1024,
		),
	).toBeNull()
})

test("cache reads cannot exceed the reserved input cost", () => {
	const rates = present(
		priceOf({
			...catalogModel,
			cost: { ...catalogModel.cost, cacheRead: 10, output: 0 },
		}),
	)
	const hold = present(new Grant("1").reserve(rates, 100, 1024))
	expect(hold.tokens).toBe(1024)
	expect(hold.held.toString()).toBe("0.001")
	expect(new Grant("0.0003").reserve(rates, 100, 1024)).toBeNull()
})

test("charged errors over the hold close the grant but retain measured spend", () => {
	const grant = new Grant("1")
	const { held } = present(grant.reserve(price, 100, 1024))
	grant.settle(held, streamCost(terminal({}, "error"), model, held))
	expect(grant.reserve(price, 100, 1024)).toBeNull()
	expect(grant.revoke()).toBe("0.01")
})

test("parallel reservations never exceed the cap", async () => {
	const grant = new Grant("0.01596")
	const holds = await Promise.all(
		Array.from({ length: 8 }, async () => grant.reserve(price, 100, 1024)),
	)
	expect(
		holds.flatMap((hold) =>
			hold ? [[hold.held.toString(), hold.tokens]] : [],
		),
	).toStrictEqual(Array.from({ length: 3 }, () => ["0.00532", 1024]))
})

test("missing cost stays unknown after another call settles", () => {
	const grant = new Grant("1")
	const first = present(grant.reserve(price, 100, 4096))
	const other = present(grant.reserve(price, 100, 4096))
	const cost = streamCost(
		terminal({ usage: { cost: { total: null } } }),
		model,
		first.held,
	)
	expect(cost).toBeNull()
	grant.settle(first.held, cost)
	grant.settle(other.held, Money.parse("0.01"))
	expect(grant.reserve(price, 100, 4096)).toBeNull()
	expect(grant.revoke()).toBeNull()
})

test("zero spend needs a free route or observed usage, even on an error", () => {
	const zero = { cost: { total: 0 }, input: 0, output: 0, cacheRead: 0 }
	for (const kind of ["done", "error"]) {
		const empty = terminal({ usage: zero }, kind)
		expect(streamCost(empty, model, price.write)).toBeNull()
		expect(streamCost(empty, model, Money.zero)?.toString()).toBe("0")
		const hit = terminal({ usage: { ...zero, cacheRead: 50 } }, kind)
		expect(streamCost(hit, model, price.write)?.toString()).toBe("0")
	}
})

test("a previous cache hit does not reduce future reservations", () => {
	const grant = new Grant("0.016")
	const { held } = present(grant.reserve(price, 2000, 1024))
	grant.settle(
		held,
		streamCost(terminal({ usage: { cost: { total: 0.001 } } }), model, held),
	)
	const hold = present(grant.reserve(price, 2000, 4096))
	expect(hold.tokens).toBe(2200)
	expect(hold.held.toString()).toBe("0.015")
})

test("reads only the single terminal event's exact cost", () => {
	const delta =
		'data: {"type":"text_delta","message":{"usage":{"cost":{"total":1}}}}\n\n'
	const final = terminal().replace(
		'"total":0.01',
		'"total":0.0001234567890123456789',
	)
	expect(
		streamCost(
			`${delta + final}data: [DONE]\n\n`,
			model,
			price.write,
		)?.toString(),
	).toBe("0.0001234567890123456789")
	for (const bad of [
		null,
		delta,
		final + terminal({}, "error"),
		final + delta,
		'data: {"type":"error"}\n',
		"data: null\n",
		"data: {\n",
	]) {
		expect(() => streamCost(bad, model, price.write)).toThrow(SyntaxError)
	}
})

// A real stdio child with a local catalog. No inherited profile or provider keys.
const provider = `
console.log("initializing")
console.log(JSON.stringify({ready:true}))
for await (const line of console) {
	const {id,path,body} = JSON.parse(line)
	if (path === "/v1/pi/models") {
		console.log(JSON.stringify({id, status:200, body:{models:${JSON.stringify([catalogModel, otherModel, unpriced])}}}))
		continue
	}
	if (path !== "/v1/pi/stream" || body.modelId !== "${model}") throw Error("unexpected call")
	if (body.exit) process.exit(1)
	if (body.wait) continue
	const message = {provider:"test-provider",model:"test-model",options:body.options,usage:{cost:{total:0.001}}}
	const response = body.reply ?? "data: " + JSON.stringify({type:"done",message}) + "\\n\\n"
	console.log(JSON.stringify({id,status:body.status ?? 200,body:response}))
}`

const withMeter = async (
	check: (gateway: Gateway) => Promise<void>,
	script = provider,
): Promise<void> => {
	const root = await mkdtemp(join(tmpdir(), "bench-meter-"))
	try {
		const socket = join(root, "gateway.sock")
		const entry = join(root, "provider.ts")
		await Bun.write(entry, script)
		const gateway = await Gateway.open(socket, join(root, "gateway.log"), {
			entry,
			env: { HOME: root },
		})
		try {
			expect(statSync(socket).mode & 0o777).toBe(0o600)
			await check(gateway)
		} finally {
			await gateway.close()
		}
		expect(existsSync(socket)).toBe(false)
	} finally {
		await rm(root, { force: true, recursive: true })
	}
}

const request = async (
	{ socket }: Gateway,
	token?: string,
	body?: object | string,
): Promise<Response> => {
	const path = body === undefined ? "models" : "stream"
	return fetch(`http://localhost/v1/pi/${path}`, {
		unix: socket,
		method: body === undefined ? "GET" : "POST",
		headers: token ? { Authorization: `Bearer ${token}` } : {},
		body: typeof body === "string" ? body : JSON.stringify(body),
		signal: AbortSignal.timeout(3000),
	})
}

const unexpected = async (gateway: Gateway): Promise<never> => {
	throw new Error(`unexpected listener ${gateway.socket}`)
}

test("startup and invalid catalog failures close the host", async () => {
	await expect(withMeter(unexpected, "process.exit(1)")).rejects.toThrow(
		"failed to start",
	)
	await expect(
		withMeter(
			unexpected,
			"console.log(JSON.stringify({ready:true})); for await (const line of console) console.log(JSON.stringify({id:JSON.parse(line).id,status:200,body:{}}))",
		),
	).rejects.toThrow("model catalog")
})

test("unverified streams block subsequent spend and fail the trial even for another approved model", async () =>
	withMeter(async (gateway) => {
		for (const reply of [
			terminal({ model: "other-model" }),
			terminal({ provider: "other-provider" }, "error"),
			'data: {"type":"done","message":{"usage":{"cost":{"total":0}}}}\n\n',
			`data: {"type":"start","partial":{"provider":"other","model":"test-model"}}\n\n${terminal()}`,
		]) {
			const token = gateway.issue("1", [model, "test-provider/other-model"])
			const response = await request(gateway, token, { modelId: model, reply })
			expect(response.status).toBe(502)
			await expect(response.json()).resolves.toStrictEqual({
				error: "unverified gateway response",
			})
			await expect(
				request(gateway, token, { modelId: model }),
			).resolves.toHaveProperty("status", 402)
			expect(() => gateway.revoke(token)).toThrow("reservation retained")
		}
	}))

test("no second selector or unmetered non-stream response", async () =>
	withMeter(async (gateway) => {
		const token = gateway.issue("1", [model])
		for (const extra of [
			{ model: "other/provider" },
			{ stream: false },
			{ stream: 1 },
		]) {
			await expect(
				request(gateway, token, { modelId: model, ...extra }),
			).resolves.toHaveProperty("status", 400)
		}
		expect(gateway.revoke(token)).toBe("0")
	}))

test("catalog and stream require a live bearer scoped to exact models", async () =>
	withMeter(async (gateway) => {
		const token = gateway.issue("1", [model])
		await expect(request(gateway)).resolves.toHaveProperty("status", 401)
		const listing = await request(gateway, token)
		await expect(listing.json()).resolves.toStrictEqual({
			models: [catalogModel],
		})
		for (const modelId of [
			"test-provider/unknown",
			"test-provider/other-model",
		]) {
			await expect(
				request(gateway, token, { modelId }),
			).resolves.toHaveProperty("status", 403)
		}
		expect(gateway.revoke(token)).toBe("0")
		await expect(request(gateway, token)).resolves.toHaveProperty("status", 401)
	}))

test("approval without a price cannot authorize spend", async () =>
	withMeter(async (gateway) => {
		const modelId = "test-provider/unpriced"
		const token = gateway.issue("1", [modelId])
		expect(gateway.priced(modelId)).toBe(false)
		await expect(request(gateway, token, { modelId })).resolves.toHaveProperty(
			"status",
			403,
		)
		expect(gateway.revoke(token)).toBe("0")
	}))

test("refuses premium billing options before forwarding to the host", async () =>
	withMeter(async (gateway) => {
		const token = gateway.issue("1", [model])
		for (const options of [
			{ serviceTier: "priority" },
			{ serviceTier: "flex" },
			{ serviceTier: "auto" },
			{ cacheRetention: "long" },
			{ cacheRetention: "auto" },
		]) {
			await expect(
				request(gateway, token, { modelId: model, options }),
			).resolves.toHaveProperty("status", 403)
		}
		expect(gateway.revoke(token)).toBe("0")
	}))

test("meters and clamps each stream at base rates", async () =>
	withMeter(async (gateway) => {
		const token = gateway.issue("0.008", [model])
		let previous = 4096
		for (const options of [
			{ maxTokens: 4096, serviceTier: "default", cacheRetention: "short" },
			{},
		]) {
			const response = await request(gateway, token, {
				modelId: model,
				options,
			})
			expect(response.status).toBe(200)
			expect(response.headers.get("content-type")).toBe("text/event-stream")
			const content = await response.text()
			const frame: unknown = JSON.parse(content.slice(5))
			if (
				!isRecord(frame) ||
				!isRecord(frame.message) ||
				!isRecord(frame.message.options)
			) {
				throw new Error("Invalid event")
			}
			const { maxTokens: limit } = frame.message.options
			if (typeof limit !== "number") throw new TypeError("Invalid limit")
			expect(frame.message.options).toStrictEqual({
				...options,
				maxTokens: limit,
			})
			expect(limit).toBeGreaterThanOrEqual(1024)
			expect(limit).toBeLessThan(previous)
			previous = limit
		}
		expect(gateway.revoke(token)).toBe("0.002")
	}))

test("both raw bytes and normalized Unicode escapes count against the hold", async () =>
	withMeter(async (gateway) => {
		const token = gateway.issue("0.006", [model])
		for (const body of [
			JSON.stringify({ modelId: model }) + " ".repeat(500),
			{ modelId: model, text: "é".repeat(90) },
		]) {
			await expect(request(gateway, token, body)).resolves.toHaveProperty(
				"status",
				402,
			)
		}
		expect(gateway.exhausted(token)).toBe(true)
		expect(gateway.revoke(token)).toBe("0")
	}))

test("parallel requests share one cap and in-flight work keeps the reservation open", async () =>
	withMeter(async (gateway) => {
		const token = gateway.issue("0.006", [model])
		const first = request(gateway, token, { modelId: model, wait: true })
		const second = request(gateway, token, { modelId: model, wait: true })
		const response = await Promise.race([first, second])
		expect(response.status).toBe(402)
		expect(gateway.revoke(token)).toBeNull()
		await expect(
			request(gateway, token, { modelId: model }),
		).resolves.toHaveProperty("status", 401)
	}))

test("non-200 and dropped host replies retain reservations", async () =>
	withMeter(async (gateway) => {
		for (const [options, status] of [
			[{ status: 422, reply: { error: "rejected" } }, 422],
			[{ exit: true }, 502],
		] as const) {
			const token = gateway.issue("1", [model])
			await expect(
				request(gateway, token, { modelId: model, ...options }),
			).resolves.toHaveProperty("status", status)
			await expect(
				request(gateway, token, { modelId: model }),
			).resolves.toHaveProperty("status", 402)
			expect(gateway.exhausted(token)).toBe(false)
			expect(gateway.revoke(token)).toBeNull()
		}
	}))

test("rejects malformed, excessively deep and non-finite requests without charging", async () =>
	withMeter(async (gateway) => {
		const token = gateway.issue("1", [model])
		const nested = "[".repeat(1001) + "]".repeat(1001)
		for (const body of [
			"{",
			nested,
			`{"modelId":"${model}","value":${nested}}`,
			`{"modelId":"${model}","value":${"9".repeat(4301)}}`,
		]) {
			await expect(request(gateway, token, body)).resolves.toHaveProperty(
				"status",
				400,
			)
		}
		expect(gateway.revoke(token)).toBe("0")
	}))

test("rejects excessive and ambiguous body framing before reading or charging", async () =>
	withMeter(async (gateway) => {
		const token = gateway.issue("1", [model])
		// Bun's HTTP parser rejects integer overflow before invoking the handler.
		for (const [headers, status] of [
			["Content-Length: 16777217", 413],
			[`Content-Length: ${2n ** 66n}`, 400],
			["Content-Length: 0", 400],
			["Transfer-Encoding: chunked", 400],
			["Transfer-Encoding: chunked\r\nContent-Length: 8", 400],
		] as const) {
			const { promise, resolve, reject } = Promise.withResolvers<string>()
			let pending = `POST /v1/pi/stream HTTP/1.1\r\nHost: localhost\r\nAuthorization: Bearer ${token}\r\n${headers}\r\n\r\n`
			const send = (peer: Bun.Socket): void => {
				if (!pending) return
				const written = peer.write(pending)
				if (written < 0) reject(new Error("socket closed during request"))
				else pending = pending.slice(written)
			}
			const socket = await Bun.connect({
				unix: gateway.socket,
				socket: {
					open: send,
					drain: send,
					data(_socket, data) {
						resolve(data.toString())
					},
					error(_socket, error) {
						reject(error)
					},
					close(_socket, error) {
						if (error) reject(error)
					},
				},
			})
			try {
				const reply = await promise
				expect(reply.split(" ")[1], headers).toBe(String(status))
			} finally {
				socket.terminate()
			}
		}
		expect(gateway.revoke(token)).toBe("0")
	}))
