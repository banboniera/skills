import type { Check } from "./schema.ts"

// Per-call selectors must be exact; modelRoles grants access, not alias expansion.
export const MODELS: Readonly<Record<string, string>> = Object.freeze({
	"council-opus": "anthropic/claude-opus-5-6:medium",
	"council-sol": "openai-codex/gpt-6.2-sol:high",
	"council-fable": "anthropic/claude-fable-5-2:medium",
	"council-astra": "openai-codex/gpt-6.3-astra:high",
	"council-neon": "antigravity-cli/gemini-4-neon:high",
	"council-helium": "antigravity-cli/gemini-helium:high",
})
export const MEMBERS = Object.keys(MODELS)
const PROVIDERS = new Map(
	Object.entries(MODELS).map(([member, model]) => [
		member,
		model.slice(0, model.indexOf("/")),
	]),
)

export const rankSpares = (
	spares: string[],
	authors: Set<string>,
): string[] => {
	// Promote one unused member per untried provider before returning to roster order.
	const tried = new Set(
		MEMBERS.filter((member) => !spares.includes(member)).map((member) =>
			PROVIDERS.get(member),
		),
	)
	const preferred: string[] = [],
		remaining: string[] = []
	for (const member of spares) {
		const provider = PROVIDERS.get(member)
		if (tried.has(provider) || authors.has(member)) remaining.push(member)
		else {
			preferred.push(member)
			tried.add(provider)
		}
	}
	return [...preferred, ...remaining]
}

// Move an earlier check only if it can keep an independent reviewer.
export const match = (
	keys: Iterable<string>,
	reviewers: string[],
	checks?: Map<string, Check>,
): Map<string, string> => {
	const matches = new Map<string, string>()
	if (!checks) {
		const available = reviewers.values()
		for (const key of keys) {
			const reviewer = available.next()
			if (reviewer.done) break
			matches.set(key, reviewer.value)
		}
		return matches
	}
	const assigned = new Map<string, string>()
	const assign = (key: string, seen: Set<string>): boolean => {
		const check = checks.get(key)
		if (!check) throw new Error(`Unknown check: ${key}`)
		for (const member of reviewers) {
			if (seen.has(member) || check.excluded.has(member)) continue
			seen.add(member)
			const previous = assigned.get(member)
			if (previous === undefined || assign(previous, seen)) {
				assigned.set(member, key)
				return true
			}
		}
		return false
	}
	for (const key of keys) assign(key, new Set())
	for (const [member, key] of assigned) matches.set(key, member)
	return matches
}
