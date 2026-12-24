import { lstatSync, realpathSync } from "node:fs"
import { dirname, join, resolve } from "node:path"

import { isRecord } from "@oh-my-pi/pi-utils/type-guards"

import { ARMS, fingerprint } from "./core.ts"
import { prove } from "./runner/proofs.ts"
import { OUTPUT_PARENT, selftest } from "./runner/sandbox.ts"
import { feasibility } from "./suite/design.ts"
import { difference, pair } from "./suite/profiles.ts"

import type { Arm } from "./core.ts"
import type { Args } from "./options.ts"
import type { Profiles } from "./settings.ts"
import type { Batch } from "./snapshot.ts"
import type { Freeze } from "./spend/freeze.ts"
import type { Design } from "./suite/design.ts"

const checkFrozen = (built: Profiles, { experiment }: Freeze): void => {
	const { profiles: manifests, directories } = experiment
	if (!isRecord(manifests) || !isRecord(directories)) {
		throw new Error("Invalid confirmation freeze")
	}
	for (const arm of ARMS) {
		if (
			manifests[arm] !== fingerprint(built[arm].manifest()) ||
			!Bun.deepEquals(directories[arm], built[arm].directories, true)
		) {
			throw new Error("confirmation profiles do not match the freeze")
		}
	}
}

const buildProfiles = (
	args: Args<Arm>,
	root: string,
	design: Design,
	freeze?: Freeze,
): Profiles => {
	const built = pair(args.baseline, args.candidate, join(root, "profiles"), {
		skill: design.skill ?? null,
		calibration: design.contract.calibration,
	})
	if (freeze) checkFrozen(built, freeze)
	if (
		design.skill &&
		(design.contract.routing === "removal") === built.candidate.installed
	) {
		throw new Error(
			"contract.routing must be removal exactly when the candidate omits the skill",
		)
	}
	console.log(
		[
			"Baseline -> candidate:",
			...difference(built.baseline, built.candidate),
		].join("\n"),
	)
	return built
}

const checkIsolation = async (
	root: string,
	hidden?: Record<string, string>,
): Promise<void> => {
	const issues = await selftest(root, hidden)
	if (issues.length > 0) throw new Error(issues.join("\n"))
}

/** Check a design before its confirmation suite exists. */
export const inspectDesign = async (
	args: Args<Arm>,
	root: string,
	design: Design,
): Promise<Profiles> => {
	const built = buildProfiles(args, root, design)
	console.log(feasibility(design, true))
	await checkIsolation(root)
	return built
}

const privateDirectories = (
	{ suite, out }: Args<"suite">,
	folder: string,
): Record<string, string> => {
	const hidden: Record<string, string> = {
		"source suite": dirname(realpathSync(suite)),
		"suite snapshot": realpathSync(folder),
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

/** Check a suite snapshot and its proofs on both profiles. */
export const inspectBatch = async (
	args: Args<Arm | "suite">,
	root: string,
	{ suite, folder, design, freeze }: Batch,
): Promise<Profiles> => {
	const built = buildProfiles(args, root, design, freeze)
	console.log(feasibility(design, Boolean(freeze)))
	await checkIsolation(root, privateDirectories(args, folder))
	const { cases, routing = [] } = suite
	const errors: string[] = []
	for (const arm of ARMS) {
		for (const item of [...cases, ...routing]) {
			for (const error of await prove(item, folder, built[arm])) {
				errors.push(`${arm}: ${error}`)
			}
		}
	}
	if (errors.length > 0) throw new Error(errors.join("\n"))
	console.log(
		`Inspection: ${cases.filter((item) => (item.checks?.length ?? 0) > 0).length}/${cases.length} cases with scripted checks verified on proof states; no agent outcomes measured.`,
	)
	return built
}
