// Load in OMP JS eval with new Council(agent, wait) and task.perCallModel: eval.

import { Ledger } from "./ledger.ts"
import { match, MEMBERS } from "./roster.ts"
import { Round } from "./round.ts"
import {
	BRIEF,
	FINDING,
	FRESH,
	message,
	PROPOSAL,
	REPORT,
	RESEARCH,
} from "./schema.ts"
import { prepareChecks, recordChecks } from "./verification.ts"

import type { Rating } from "./assessment.ts"
import type { ClaimSnapshot } from "./ledger.ts"
import type {
	Batch,
	ClaimType,
	Evidence,
	Finding,
	Parsed,
	Proposal,
	Questions,
	Spawn,
	Wait,
} from "./schema.ts"

export { MODELS } from "./roster.ts"

const MS_PER_SECOND = 1000
const DISCOVERY_SECONDS = 480
const VERIFY_SECONDS = 240
const LABEL_A = 65
const QUORUM = 2

type Submission = {
	member: string
	option: Omit<Proposal, "claims" | "exposed">
	claimIds: string[]
}

const shuffled = (answers: Map<string, Proposal>): [string, Proposal][] => {
	const order = [...answers]
	for (let i = order.length - 1; i > 0; i--) {
		const j = Math.floor(Math.random() * (i + 1))
		const a = order[i],
			b = order[j]
		if (!a || !b) throw new RangeError("Invalid member index")
		order[i] = b
		order[j] = a
	}
	return order
}

export class Council {
	readonly #spawn: Spawn
	readonly #wait: Wait
	readonly #now: () => number
	readonly #submissions = new Map<string, Submission>()
	#reserve: string[] = []
	#prompt = ""
	#fresh = false
	#seconds = DISCOVERY_SECONDS
	#expanding = false
	#closed = false
	readonly #ledger = new Ledger()

	public constructor(
		spawn: Spawn,
		wait: Wait,
		now = (): number => performance.now() / MS_PER_SECOND,
	) {
		this.#spawn = spawn
		this.#wait = wait
		this.#now = now
	}

	public async discover(
		brief: Parsed<typeof BRIEF>,
		{ fresh, size }: { fresh: boolean; size: number | "full" },
	): Promise<Batch<string[]>> {
		const count = size === "full" ? MEMBERS.length : size
		if (
			this.#prompt ||
			!Number.isInteger(count) ||
			count < QUORUM ||
			count > MEMBERS.length
		) {
			throw new RangeError(
				"Start a new Council with at least two active members or size='full'",
			)
		}
		if (typeof fresh !== "boolean") {
			throw new TypeError("Choose fresh: true or false")
		}
		this.#prompt = message(
			`${fresh ? FRESH : RESEARCH}\n${REPORT}`,
			brief,
			BRIEF,
		)
		this.#fresh = fresh
		this.#ledger.requirements = [...brief.requirements]
		this.#reserve = [...MEMBERS]
		return this.expand(count)
	}

	public async expand(count = 1): Promise<Batch<string[]>> {
		if (
			this.#closed ||
			this.#expanding ||
			this.#seconds <= 0 ||
			!Number.isInteger(count) ||
			count < 1 ||
			count > this.#reserve.length
		) {
			throw new RangeError(
				"Cannot expand: check available members, time and discovery phase",
			)
		}
		const start = this.#now()
		this.#expanding = true
		const jobs = new Map(
			this.#reserve.splice(0, count).map((member) => [member, member]),
		)
		const { answers, missing } = await new Round(PROPOSAL, {
			spawn: this.#spawn,
			wait: this.#wait,
			now: this.#now,
			prompt: this.#prompt,
			fresh: this.#fresh,
			authors: this.#authors(),
			spares: this.#reserve,
			deadline: start + this.#seconds,
		}).run(jobs)
		this.#expanding = false
		this.#seconds -= this.#now() - start
		for (const [member, { claims, exposed, ...option }] of shuffled(answers)) {
			if (this.#fresh && exposed) {
				missing.set(member, "exposed to existing solution")
				continue
			}
			const label = String.fromCodePoint(LABEL_A + this.#submissions.size)
			const claimIds = [
				...new Set(claims.map((item) => this.#ledger.assertion(label, item))),
			]
			this.#submissions.set(label, { member, option, claimIds })
		}
		const index = this.#byLabel(({ claimIds }) => [...claimIds])
		return [index, Object.fromEntries(missing)]
	}

	public unknowns(): Record<string, string[]> {
		return this.#byLabel(({ option }) => [...option.unknowns])
	}

	public options(): Record<string, Submission["option"]> {
		return this.#byLabel(({ option }) => structuredClone(option))
	}

	public async verify(questions: Questions): Promise<Batch<Finding>> {
		if (this.#submissions.size < QUORUM) {
			throw new Error("Need at least two independent answers")
		}
		if (this.#closed || this.#expanding) {
			throw new Error(
				"Only one verification batch per Council, after expansion",
			)
		}
		const checks = prepareChecks(this.#ledger, questions, this.#submissions)
		if (checks.size === 0) return [{}, {}]
		this.#closed = true
		const authors = this.#authors()
		const reviewers = [
			...this.#reserve,
			...MEMBERS.filter((member) => authors.has(member)),
		]
		const jobs = match(checks.keys(), reviewers, checks)
		const assigned = new Set(jobs.values())
		const spares = reviewers.filter((member) => !assigned.has(member))
		const results = await new Round(FINDING, {
			spawn: this.#spawn,
			wait: this.#wait,
			now: this.#now,
			prompt: this.#prompt,
			fresh: this.#fresh,
			authors,
			spares,
			checks,
			deadline: this.#now() + VERIFY_SECONDS,
		}).run(jobs)
		return recordChecks(this.#ledger, checks, jobs, results)
	}

	public addClaim(...args: Parameters<Ledger["addClaim"]>): string {
		return this.#ledger.addClaim(...args)
	}
	public claim(cid: string): ClaimSnapshot {
		return this.#ledger.claim(cid)
	}
	public observe(record: Evidence): string {
		return this.#ledger.observe(record)
	}
	public evidence(eid: string): Evidence {
		return this.#ledger.evidence(eid)
	}
	public groupOrigin(origin: string, ...eids: string[]): void {
		this.#ledger.groupOrigin(origin, ...eids)
	}
	public origins(): Record<string, string[]> {
		return this.#ledger.origins()
	}
	public invalidate(...eids: string[]): void {
		this.#ledger.invalidate(...eids)
	}
	public assess(...args: Parameters<Ledger["assess"]>): void {
		this.#ledger.assess(...args)
	}
	public unresolved(): string[] {
		return this.#ledger.unresolved()
	}
	public overview(): Record<string, [ClaimType, string, string]> {
		return this.#ledger.overview()
	}
	public eligibleFacts(): Record<string, "supported" | "contradicted"> {
		return this.#ledger.eligibleFacts()
	}
	public rate(...args: Parameters<Ledger["rate"]>): void {
		this.#ledger.rate(...args)
	}
	public scorecard(
		candidate: string,
	): Record<string, Rating["outcome"] | "unknown"> {
		return this.#ledger.scorecard(candidate)
	}
	public revise(requirements: readonly string[]): void {
		this.#ledger.revise(requirements)
		// Reassess saved evidence, never dispatch under the obsolete brief.
		this.#closed = true
	}
	#byLabel<T>(select: (submission: Submission) => T): Record<string, T> {
		return Object.fromEntries(
			Array.from(this.#submissions, ([label, submission]) => [
				label,
				select(submission),
			]),
		)
	}
	#authors(): Set<string> {
		return new Set(
			Array.from(this.#submissions.values(), (submission) => submission.member),
		)
	}
}
