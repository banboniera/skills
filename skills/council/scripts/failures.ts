import type { Handle } from "./schema.ts"

// Only classify host errors, never member text, limitations or malformed replies.
const HTTP_STATUS = /(?:^|\bHTTP(?:\/\d(?:\.\d)?)?\s+)(?<code>[45]\d{2})\b/iu
const LIMIT =
	/\b(?:quota[ _](?:exceeded|exhausted|reached|insufficient)|quota has been exhausted|exceeded your (?:current )?quota|hit your (?:ChatGPT )?usage limit|insufficient[ _]quota|insufficient_balance|resource[ _]exhausted|too many requests|usage_not_included|(?:rate|usage)[ _-]?limit(?:ed|[ _](?:exceeded|reached)|_error)|credits_required)\b|^(?:rate|usage|rate or usage)[ _-]?limit(?:$|:)/iu
// OMP can flatten a spent balance into an HTTP 400 error. Require an explicit billing failure.
const BALANCE =
	/^(?:your )?(?:credit balance (?:is )?too low|insufficient[ _](?:balance|credits|account funds)|balance exhausted|(?:you(?:'ve| have) run )?out of credits|usage credits are required for this model)\b/iu
const BILLING_CODES = new Set([
	"400",
	"402",
	"invalid_request_error",
	"billing_error",
])

const parsePayload = (text: string): unknown => {
	try {
		return JSON.parse(text)
	} catch {
		return undefined
	}
}

const providerPayload = (text: string): string[] => {
	const payload = parsePayload(text)
	if (typeof payload !== "object" || payload === null) return []
	const error = "error" in payload ? payload.error : payload
	if (typeof error !== "object" || error === null || Array.isArray(error)) {
		return []
	}
	const codes: string[] = []
	for (const field of ["code", "status", "type"]) {
		if (!Object.hasOwn(error, field)) continue
		const code: unknown = Reflect.get(error, field)
		if (typeof code !== "string" && typeof code !== "number") return []
		codes.push(String(code).toLowerCase())
	}
	if (
		codes.every((code) => BILLING_CODES.has(code)) &&
		"message" in error &&
		typeof error.message === "string" &&
		BALANCE.test(error.message)
	) {
		codes.push("insufficient_quota")
	}
	return codes
}

const providerCodes = (input: string): string[] | undefined => {
	const status = input.startsWith("{") ? null : HTTP_STATUS.exec(input)
	const code = status?.groups?.code
	if (code !== undefined && code !== "400" && code !== "402") return [code]
	const text = status
		? input.slice(status.index + status[0].length).replace(/^[ :-]+/u, "")
		: input
	if (text.startsWith("{")) return providerPayload(text)
	if (BALANCE.test(text)) return ["insufficient_quota"]
	return code === undefined ? undefined : [code]
}

export class DeadlineError extends Error {
	public constructor(message: string) {
		super(message)
		this.name = "DeadlineError"
	}
}

export const failure = (
	result: unknown,
	fallback: string,
): [reason: string, retry: boolean] => {
	if (!Error.isError(result)) return ["invalid reply", false]
	if (result instanceof SyntaxError) return ["Malformed JSON", false]
	if (result instanceof DeadlineError) return [result.message, false]
	if (result.name === "TimeoutError") return ["deadline", false]
	// Prefer codes to diagnostics: a permission error may also mention quota.
	const text = result.message.trim().replace(/^\[[^\]\n]+\/\S+\]\s*/u, "")
	const codes = providerCodes(text)
	if (codes) {
		if (
			codes.some((code) =>
				["503", "unavailable", "overloaded_error"].includes(code),
			)
		) {
			return ["Provider unavailable", true]
		}
		if (
			!codes.some((code) => code === "429" || LIMIT.exec(code)?.[0] === code)
		) {
			return [fallback, false]
		}
	} else if (
		/^unavailable$|\b(?:provider|model|service) (?:is )?(?:unavailable|overloaded|failed)\b/iu.test(
			text,
		)
	) {
		return ["Provider unavailable", true]
	} else if (!LIMIT.test(text)) return [fallback, false]
	return ["Rate or usage limit", true]
}

export const stop = async (handle: Handle): Promise<unknown> => {
	let detail = "Error"
	try {
		await handle.cancel()
		// May have finished just before cancellation.
		return await handle.wait({ timeout: 1 })
	} catch (error) {
		if (error instanceof SyntaxError) detail = "SyntaxError"
		else if (Error.isError(error) && error.name === "TimeoutError") {
			detail = "TimeoutError"
		}
	}
	// A failed wait alone cannot confirm cancellation.
	try {
		const status = await handle.status()
		if (status === "cancelled" || status === "failed") {
			return new DeadlineError(`deadline (${detail})`)
		}
	} catch {
		return new DeadlineError(`stop unconfirmed (${detail}, status unavailable)`)
	}
	return new DeadlineError(`stop unconfirmed (${detail})`)
}
