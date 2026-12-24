import { readFileSync, writeFileSync } from "node:fs"

import { isRecord } from "@oh-my-pi/pi-utils/type-guards"

export type JsonObject = Record<string, unknown>
export const ARMS = ["baseline", "candidate"] as const
export type Arm = (typeof ARMS)[number]

// Trials save when the main agent received the skill; reports accept only
// measured values for an installed skill.
export const MEASURED_TIMINGS = ["timely", "late", "never", "partial"] as const
export type Timing = (typeof MEASURED_TIMINGS)[number] | "unobserved" | "n/a"
export type Via = "read" | "partial" | "invoked" | "autoload"

// Both suite inputs and saved run indexes supply path components.
export const isCaseId = (id: unknown): id is string =>
	typeof id === "string" &&
	id.trim().length > 0 &&
	id !== "." &&
	id !== ".." &&
	!/[/\\\0\r\n]/u.test(id)

export type RoutingLimits = {
	max_miss_rate: number
	max_false_load_rate: number
}

export type Contract = {
	behavior: string
	goal?: "quality" | "efficiency"
	min_effect: number
	max_cost_ratio: number
	max_quality_loss?: number
	usage_weights?: Record<string, number>
	group_cost_limits?: Record<string, number>
	calibration?: boolean
	diagnostic?: "forced" | "disabled"
	pilot?: string
	bound?: "chernoff" | "bernstein"
	cost_metric?: "tokens" | "seconds" | "usd"
	routing?: "manual" | "removal" | RoutingLimits
} & JsonObject

const parseJson = (path: string, text: string): unknown => {
	try {
		return JSON.parse(text)
	} catch (error) {
		throw new SyntaxError(`${path}: invalid JSON`, { cause: error })
	}
}

export const readJson = (path: string): JsonObject => {
	const value = parseJson(path, readFileSync(path, "utf8"))
	if (!isRecord(value)) throw new SyntaxError(`${path}: expected a JSON object`)
	return value
}

export const finite = (_key: string, value: unknown): unknown => {
	if (typeof value === "number" && !Number.isFinite(value)) {
		throw new TypeError("Non-finite number in Bench data")
	}
	return value
}

const privateFile = 0o600
export const saveJson = (path: string, data: unknown): void => {
	writeFileSync(path, `${JSON.stringify(data, finite, 2)}\n`, {
		mode: privateFile,
	})
}

// Receipt identity must not depend on insertion order (including async discovery).
export const fingerprint = (value: unknown): string => {
	const text = JSON.stringify(value, (key, item: unknown): unknown => {
		if (!isRecord(item)) return finite(key, item)
		const keys = Object.keys(item)
		keys.sort()
		return Object.fromEntries(keys.map((name) => [name, item[name]]))
	})
	return new Bun.CryptoHasher("sha256").update(text).digest("hex")
}
