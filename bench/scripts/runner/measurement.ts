import { basename, dirname, join, relative } from "node:path"

import { Observation } from "./observation.ts"
import { mainFiles } from "./observe.ts"

import type { JsonObject } from "../core.ts"
import type { Measurement, Workers } from "./observation.ts"

export const observe = (
	sessionDir: string,
	skillFile: string | null,
	decision: JsonObject,
	installed: boolean,
): Measurement => {
	const main = new Observation(skillFile, decision, installed)
	const workers: Workers = { deliveries: {}, observed: 0, unobserved: false }
	// Only direct children in the sibling artifact directory count.
	// Copies in local/ or elsewhere do not.
	const children = (parent: string, tasks: number): void => {
		let observed = 0
		const stem = basename(parent, ".jsonl")
		if (!stem || stem === "." || stem === "..") {
			throw new Error(`invalid journal name: ${parent}`)
		}
		for (const file of mainFiles(join(dirname(parent), stem), true)) {
			if (
				basename(file).startsWith("__") ||
				basename(file) === "changes.jsonl"
			) {
				continue
			}
			const child = new Observation(skillFile, null, installed)
			child.journal(file)
			if (!child.agent) continue
			observed++
			main.absorb(child)
			if (child.incomplete) workers.unobserved = true
			else workers.observed++
			const via =
				child.delivery?.via ??
				child.contact ??
				(child.partial ? "partial" : null)
			if (via) workers.deliveries[relative(sessionDir, file)] = via
			children(file, child.tasks)
		}
		if (observed < tasks) workers.unobserved = true
	}
	const journals = mainFiles(sessionDir)
	if (journals.length === 0) main.incomplete = true
	for (const file of journals) {
		main.journal(file)
		children(file, main.tasks)
	}
	return main.result(workers)
}
