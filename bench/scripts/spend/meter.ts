import { chmodSync, lstatSync, rmSync } from "node:fs"

import { isRecord } from "@oh-my-pi/pi-utils/type-guards"

import { Grant, priceOf, streamCost } from "./grant.ts"
import { Host, MODELS, STARTUP_SECONDS } from "./host.ts"
import {
	admit,
	BAD_GATEWAY,
	MAX_REQUEST_BYTES,
	NOT_FOUND,
	OK,
	rejectRequest,
	UNAUTHORIZED,
} from "./request.ts"

import type { JsonObject } from "../core.ts"
import type { Price } from "./grant.ts"
import type { HostOptions } from "./host.ts"
import type { Money } from "./money.ts"
import type { Admission } from "./request.ts"

export { Grant, priceOf, streamCost } from "./grant.ts"
const tokenBytes = 32
const socketMode = 0o600
const SERVER_ERROR = 500
const LAST_STATUS = 599
const STREAM = "/v1/pi/stream"

type Catalog = {
	models: unknown[]
} & JsonObject

const isCatalog = (value: unknown): value is Catalog =>
	isRecord(value) && Array.isArray(value.models)

const isModel = (
	value: unknown,
): value is JsonObject & { provider: string; id: string } =>
	isRecord(value) &&
	typeof value.provider === "string" &&
	typeof value.id === "string"

export class Gateway {
	public readonly socket: string
	public overrun = false
	private readonly host: Host
	private readonly catalog: Catalog
	private readonly prices = new Map<string, Price | null>()
	private readonly grants = new Map<string, Grant>()
	private readonly server: Bun.Server<undefined>

	private constructor(socket: string, host: Host, catalog: Catalog) {
		this.socket = socket
		this.host = host
		this.catalog = catalog
		for (const model of catalog.models) {
			if (isModel(model)) {
				this.prices.set(`${model.provider}/${model.id}`, priceOf(model))
			}
		}
		if (lstatSync(socket, { throwIfNoEntry: false })) {
			throw new Error(`gateway socket already exists: ${socket}`)
		}
		this.server = Bun.serve({
			unix: socket,
			development: false,
			idleTimeout: STARTUP_SECONDS,
			maxRequestBodySize: MAX_REQUEST_BYTES,
			fetch: async (req) => this.serve(req),
			error: () => rejectRequest(SERVER_ERROR, "gateway request failed"),
		})
	}

	public static async open(
		socket: string,
		log: string,
		options: HostOptions = {},
	): Promise<Gateway> {
		const host = new Host(log, options)
		let gateway: Gateway | undefined
		try {
			await host.ready()
			const reply = await host.call(MODELS)
			if (reply?.status !== OK || !isCatalog(reply.body)) {
				throw new Error(
					`omp auth-gateway did not provide a model catalog; see ${log}`,
				)
			}
			gateway = new Gateway(socket, host, reply.body)
			chmodSync(socket, socketMode)
			return gateway
		} catch (error) {
			await (gateway ?? host).close()
			throw error
		}
	}

	public async close(): Promise<void> {
		this.grants.clear()
		await Promise.all([this.server.stop(true), this.host.close()])
		rmSync(this.socket, { force: true })
	}

	public priced(model: string): boolean {
		return Boolean(this.prices.get(model))
	}

	public binding(model: string): string {
		const { bindings } = this.catalog
		const digest = isRecord(bindings) && bindings[model]
		if (typeof digest !== "string" || !digest) {
			throw new Error(`Missing gateway route for ${model}`)
		}
		return digest
	}

	public issue(cap: string, models: string[]): string {
		const token = crypto
			.getRandomValues(new Uint8Array(tokenBytes))
			.toBase64({ alphabet: "base64url", omitPadding: true })
		this.grants.set(token, new Grant(cap, models))
		return token
	}

	public exhausted(token: string): boolean {
		return this.grants.get(token)?.exhausted ?? false
	}

	public revoke(token: string): string | null {
		const grant = this.grants.get(token)
		if (!grant) throw new Error("unknown or revoked trial bearer")
		this.grants.delete(token)
		return grant.revoke()
	}

	private async serve(req: Request): Promise<Response> {
		const token = /^Bearer (?<token>[\w-]+)$/iu.exec(
			req.headers.get("authorization") ?? "",
		)?.groups?.token
		const grant = token === undefined ? undefined : this.grants.get(token)
		if (!grant) {
			return rejectRequest(UNAUTHORIZED, "unknown or revoked trial bearer")
		}
		const path = new URL(req.url).pathname
		if (req.method === "GET" && path === MODELS) {
			const models = this.catalog.models.filter(
				(model) =>
					isModel(model) && grant.models.has(`${model.provider}/${model.id}`),
			)
			return Response.json({ models })
		}
		if (req.method !== "POST" || path !== STREAM) {
			return rejectRequest(NOT_FOUND, "unsupported gateway route")
		}
		const admission = await admit(req, grant, this.prices)
		if (admission instanceof Response) return admission
		return this.forward(req, grant, admission)
	}
	private async forward(
		req: Request,
		grant: Grant,
		{ model, held, json }: Admission,
	): Promise<Response> {
		let cost: Money | null = null
		let invalid = false
		try {
			this.server.timeout(req, 0)
			const answer = await this.host.call(STREAM, json)
			if (!answer) {
				return rejectRequest(BAD_GATEWAY, "omp auth-gateway did not reply")
			}
			const { body: response, status } = answer
			if (
				typeof status !== "number" ||
				!Number.isInteger(status) ||
				status < OK ||
				status > LAST_STATUS
			) {
				return rejectRequest(BAD_GATEWAY, "invalid gateway status")
			}
			if (status === OK) {
				try {
					cost = streamCost(response, model, held)
				} catch (error) {
					if (!(error instanceof SyntaxError || error instanceof RangeError)) {
						throw error
					}
					invalid = true
					return rejectRequest(BAD_GATEWAY, "unverified gateway response")
				}
			}
			return typeof response === "string"
				? new Response(response, {
						status,
						headers: { "content-type": "text/event-stream" },
					})
				: Response.json(response, { status })
		} finally {
			grant.settle(held, cost, invalid)
			this.overrun ||= grant.overrun
		}
	}
}
