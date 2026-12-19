import { CHECK, message, QUESTION } from "./schema.ts"

import type { Ledger } from "./ledger.ts"
import type {
	Batch,
	Check,
	CheckResult,
	FINDING,
	Finding,
	Parsed,
	Questions,
} from "./schema.ts"

const validIds = (ids: readonly string[]): boolean =>
	Array.isArray(ids) && ids.length > 0

export const prepareChecks = (
	ledger: Ledger,
	questions: Questions,
	submissions: Map<string, { member: string }>,
): Map<string, Check> => {
	const checks = new Map<string, Check>()
	for (const [key, [ids, question]] of Object.entries(questions)) {
		if (!validIds(ids)) {
			throw new TypeError(`Expected known claim IDs for ${key}`)
		}
		const excluded = new Set<string>()
		for (const cid of ids) {
			const claim = ledger.requireClaim(cid, key)
			for (const { author } of claim.assertions) {
				if (author === null) continue
				const submission = submissions.get(author)
				if (!submission) throw new Error(`Unknown author: ${author}`)
				excluded.add(submission.member)
			}
		}
		checks.set(key, {
			claimIds: [...ids],
			excluded,
			prompt: message(CHECK, question, QUESTION),
		})
	}
	return checks
}

type Results = {
	answers: Map<string, Parsed<typeof FINDING>>
	missing: Map<string, string>
}

const checkResult = (
	ledger: Ledger,
	key: string,
	jobs: Map<string, string>,
	{ answers, missing }: Results,
): CheckResult => {
	const answer = answers.get(key)
	if (!answer) {
		const assigned = jobs.has(key)
		if (!assigned) {
			missing.set(key, "No independent verifier available; chair must check")
		}
		const reason = missing.get(key)
		if (!reason) throw new Error(`Missing failure for ${key}`)
		return {
			state: assigned ? "failed" : "unassigned",
			limitations: [reason],
		}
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
	const replaced = missing.get(key)
	if (replaced) result.replaced = replaced
	if (observed) missing.delete(key)
	else {
		missing.set(
			key,
			[...(replaced ? [replaced] : []), ...limitations].join("; "),
		)
	}
	return result
}

export const recordChecks = (
	ledger: Ledger,
	checks: Map<string, Check>,
	jobs: Map<string, string>,
	results: Results,
): Batch<Finding> => {
	const findings = new Map<string, Finding>()
	for (const [key, check] of checks) {
		const result = checkResult(ledger, key, jobs, results)
		if (result.state === "observed") findings.set(key, structuredClone(result))
		for (const cid of check.claimIds) {
			ledger.requireClaim(cid).checks.set(key, result)
		}
		ledger.reopen(new Set(check.claimIds))
	}
	return [Object.fromEntries(findings), Object.fromEntries(results.missing)]
}
