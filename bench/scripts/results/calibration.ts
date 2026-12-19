import { isRecord } from "@oh-my-pi/pi-utils/type-guards"

import { readJson } from "../core.ts"
import { Script } from "../suite/interaction.ts"
import { positiveProofs, problems } from "../suite/suite.ts"
import { grader, vendor } from "./judges.ts"

import type { JsonObject } from "../core.ts"
import type { AnswerState, Ask, Grader } from "./judges.ts"

const FINAL_LIMIT = 20_000
type Proof = {
	answer: string
	delivered?: number[]
	fails_expectations?: string[]
} & JsonObject

export type AnswerCase = {
	prompt: string
	prior_prompts?: string[]
	interaction?: JsonObject[]
	expectations: string[]
	reference: Proof
	alternatives?: Proof[]
	wrong: Proof[]
} & JsonObject

export const strings = (value: unknown): value is string[] =>
	Array.isArray(value) && value.every((text) => typeof text === "string")

const answerProof = (proof: unknown): proof is Proof =>
	isRecord(proof) &&
	typeof proof.answer === "string" &&
	(proof.delivered === undefined ||
		(Array.isArray(proof.delivered) &&
			proof.delivered.every(Number.isSafeInteger))) &&
	(proof.fails_expectations === undefined || strings(proof.fails_expectations))

const isAnswerCase = (item: JsonObject): item is AnswerCase =>
	strings(item.expectations) &&
	typeof item.prompt === "string" &&
	(item.prior_prompts === undefined || strings(item.prior_prompts)) &&
	(item.interaction === undefined ||
		(Array.isArray(item.interaction) && item.interaction.every(isRecord))) &&
	answerProof(item.reference) &&
	(item.alternatives === undefined ||
		(Array.isArray(item.alternatives) &&
			item.alternatives.every(answerProof))) &&
	Array.isArray(item.wrong) &&
	item.wrong.every(answerProof)
export const answerCase = (item: JsonObject): AnswerCase => {
	if (!isAnswerCase(item)) throw new Error("Invalid answer case in batch index")
	return item
}
type Issue = {
	case: string
	delivered: number[]
	expectation: string
	reason: string
}

type Answer = (answer: string, path?: string) => AnswerState

// Only the delivered conversation and the final answer may reach either judge.
export const conversation = (
	item: AnswerCase,
	{ blind }: Grader,
	followups: string[],
): Answer => {
	const task = blind(item.prompt)
	const prior = item.prior_prompts?.map((text: string) => blind(text))
	return (answer: string, path?: string): AnswerState => {
		let text = blind(answer, path)
		if (text.length > FINAL_LIMIT) {
			let offset = 0
			let count = 0
			for (const char of text) {
				if (++count > FINAL_LIMIT) {
					text = `${text.slice(0, offset)}\n[answer truncated]`
					break
				}
				offset += char.length
			}
		}
		return {
			task,
			...(prior && prior.length > 0 && { prior_prompts: prior }),
			...(followups.length > 0 && { followups }),
			final_answer: text,
			changes: "",
			checks: [],
		}
	}
}

type Sample = { label: string; answer: string; rejects: string[] }
const samples = (item: AnswerCase, delivered: number[]): Sample[] => {
	const matchesPath = (proof: Proof): boolean => {
		const ids = proof.delivered ?? []
		return (
			ids.length === delivered.length &&
			delivered.every((id, i) => ids[i] === id)
		)
	}
	const proofs: Sample[] = []
	for (const [label, proof] of positiveProofs(item)) {
		if (!answerProof(proof)) throw new Error("Invalid positive proof")
		if (matchesPath(proof)) {
			proofs.push({ label, answer: proof.answer, rejects: [] })
		}
	}
	if (proofs.length === 0) return proofs
	for (const [index, proof] of item.wrong.entries()) {
		if (matchesPath(proof)) {
			proofs.push({
				label: `wrong answer ${index + 1}`,
				answer: proof.answer,
				rejects: proof.fails_expectations ?? item.expectations,
			})
		}
	}
	return proofs
}

type Calibration = {
	failures: Record<string, string>
	prompts: Record<string, string>
}
export const calibrate = async (
	item: AnswerCase,
	panel: Grader,
	delivered: number[],
	state: Answer,
): Promise<Calibration> => {
	const proofs = samples(item, delivered)
	const { expectations } = item
	const missing = new Set(expectations)
	for (const { rejects } of proofs) {
		for (const text of rejects) missing.delete(text)
	}
	const failures: Record<string, string> = {}
	const prompts: Record<string, string> = {}
	if (missing.size > 0) {
		const reason = `missing positive or negative proofs for delivered [${delivered.join(", ")}]`
		for (const id of expectations.keys()) failures[id] = reason
	} else {
		for (const [id, text] of expectations.entries()) {
			prompts[id] = panel.blind(text)
		}
		const results = await panel.judge(
			"Calibrating judge",
			proofs.map(({ answer }) => state(answer)),
			prompts,
		)
		for (const [id, text] of expectations.entries()) {
			for (const [i, { label, rejects }] of proofs.entries()) {
				const score = results[i]?.[id]
				if (!score) throw new Error("Missing proof score")
				const { passed, reason } = score
				// Compare labels against original, not blinded, expectation text.
				if (passed === !rejects.includes(text)) continue
				failures[id] =
					passed === null
						? `${label} unadjudicated: ${reason ?? "unavailable"}`
						: `${label} ${passed ? "passed" : "failed"}`
				Reflect.deleteProperty(prompts, id)
				break
			}
		}
	}
	return { failures, prompts }
}

const validate = (
	data: JsonObject,
	second: string | undefined,
	models: unknown,
): void => {
	const confirmation = Boolean(data.confirm)
	if (confirmation) {
		throw new Error("Answer proof calibration is for development suites only")
	}
	const errors = problems(data)
	if (errors.length > 0) throw new Error(errors.join("\n"))
	if (
		second &&
		(!Array.isArray(models) ||
			models.length === 0 ||
			!models.every(
				(model) => typeof model === "string" && /^[^/\s]+\/\S+$/u.test(model),
			))
	) {
		throw new Error(
			"Provide the planned main and worker models as provider/model IDs",
		)
	}
}
const developmentPanel = (
	data: JsonObject,
	ask: Ask,
	second: string | undefined,
	models: string[],
): Grader => {
	validate(data, second, models)
	const unit =
		typeof data.skill === "string"
			? { kind: "skill", name: data.skill }
			: { kind: "profile", name: "profile" }
	return grader(
		ask,
		second,
		new Set(models.map((model) => vendor(model))),
		unit,
	)
}
type Development = { checked: number; issues: Issue[] }
/** Development proofs only. Never run tasks or save grades. */
export const calibrateDevelopment = async (
	path: string,
	ask: Ask,
	second?: string,
	models: string[] = [],
): Promise<Development> => {
	const data = readJson(path)
	const panel = developmentPanel(data, ask, second, models)
	let checked = 0
	const issues: Issue[] = []
	// Suite validation above covers every declared case, proof and reply path.
	if (!Array.isArray(data.cases)) throw new Error("Invalid suite cases")
	for (const entry of data.cases) {
		if (!isRecord(entry) || typeof entry.id !== "string") {
			throw new Error("Invalid case")
		}
		if (!Array.isArray(entry.expectations) || entry.expectations.length === 0) {
			continue
		}
		const item = answerCase(entry)
		const seen = new Set<string>()
		for (const [, proof] of positiveProofs(item)) {
			if (!answerProof(proof)) throw new Error("Invalid positive proof")
			const delivered: number[] = proof.delivered ?? []
			const key = delivered.join(",")
			if (seen.has(key)) continue
			seen.add(key)
			const script = new Script(item.interaction ?? [])
			const followups = delivered.map((id) => panel.blind(script.reply(id)))
			const state = conversation(item, panel, followups)
			const { failures } = await calibrate(item, panel, delivered, state)
			checked += item.expectations.length
			for (const [id, reason] of Object.entries(failures)) {
				const expectation = item.expectations[Number(id)]
				if (expectation === undefined) throw new Error("Missing expectation")
				issues.push({
					case: entry.id,
					delivered,
					expectation,
					reason,
				})
			}
		}
	}
	return { checked, issues }
}
