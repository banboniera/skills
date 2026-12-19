import { isRecord } from "@oh-my-pi/pi-utils/type-guards"

import { Money } from "./money.ts"

import type { JsonObject } from "../core.ts"

const perMillion = -6
const prefix = "data:"
const MIN_OUTPUT_TOKENS = 1024
const one = Money.parse(1)

export const tokenLimit = (value: unknown): value is number =>
	typeof value === "number" && Number.isSafeInteger(value) && value > 0

const amount = (value: unknown): Money | null => {
	try {
		return Money.parse(value)
	} catch (error) {
		if (!Error.isError(error)) throw error
		// Missing or malformed prices and totals cannot authorize spend.
		return null
	}
}

export type Price = {
	write: Money
	output: Money
	maxTokens: number
}

const priceFactor = (multiplier: Money): Money =>
	(multiplier.compare(one) > 0 ? multiplier : one).shift(perMillion)
// A plan may cross a tariff change or long-context threshold. Use the
// highest published rate for every input byte, regardless of earlier hits.
export const priceOf = ({ cost, maxTokens }: JsonObject): Price | null => {
	if (!isRecord(cost) || !tokenLimit(maxTokens)) return null
	const { timeBased = {} } = cost
	if (!isRecord(timeBased)) return null
	const { effectiveRates = [], offPeakMultiplier = 1 } = timeBased
	const multiplier = amount(offPeakMultiplier)
	if (!multiplier || !Array.isArray(effectiveRates)) return null
	let write = Money.zero
	let output = Money.zero
	const cards: unknown[] = effectiveRates
	for (const card of [cost, ...cards]) {
		if (!isRecord(card)) return null
		for (const tier of [card, card.longContext]) {
			if (tier === null || tier === undefined) continue
			if (!isRecord(tier)) return null
			for (const key of ["input", "cacheWrite", "cacheRead"]) {
				const rate = amount(tier[key])
				if (!rate) return null
				if (rate.compare(write) > 0) write = rate
			}
			const completion = amount(tier.output)
			if (!completion) return null
			if (completion.compare(output) > 0) output = completion
		}
	}
	const factor = priceFactor(multiplier)
	return { write: write.mul(factor), output: output.mul(factor), maxTokens }
}

export class Grant {
	public readonly models: ReadonlySet<string>
	public exhausted = false
	public overrun = false
	private readonly cap: Money
	private spent: Money | null = Money.zero
	private reserved = Money.zero
	private pending = 0
	private closed: boolean
	private invalid = false

	public constructor(cap: string, models: string[] = []) {
		this.cap = Money.parse(cap)
		// Preflight admits no inference, even for models listed as free.
		this.closed = this.cap.compare(Money.zero) === 0
		this.models = new Set(models)
	}

	// No awaits between checking and holding funds, even for parallel callers.
	public reserve(
		price: Price,
		requestBytes: number,
		wanted: number,
	): { held: Money; tokens: number } | null {
		if (this.closed || this.overrun || !this.spent || wanted <= 0) return null
		const input = price.write.mul(Money.parse(requestBytes))
		const room = this.cap.sub(this.spent).sub(this.reserved).sub(input)
		if (room.compare(Money.zero) < 0) return this.refuse()
		let tokens = Math.min(wanted, price.maxTokens)
		let output = price.output.mul(Money.parse(tokens))
		if (output.compare(room) > 0) {
			const limit = Number(room.floorDiv(price.output))
			if (limit < Math.min(tokens, MIN_OUTPUT_TOKENS)) return this.refuse()
			tokens = limit
			output = price.output.mul(Money.parse(tokens))
		}
		const held = input.add(output)
		this.exhausted = false
		this.reserved = this.reserved.add(held)
		this.pending++
		return { held, tokens }
	}

	public settle(held: Money, cost: Money | null, invalid = false): void {
		this.invalid ||= invalid
		this.reserved = this.reserved.sub(held)
		this.pending--
		if (cost && cost.compare(held) > 0) this.overrun = true
		this.spent = cost && this.spent ? this.spent.add(cost) : null
		if (!this.spent || this.overrun) this.exhausted = false
	}

	public revoke(): string | null {
		this.closed = true
		if (this.invalid) {
			throw new Error(
				"gateway could not verify the responding model; reservation retained",
			)
		}
		// Never report a hold as measured spend, including a zero-dollar hold.
		return this.pending ? null : (this.spent?.toString() ?? null)
	}

	private refuse(): null {
		this.exhausted = true
		return null
	}
}

// Recover the actual decimal in the event rather than rounding it to a double.
const terminalMessage = (body: unknown, expected: string): JsonObject => {
	if (typeof body !== "string") {
		throw new SyntaxError("missing pi-native stream")
	}
	const slash = expected.indexOf("/")
	const provider = expected.slice(0, slash)
	const model = expected.slice(slash + 1)
	let message: JsonObject | undefined
	for (const line of body.split(/\r\n|[\r\n]/u)) {
		if (!line.startsWith(prefix) || line === "data: [DONE]") continue
		const event: unknown = JSON.parse(
			line.slice(prefix.length),
			(key: string, value: unknown, context?: { source?: string }) =>
				key === "total" && typeof value === "number" ? context?.source : value,
		)
		if (!isRecord(event) || message) {
			throw new SyntaxError("invalid event or data after the terminal event")
		}
		const terminal = event.type === "done" || event.type === "error"
		if (!terminal && !("partial" in event)) continue
		let source = event.partial
		if (terminal) source = event.type === "done" ? event.message : event.error
		if (
			!isRecord(source) ||
			source.provider !== provider ||
			source.model !== model
		) {
			throw new SyntaxError("unverified gateway model")
		}
		if (terminal) message = source
	}
	if (!message) throw new SyntaxError("missing terminal event")
	return message
}

export const streamCost = (
	body: unknown,
	expected: string,
	held: Money,
): Money | null => {
	const { usage } = terminalMessage(body, expected)
	if (!isRecord(usage) || !isRecord(usage.cost)) return null
	const cost = amount(usage.cost.total)
	// OMP initializes usage to all zeroes even when no usage frame arrives.
	if (
		cost?.compare(Money.zero) === 0 &&
		held.compare(Money.zero) > 0 &&
		!tokenLimit(usage.input) &&
		!tokenLimit(usage.output) &&
		!tokenLimit(usage.cacheRead) &&
		!tokenLimit(usage.cacheWrite)
	) {
		return null
	}
	return cost
}
