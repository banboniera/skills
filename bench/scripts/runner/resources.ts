import { Money } from "../spend/money.ts"
import { amounts, optionalRecord } from "./observe.ts"

const tokens = ["input", "output", "cacheRead", "cacheWrite"] as const

type WorkerModel = {
	role: string
	models: string[]
}

type Counts = Record<(typeof tokens)[number], number | null>
export type Usage = {
	cost: string | null
	tokens: Counts
	models: string[]
	main_models: string[]
	worker_models: WorkerModel[]
	tool_calls: Record<string, number> | null
	tool_errors: number | null
}

const add = (
	total: number | null,
	count: number | null | undefined,
): number | null =>
	total === null || count === null || count === undefined ? null : total + count

export class Resources {
	public readonly models = new Set<string>()
	public readonly toolCalls = new Map<string, number>()
	public toolErrors: number | null = 0
	private cost: Money | null = Money.zero
	private readonly counts: Counts = {
		input: 0,
		output: 0,
		cacheRead: 0,
		cacheWrite: 0,
	}
	private readonly workerModels: WorkerModel[] = []
	public toolResult(isError: unknown): void {
		const failed = Boolean(isError)
		this.toolErrors = add(this.toolErrors, failed ? 1 : 0)
	}
	public bill(value: unknown): void {
		const usage = optionalRecord(value)
		const cost = optionalRecord(usage?.cost)
		if (cost?.total === null || cost?.total === undefined) this.cost = null
		else {
			const amount = Money.parse(amounts.get(cost) ?? cost.total)
			this.cost = this.cost?.add(amount) ?? null
		}
		for (const key of tokens) {
			const count = usage?.[key]
			if (
				count !== null &&
				count !== undefined &&
				(typeof count !== "number" || !Number.isSafeInteger(count) || count < 0)
			) {
				throw new Error(`invalid ${key} token count`)
			}
			this.counts[key] = add(this.counts[key], count)
		}
	}

	public absorb(child: Resources, role: string): void {
		this.workerModels.push({
			role,
			models: [...child.models].sort(),
		})
		this.cost = this.cost && child.cost ? this.cost.add(child.cost) : null
		this.toolErrors = add(this.toolErrors, child.toolErrors)
		for (const key of tokens) {
			this.counts[key] = add(this.counts[key], child.counts[key])
		}
		for (const [name, calls] of child.toolCalls) {
			this.toolCalls.set(name, (this.toolCalls.get(name) ?? 0) + calls)
		}
	}
	public result(known: boolean): Usage {
		if (!known) for (const key of tokens) this.counts[key] = null
		const models = new Set(this.models)
		for (const worker of this.workerModels) {
			for (const model of worker.models) models.add(model)
		}
		return {
			cost: known ? (this.cost?.toString() ?? null) : null,
			tokens: this.counts,
			models: [...models].sort(),
			main_models: [...this.models].sort(),
			worker_models: this.workerModels,
			tool_calls: known ? Object.fromEntries(this.toolCalls) : null,
			tool_errors: known ? this.toolErrors : null,
		}
	}
}
