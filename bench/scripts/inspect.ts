import { lstatSync, realpathSync } from "node:fs"
import { dirname, join, resolve } from "node:path"

import { isRecord } from "@oh-my-pi/pi-utils/type-guards"

import { ARMS, fingerprint } from "./core.ts"
import { required } from "./options.ts"
import { OUTPUT_PARENT, selftest } from "./runner/sandbox.ts"
import { prove } from "./runner/session.ts"
import { feasibility } from "./suite/design.ts"
import { difference, pair } from "./suite/profiles.ts"

import type { Args } from "./options.ts"
import type { Profiles } from "./settings.ts"
import type { Selection } from "./snapshot.ts"

const privateDirectories = (
	{ suite, out }: Args,
	folder: string | undefined,
): Record<string, string> => {
	const hidden: Record<string, string> = {}
	if (suite && folder) {
		hidden["source suite"] = dirname(realpathSync(suite))
		hidden["suite snapshot"] = realpathSync(folder)
	}
	if (out) {
		// Preflight must not create output directories before approval.
		let parent = dirname(resolve(out))
		while (!lstatSync(parent, { throwIfNoEntry: false })) {
			parent = dirname(parent)
		}
		hidden[OUTPUT_PARENT] = realpathSync(parent)
	}
	return hidden
}

const profiles = (
	args: Args,
	root: string,
	{ design, batch }: Selection,
): Profiles => {
	const result = pair(
		required(args, "baseline"),
		required(args, "candidate"),
		join(root, "profiles"),
		{
			skill: design.skill ?? null,
			calibration: design.contract.calibration,
		},
	)
	if (batch?.freeze) {
		const { profiles: manifests, directories } = batch.freeze.experiment
		if (!isRecord(manifests) || !isRecord(directories)) {
			throw new Error("Invalid confirmation freeze")
		}
		for (const arm of ARMS) {
			if (
				manifests[arm] !== fingerprint(result[arm].manifest()) ||
				!Bun.deepEquals(directories[arm], result[arm].directories, true)
			) {
				throw new Error("confirmation profiles do not match the freeze")
			}
		}
	}
	if (
		design.skill &&
		(design.contract.routing === "removal") === result.candidate.installed
	) {
		throw new Error(
			"contract.routing must be removal exactly when the candidate omits the skill",
		)
	}
	console.log(
		[
			"Baseline -> candidate:",
			...difference(result.baseline, result.candidate),
		].join("\n"),
	)
	return result
}

export const inspect = async (
	args: Args,
	root: string,
	selection: Selection,
): Promise<Profiles> => {
	const { batch, design } = selection
	const built = profiles(args, root, selection)
	console.log(feasibility(design, !batch || Boolean(batch.freeze)))
	const hidden = privateDirectories(args, batch?.folder)
	const issues = await selftest(root, hidden)
	if (issues.length > 0) throw new Error(issues.join("\n"))
	if (!batch) return built

	const { folder, suite } = batch
	const { cases, routing = [] } = suite
	const errors: string[] = []
	for (const arm of ARMS) {
		for (const group of [cases, routing]) {
			for (const item of group) {
				for (const error of await prove(item, folder, built[arm])) {
					errors.push(`${arm}: ${error}`)
				}
			}
		}
	}
	if (errors.length > 0) throw new Error(errors.join("\n"))
	console.log(
		`Inspection: ${cases.filter((item) => (item.checks?.length ?? 0) > 0).length}/${cases.length} cases with scripted checks verified on proof states; no agent outcomes measured.`,
	)
	return built
}
