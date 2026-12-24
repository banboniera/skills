import { DeadlineError, failure, stop } from "./failures.ts"
import { match, MODELS, rankSpares } from "./roster.ts"
import { FINDING, PROPOSAL, valid } from "./schema.ts"

import type { Check, Handle, Parsed, Spawn, Wait } from "./schema.ts"

type Attempt = {
	key: string
	member: string
	jobId?: string
	result: unknown
	barrierFailed?: boolean
}

type Plan = {
	spawn: Spawn
	wait: Wait
	now: () => number
	prompt: string
	fresh: boolean
	authors: Set<string>
	spares: string[]
	deadline: number
	checks?: Map<string, Check>
}

type Reply = typeof PROPOSAL | typeof FINDING

type Outcome<S extends Reply> = {
	answers: Map<string, Parsed<S>>
	missing: Map<string, string>
}

const settle = async (
	plan: Plan,
	handle: Handle,
	key: string,
	member: string,
): Promise<Attempt> => {
	const remaining = (): number => Math.max(0, plan.deadline - plan.now())
	let barrierFailed = false
	try {
		try {
			// A single batch timeout can consume uncached sibling snapshots.
			const [result] = await plan.wait([handle], {
				timeout: remaining(),
				raiseErrors: false,
			})
			return { key, member, result, jobId: handle.id, barrierFailed }
		} catch (error) {
			if (
				!Error.isError(error) ||
				error.name === "TimeoutError" ||
				error instanceof SyntaxError
			) {
				throw error
			}
			// Job failures come back in their slot, so a raised error means the bridge failed.
			barrierFailed = true
			const result = await handle.wait({ timeout: remaining() })
			return { key, member, result, jobId: handle.id, barrierFailed }
		}
	} catch (error) {
		const result =
			Error.isError(error) && error.name === "TimeoutError"
				? await stop(handle)
				: error
		return { key, member, result, jobId: handle.id, barrierFailed }
	}
}

const attempt = async (
	plan: Plan,
	key: string,
	member: string,
	backup: boolean,
): Promise<Attempt> => {
	const { deadline, spawn, prompt, fresh } = plan
	const check = plan.checks?.get(key)
	if (plan.now() >= deadline) {
		return {
			key,
			member,
			result: new DeadlineError("Deadline before dispatch"),
		}
	}
	try {
		const model = MODELS[member]
		if (model === undefined) throw new Error(`Unknown member: ${member}`)
		const handle = await spawn(check?.prompt ?? prompt, {
			agent: fresh ? "council-member-fresh" : "council-member",
			model,
			// Avoid OMP expanding verification objects into incremental yield alternatives.
			schema: check ? { anyOf: [FINDING] } : PROPOSAL,
			schemaMode: "strict",
			...(backup && { label: "CouncilReserve" }),
		})
		return await settle(plan, handle, key, member)
	} catch (error) {
		return { key, member, result: error }
	}
}

const recordFailure = (
	attempted: Attempt,
	missing: Map<string, string>,
	verification: boolean,
): boolean => {
	const { key, member, jobId, result, barrierFailed } = attempted
	const fallback = verification ? "Verifier failed" : "Research failed"
	const [reason, retry] = failure(result, jobId ? fallback : "Dispatch failed")
	const why = jobId ? `${jobId}: ${reason}` : reason
	const previous = missing.get(key)
	const prefix = previous ? `${previous}; ` : ""
	missing.set(key, verification ? `${prefix}${member}: ${why}` : why)
	return retry && !barrierFailed
}

// Replace failed slots as they settle, without restarting sibling waits.
export class Round<S extends Reply> {
	readonly #plan: Plan
	readonly #schema: S
	readonly #answers = new Map<string, Parsed<S>>()
	readonly #missing = new Map<string, string>()
	readonly #pending = new Map<string, Promise<Attempt>>()
	readonly #waiting = new Set<string>()
	#protectedKeys = new Set<string>()

	public constructor(schema: S, plan: Plan) {
		this.#schema = schema
		this.#plan = plan
	}

	public async run(initial: Map<string, string>): Promise<Outcome<S>> {
		const { checks } = this.#plan
		let barrier = "barrier"
		while (checks?.has(barrier)) barrier = `_${barrier}`
		this.#dispatch(initial)
		while (this.#pending.size > 0) {
			const finished = await Promise.race(this.#pending.values())
			const { key, result, barrierFailed } = finished
			this.#pending.delete(key)
			if (barrierFailed) {
				this.#missing.set(
					barrier,
					checks ? "Verification barrier failed" : "Discovery barrier failed",
				)
			}
			if (valid(result, this.#schema)) this.#answers.set(key, result)
			else if (recordFailure(finished, this.#missing, Boolean(checks))) {
				this.#waiting.add(key)
			}
			if (!this.#waiting.has(key)) this.#protectedKeys.delete(key)
			this.#replace()
		}
		return { answers: this.#answers, missing: this.#missing }
	}

	#dispatch(jobs: Map<string, string>): void {
		const { spares, checks } = this.#plan
		// Every interruptible job must retain a distinct eligible backup.
		const backups = match(
			[...this.#protectedKeys, ...jobs.keys()],
			spares,
			checks,
		)
		this.#protectedKeys = new Set(backups.keys())
		for (const [key, member] of jobs) {
			this.#pending.set(key, attempt(this.#plan, key, member, backups.has(key)))
		}
	}

	#replace(): void {
		const { checks, spares, now, deadline, authors } = this.#plan
		if (this.#waiting.size === 0 || spares.length === 0 || now() >= deadline) {
			return
		}
		const jobs = new Map<string, string>()
		// Use a released spare only if all promised backups remain available.
		const due = checks
			? []
			: [...this.#protectedKeys].filter((k) => this.#waiting.has(k))
		const keys = new Set([...due, ...this.#protectedKeys, ...this.#waiting])
		for (const [slot, spare] of match(
			keys,
			rankSpares(spares, authors),
			checks,
		)) {
			if (!this.#waiting.delete(slot)) continue
			this.#protectedKeys.delete(slot)
			spares.splice(spares.indexOf(spare), 1)
			jobs.set(checks ? slot : spare, spare)
		}
		if (jobs.size > 0) this.#dispatch(jobs)
	}
}
