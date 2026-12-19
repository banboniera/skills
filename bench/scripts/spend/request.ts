import { isRecord } from "@oh-my-pi/pi-utils/type-guards"

import { tokenLimit } from "./grant.ts"

import type { JsonObject } from "../core.ts"
import type { Grant, Price } from "./grant.ts"
import type { Money } from "./money.ts"

const asciiLimit = 127
const escapeOverhead = 5
const maxDepth = 1000
export const MAX_REQUEST_BYTES = 16_777_216
export const OK = 200
export const BAD_GATEWAY = 502
export const NOT_FOUND = 404
export const UNAUTHORIZED = 401
const INVALID = 400
const PAYMENT_REQUIRED = 402
const FORBIDDEN = 403
const TOO_LARGE = 413
const baseTiers = new Set<unknown>([undefined, null, "none", "default"])
const baseRetention = new Set<unknown>([undefined, null, "none", "short"])
export const rejectRequest = (status: number, message: string): Response =>
	Response.json({ error: message }, { status })

// Bound both the original payload and normalized JSON, including escaped
// UTF-16 code units and the space after each field/element separator.
const normalizedBytes = (json: string): number => {
	let { length } = json
	let quoted = false
	let depth = 0
	for (let i = 0; i < json.length; i++) {
		const char = json[i]
		if (char === "\\") i++
		else if (char === '"') quoted = !quoted
		else if (quoted) {
			if ((json.codePointAt(i) ?? 0) >= asciiLimit) length += escapeOverhead
		} else if (char === "," || char === ":") length++
		else if (char === "{" || char === "[") {
			if (++depth > maxDepth) throw new RangeError("request too deeply nested")
		} else if (char === "}" || char === "]") depth--
	}
	return length
}

const readBody = async (req: Request): Promise<JsonObject | null> => {
	const bytes = await req.bytes()
	if (bytes.length !== Number(req.headers.get("content-length"))) return null
	const body: unknown = JSON.parse(
		new TextDecoder("utf-8", { fatal: true }).decode(bytes),
		(_key: string, value: unknown) => {
			if (typeof value === "number" && !Number.isFinite(value)) {
				throw new SyntaxError("invalid request number")
			}
			return value
		},
	)
	if (
		!isRecord(body) ||
		"model" in body ||
		("stream" in body && body.stream !== true)
	) {
		return null
	}
	return body
}

export type Admission = { model: string; held: Money; json: string }
const parse = async (req: Request): Promise<JsonObject | null> => {
	try {
		return await readBody(req)
	} catch (error) {
		if (
			error instanceof SyntaxError ||
			error instanceof RangeError ||
			error instanceof TypeError
		) {
			return null
		}
		throw error
	}
}
const reserve = (
	grant: Grant,
	price: Price,
	body: JsonObject,
	{ size, model }: { size: number; model: string },
): Admission | Response => {
	const options = isRecord(body.options) ? body.options : {}
	// A premium tier or 1h cache write could exceed base catalog rates.
	if (
		!baseTiers.has(options.serviceTier) ||
		!baseRetention.has(options.cacheRetention)
	) {
		return rejectRequest(
			FORBIDDEN,
			"requested options bill above the catalog's base rates",
		)
	}
	const wanted = tokenLimit(options.maxTokens)
		? Math.min(options.maxTokens, price.maxTokens)
		: price.maxTokens
	options.maxTokens = wanted
	body.options = options
	let json: string
	let bytes: number
	try {
		json = JSON.stringify(body)
		bytes = Math.max(size, normalizedBytes(json))
	} catch (error) {
		if (!(error instanceof RangeError)) throw error
		return rejectRequest(INVALID, "Bad Request")
	}
	const hold = grant.reserve(price, bytes, wanted)
	if (!hold) {
		return rejectRequest(
			PAYMENT_REQUIRED,
			"trial grant is closed or has insufficient budget",
		)
	}
	if (hold.tokens !== wanted) {
		options.maxTokens = hold.tokens
		json = JSON.stringify(body)
	}
	return { held: hold.held, json, model }
}
export const admit = async (
	req: Request,
	grant: Grant,
	prices: Map<string, Price | null>,
): Promise<Admission | Response> => {
	const size = Number(req.headers.get("content-length"))
	if (size > MAX_REQUEST_BYTES) {
		return rejectRequest(TOO_LARGE, "Content Too Large")
	}
	if (!(size > 0) || req.headers.has("transfer-encoding")) {
		return rejectRequest(INVALID, "Bad Request")
	}
	const body = await parse(req)
	if (!body) return rejectRequest(INVALID, "Bad Request")
	const model = body.modelId
	if (typeof model !== "string" || !grant.models.has(model)) {
		return rejectRequest(FORBIDDEN, "model is not approved for this trial")
	}
	const price = prices.get(model)
	if (!price) {
		return rejectRequest(FORBIDDEN, "model has no trusted catalog price")
	}
	return reserve(grant, price, body, { size, model })
}
