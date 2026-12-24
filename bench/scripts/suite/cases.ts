// Shapes guaranteed by suite validation.
import type { Arm, JsonObject } from "../core.ts"

type SuiteItem = {
	id: string
	author?: { agent: string; model: string }
} & JsonObject

export type Workspace = {
	fixture?: string
	setup?: string
	max_time?: string
	checks?: { name: string; run: string; timeout?: number }[]
}

export type Proof = {
	answer?: string | null
	overlay?: string | null
	session?: string | null
	delivered?: number[]
	fails?: string[]
	fails_expectations?: string[]
}

export type Decision = { tools?: string[]; match?: string | null }

export type SuiteCase = {
	kind: string
	family: string
	prompt: string
	capability?: string
	incident?: {
		conditions: string
		observed: string
		signal: string
		exception: string
		intervention?: string
	}
	prior_prompts?: string[]
	interaction?: JsonObject[]
	decision?: Decision
	unchanged?: boolean
	expectations?: string[]
	// Required with checks or expectations, as is at least one wrong proof.
	reference?: Proof
	alternatives?: Proof[]
	wrong?: Proof[]
	required_workers?: Partial<Record<Arm, number>>
} & Workspace &
	SuiteItem

export type SuiteProbe = {
	query: string
	should_load: boolean
	fixture?: string
} & SuiteItem
