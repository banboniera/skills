import { message, QUESTION } from "./schema.ts"

import type { Ledger } from "./ledger.ts"
import type { Outcome } from "./round.ts"
import type {
	Batch,
	Check,
	CheckResult,
	FINDING,
	Finding,
	Questions,
} from "./schema.ts"

type Results = Outcome<typeof FINDING>

export const prepareChecks = (
	ledger: Ledger,
	questions: Questions,
	submissions: Map<string, { member: string }>,
): Map<string, Check> => {
	const checks = new Map<string, Check>()
	for (const [key, [ids, question]] of Object.entries(questions)) {
		if (!Array.isArray(ids) || ids.length === 0) {
			throw new TypeError(`Expected known claim IDs for ${key}`)
		}
		const claimIds = new Set<string>(ids)
		const excluded = new Set<string>()
		for (const cid of claimIds) {
			const claim = ledger.requireClaim(cid, key)
			for (const { author } of claim.assertions) {
				if (author === null) continue
				const submission = submissions.get(author)
				if (!submission) throw new Error(`Unknown author: ${author}`)
				excluded.add(submission.member)
			}
		}
		checks.set(key, {
			claimIds,
			excluded,
			prompt: message(question, QUESTION),
		})
	}
	return checks
}

const checkResult = (
	ledger: Ledger,
	key: string,
	{ answers, missing }: Results,
): CheckResult => {
	const answer = answers.get(key)
	const failure = missing.get(key)
	if (!answer) {
		if (failure) return { state: "failed", limitations: [failure] }
		const reason = "No independent verifier available; chair must check"
		missing.set(key, reason)
		return { state: "unassigned", limitations: [reason] }
	}

	const evidence = answer.observations.map((observation) =>
		ledger.store(observation),
	)
	const observed = evidence.length > 0
	const limitations =
		observed || answer.limitations.length > 0
			? answer.limitations
			: ["No observation"]
	const result: Finding = {
		state: observed ? "observed" : "inconclusive",
		evidence,
		limitations,
	}
	if (failure) result.replaced = failure
	if (observed) missing.delete(key)
	else {
		const reasons = failure ? [failure, ...limitations] : limitations
		missing.set(key, reasons.join("; "))
	}
	return result
}

export const recordChecks = (
	ledger: Ledger,
	checks: Map<string, Check>,
	results: Results,
): Batch<Finding> => {
	const findings = new Map<string, Finding>()
	for (const [key, check] of checks) {
		const result = checkResult(ledger, key, results)
		if (result.state === "observed") findings.set(key, structuredClone(result))
		for (const cid of check.claimIds) {
			ledger.requireClaim(cid).checks.set(key, result)
		}
		ledger.reopen(check.claimIds)
	}
	return [Object.fromEntries(findings), Object.fromEntries(results.missing)]
}
