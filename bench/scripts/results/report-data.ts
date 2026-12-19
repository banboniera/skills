import { isRecord } from "@oh-my-pi/pi-utils/type-guards"

import { formatNumber } from "../stats.ts"

import type { Arm, Contract, JsonObject } from "../core.ts"
import type { Pair, Summary } from "../stats.ts"
import type { RunIndex } from "./run-index.ts"

// This gap also selects the separate-approval guidance in the report.
export const MISSING_GRADES = "missing or unreadable grades"

export const COUNTERS = [
	"seconds",
	"tokens",
	"cache_read",
	"cache_write",
	"tool_calls",
	"tool_errors",
	"asks",
] as const
type Counter = (typeof COUNTERS)[number]
export type Metric = "cost" | "seconds" | "tokens"
export type Resources = {
	cost: string | null
} & Record<Counter, number | null>
export type Metrics = {
	tokens?: Record<string, number | null>
	tool_calls?: Record<string, number> | null
	tool_errors?: number | null
	models?: string[]
	main_models?: string[]
	worker_models?: unknown[]
	workers?: {
		unobserved: boolean
		observed: number
		deliveries: Record<string, string>
	}
	loads?: string[]
	delivery?: { timing: string; via: string | null }
	target_touched?: boolean
}
export type Result = {
	cost?: string | null
	seconds?: number | null
	metrics?: Metrics
	checks?: JsonObject[]
	interaction?: JsonObject
} & JsonObject
export type PlannedCase = {
	kind: string
	family: string
	capability?: string
	incident?: { intervention?: string }
	expectations?: string[]
	checks?: { name: string }[]
	required_workers?: Partial<Record<Arm, number>>
} & JsonObject
type RoutingLimits = {
	max_miss_rate: number
	max_false_load_rate: number
} & JsonObject
export type Trial = {
	evidence: string
	timing?: string | null
	workers?: Record<string, string> | null
	interaction?: JsonObject
} & Resources
export type Task = Trial &
	Pair["baseline"] & {
		reason: string
		tools?: Record<string, number> | null
		answer?: string
		grades?: string
	}
export type TaskPair = {
	capability: string | null
	baseline: Task
	candidate: Task
} & Pair
export type Probe = {
	query: string
	rep: number
	expected: boolean
	loads?: string[]
	outcome: "incomplete" | "load" | "no load"
	reason: string
} & Trial
type Rate = {
	hits: number
	total: number
	rate: number | null
}
export type Route = {
	status: "ok" | "incomplete"
	probes: Probe[]
	recall: Rate
	false_loads: Rate
}
export type Routing = Partial<Record<Arm, Route>>
export type CostGroup = {
	resources: Record<Arm, Resources>
	cost_ratio: number | null
}
export type Measurements = {
	model: string
	split: string
	reps: number
	contract: Contract
	unit: RunIndex["unit"]
	installed: Record<Arm, boolean>
	selection: string
	cost: "met" | "unknown" | "exceeded"
	pairs: TaskPair[]
	interventions: Record<string, string>
	group_costs: Record<string, CostGroup>
	routing: Routing
} & Summary &
	CostGroup
type Recommendation =
	| "calibration only"
	| "diagnostic only"
	| "keep baseline"
	| "revise"
	| "adopt"
	| "provisional"
export type Decision = [
	recommendation: Recommendation,
	reason: string,
	next: string,
]
export type Report = {
	recommendation: Recommendation
	decision_reason: string
	next_action: string
} & Measurements &
	JsonObject

export const limitsFor = ({ routing }: Contract): RoutingLimits => {
	if (
		!isRecord(routing) ||
		typeof routing.max_miss_rate !== "number" ||
		typeof routing.max_false_load_rate !== "number"
	) {
		throw new TypeError("Invalid routing limits")
	}
	return {
		max_miss_rate: routing.max_miss_rate,
		max_false_load_rate: routing.max_false_load_rate,
	}
}
export const text = (value: unknown): string => {
	if (Array.isArray(value)) return value.join(",")
	if (typeof value === "string") return value
	if (
		typeof value === "number" ||
		typeof value === "boolean" ||
		value === null ||
		value === undefined
	) {
		return String(value)
	}
	return Object.prototype.toString.call(value)
}
const precision = 5
export const show = (value: unknown): string => {
	if (value === null || value === undefined) return "unknown"
	if (typeof value === "boolean") return value ? "True" : "False"
	return typeof value === "number" && !Number.isInteger(value)
		? formatNumber(value, precision)
		: text(value)
}
