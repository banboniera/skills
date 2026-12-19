import { evidenceIds, validateEvidence, validOutcome } from "./assessment.ts"
import { TYPES } from "./schema.ts"

import type {
	Assessment,
	AssessmentOptions,
	Rating,
	Verdict,
} from "./assessment.ts"
import type {
	Assertion,
	CheckResult,
	Claim,
	ClaimType,
	Evidence,
} from "./schema.ts"

export type ClaimSnapshot = Omit<Claim, "checks"> & {
	checks: Record<string, CheckResult>
	assessment: Assessment | null
}

const known = (value: string): boolean =>
	value.trim().toLowerCase() !== "unknown"

export class Ledger {
	public requirements: string[] = []
	readonly #claims = new Map<string, Claim>()
	readonly #ids = new Map<string, string>()
	readonly #records = new Map<string, Evidence>()
	readonly #origins = new Map<string | Evidence, string>()
	readonly #assessments = new Map<string, Assessment>()
	readonly #ratings = new Map<string, Map<string, Rating>>()
	readonly #stale = new Set<string>()

	public requireClaim(cid: string, check?: string): Claim {
		const claim = this.#claims.get(cid)
		if (claim) return claim
		if (check === undefined) throw new Error(`Unknown claim: ${cid}`)
		throw new TypeError(`Expected known claim IDs for ${check}`)
	}

	public addClaim(
		claim: string,
		impact: string,
		{
			kind = "fact",
			scope = "chair",
		}: { kind?: ClaimType; scope?: string } = {},
	): string {
		if (!TYPES.includes(kind)) throw new TypeError("Unknown claim type")
		const cid = this.#newClaim(claim, kind, scope)
		this.requireClaim(cid).assertions.push({
			author: null,
			impact,
			evidence: null,
		})
		return cid
	}

	public assertion(author: string, item: Assertion): string {
		const { claim, type, scope, impact, evidence } = item
		const key = JSON.stringify([claim, type, scope, evidence.version])
		let cid = this.#ids.get(key)
		if (cid) this.reopen(new Set([cid]))
		else {
			cid = this.#newClaim(claim, type, scope)
			if (known(evidence.version) && known(scope)) this.#ids.set(key, cid)
		}
		this.requireClaim(cid).assertions.push({
			author,
			impact,
			evidence: this.store(evidence),
		})
		return cid
	}

	public claim(cid: string): ClaimSnapshot {
		const { checks, ...claim } = this.requireClaim(cid)
		return structuredClone({
			...claim,
			checks: Object.fromEntries(checks),
			assessment: this.#assessments.get(cid) ?? null,
		})
	}

	public observe(item: Evidence): string {
		return this.store(validateEvidence(item))
	}

	public store(record: Evidence): string {
		const eid = `E${this.#records.size + 1}`
		this.#records.set(eid, { ...record })
		return eid
	}

	public evidence(eid: string): Evidence {
		if (this.#stale.has(eid)) throw new Error(`Stale evidence: ${eid}`)
		const record = this.#records.get(eid)
		if (!record) throw new Error(`Unknown evidence: ${eid}`)
		return { ...record }
	}

	public groupOrigin(origin: string, ...eids: string[]): void {
		this.#requireEvidence(eids)
		if (!origin.trim() || !known(origin)) {
			throw new Error("Expected a confirmed source name")
		}
		const target = this.#origins.get(origin) ?? origin
		const sources = new Set(eids.map((eid) => this.#origin(eid)))
		sources.delete(target)
		if (sources.size === 0) return
		for (const [alias, name] of this.#origins) {
			if (sources.has(name)) this.#origins.set(alias, target)
		}
		for (const source of sources) this.#origins.set(source, target)
		const changed = new Set<string>()
		for (const eid of this.#records.keys()) {
			if (this.#origin(eid) === target) changed.add(eid)
		}
		this.#reconsider(changed)
	}

	public origins(): Record<string, string[]> {
		const groups = new Map<string, string[]>()
		for (const eid of this.#records.keys()) {
			if (this.#stale.has(eid)) continue
			const origin = this.#origin(eid)
			if (typeof origin !== "string") continue
			const group = groups.get(origin)
			if (group) group.push(eid)
			else groups.set(origin, [eid])
		}
		return Object.fromEntries(groups)
	}

	public invalidate(...eids: string[]): void {
		this.#requireEvidence(eids)
		for (const id of eids) this.#stale.add(id)
		this.#reconsider(new Set(eids))
	}

	public assess(
		cid: string,
		verdict: Verdict,
		reason: string,
		options: AssessmentOptions = {},
	): void {
		const evidence = evidenceIds(cid, options, arguments.length, verdict)
		for (const eid of evidence) {
			if (!this.#records.has(eid) || this.#stale.has(eid)) {
				throw new Error(
					`${cid}: unknown or stale evidence ${eid}; use current IDs`,
				)
			}
		}
		if (
			!this.#claims.has(cid) ||
			typeof reason !== "string" ||
			!reason.trim()
		) {
			throw new Error(`${cid}: expected a known claim and a nonblank reason`)
		}
		this.reopen(new Set([cid]))
		this.#assessments.set(cid, { verdict, reason, evidence })
	}

	public unresolved(): string[] {
		return [...this.#claims.keys()].filter((cid) => !this.#assessments.has(cid))
	}

	public overview(): Record<string, [ClaimType, string, string]> {
		return Object.fromEntries(
			this.unresolved().map((cid) => {
				const { type, scope, claim } = this.requireClaim(cid)
				return [cid, [type, scope, claim]]
			}),
		)
	}

	public eligibleFacts(): Record<string, "supported" | "contradicted"> {
		const eligible: Record<string, "supported" | "contradicted"> = {}
		for (const [cid, { verdict }] of this.#assessments) {
			if (verdict !== "set aside" && this.requireClaim(cid).type === "fact") {
				eligible[cid] = verdict
			}
		}
		return eligible
	}

	public rate(
		candidate: string,
		requirement: string,
		outcome: Rating["outcome"],
		claims: readonly string[],
	): void {
		if (!this.requirements.includes(requirement) || !validOutcome(outcome)) {
			throw new Error("Use pass or fail for a known hard requirement")
		}
		const rejected: string[] = []
		for (const cid of claims) {
			const reason = this.#ineligible(cid)
			if (reason) rejected.push(`${cid} (${reason})`)
		}
		if (claims.length === 0 || rejected.length > 0) {
			const detail = rejected.join(", ") || "no claims supplied"
			throw new Error(
				`Need assessed facts: ${detail}. See panel.eligibleFacts()`,
			)
		}
		let ratings = this.#ratings.get(candidate)
		if (!ratings) {
			ratings = new Map()
			this.#ratings.set(candidate, ratings)
		}
		ratings.set(requirement, { outcome, claims: [...claims] })
	}

	public scorecard(
		candidate: string,
	): Record<string, Rating["outcome"] | "unknown"> {
		const ratings = this.#ratings.get(candidate)
		const scores = this.requirements.map(
			(requirement) =>
				[requirement, ratings?.get(requirement)?.outcome ?? "unknown"] as const,
		)
		return Object.fromEntries(scores)
	}

	public revise(requirements: readonly string[]): void {
		this.requirements = [...requirements]
		for (const ratings of this.#ratings.values()) {
			for (const key of ratings.keys()) {
				if (!requirements.includes(key)) ratings.delete(key)
			}
		}
		for (const [cid, { verdict }] of this.#assessments) {
			if (verdict === "set aside") this.#assessments.delete(cid)
		}
	}

	public reopen(ids: Set<string>): void {
		let changed = false
		for (const id of ids) {
			if (this.#assessments.delete(id)) changed = true
		}
		if (!changed) return
		for (const ratings of this.#ratings.values()) {
			for (const [requirement, rating] of ratings) {
				if (rating.claims.some((id) => ids.has(id))) ratings.delete(requirement)
			}
		}
	}

	#newClaim(claim: string, type: ClaimType, scope: string): string {
		const cid = `C${this.#claims.size + 1}`
		this.#claims.set(cid, {
			claim,
			type,
			scope,
			assertions: [],
			checks: new Map(),
		})
		return cid
	}

	#origin(eid: string): string | Evidence {
		const record = this.#records.get(eid)
		if (!record) throw new Error(`Unknown evidence: ${eid}`)
		// An unidentified source can be traced individually, never by its label.
		const key = known(record.origin) ? record.origin : record
		return this.#origins.get(key) ?? key
	}

	#requireEvidence(eids: string[]): void {
		if (eids.some((id) => !this.#records.has(id))) {
			throw new Error("Unknown evidence")
		}
	}

	#reconsider(changed: Set<string>): void {
		const affected = new Set<string>()
		for (const [cid, { evidence }] of this.#assessments) {
			if (evidence.some((eid) => changed.has(eid))) affected.add(cid)
		}
		this.reopen(affected)
	}

	#ineligible(cid: string): string | undefined {
		const claim = this.#claims.get(cid)
		if (!claim) return "unknown claim"
		if (claim.type !== "fact") return claim.type
		const assessment = this.#assessments.get(cid)
		if (!assessment) return "unassessed fact"
		return assessment.verdict === "set aside" ? "fact set aside" : undefined
	}
}
