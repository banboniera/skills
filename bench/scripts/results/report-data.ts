import { formatNumber } from "../bounds.ts"

import type {
	Arm,
	Contract,
	JsonObject,
	RoutingLimits,
	Timing,
} from "../core.ts"
import type { TrialResult } from "../runner/session.ts"
import type { Pair, Summary } from "../stats.ts"
import type { SuiteCase } from "../suite/cases.ts"
import type { GradeSheet } from "./grade.ts"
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
// Saved results and grades may be missing, interrupted or incomplete.
export type Result = Partial<TrialResult>
export type Metrics = NonNullable<Result["metrics"]>
export type Grades = Partial<GradeSheet>
export type PlannedCase = Partial<SuiteCase> &
	Pick<SuiteCase, "kind" | "family">
export type Trial = {
	evidence: string
	timing?: Timing | null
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
export type Selection =
	"passed" | "blocked" | "incomplete" | "not tested" | "manual" | "removal"
export type Measurements = {
	model: string
	split: RunIndex["split"]
	reps: number
	contract: Contract
	unit: RunIndex["unit"]
	installed: Record<Arm, boolean>
	selection: Selection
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

export const costMetric = ({
	cost_metric: metric = "usd",
}: Contract): NonNullable<Contract["cost_metric"]> => metric
export const limitsFor = ({ routing }: Contract): RoutingLimits => {
	if (typeof routing !== "object") throw new TypeError("Invalid routing limits")
	return routing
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
