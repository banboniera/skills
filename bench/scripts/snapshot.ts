import { cpSync, lstatSync, realpathSync } from "node:fs"
import { basename, dirname, join, relative } from "node:path"

import { isRecord } from "@oh-my-pi/pi-utils/type-guards"

import { possibleModels, withoutProvider } from "./models.ts"
import { designFor, feasibility, panelDigest } from "./suite/design.ts"
import { isConfirm, load } from "./suite/suite.ts"
import { developmentDigest, isHoldoutPath, treeDigest } from "./suite/tree.ts"

import type { Freeze } from "./spend/freeze.ts"
import type { Ledger } from "./spend/ledger.ts"
import type { Design } from "./suite/design.ts"
import type { Suite } from "./suite/suite.ts"

const snapshot = (
	path: string,
	root: string,
	digest: string,
	confirm: boolean,
): { suite: Suite; folder: string } => {
	const source = dirname(path)
	const dest = join(root, "suite")
	if (!relative(source, root).startsWith("../")) {
		throw new Error("put the suite and its fixtures in a dedicated directory")
	}
	cpSync(source, dest, {
		recursive: true,
		filter(file) {
			const stat = lstatSync(file)
			if (!stat.isFile() && !stat.isDirectory()) {
				throw new Error("unsupported file or symbolic link in suite")
			}
			return confirm || !stat.isDirectory() || !isHoldoutPath(source, file)
		},
	})
	if (treeDigest(dest) !== digest) {
		throw new Error("suite changed while copying")
	}
	const data = load(join(dest, basename(path)))
	if (Boolean(data.confirm) !== confirm) {
		throw new Error("suite changed during snapshot")
	}
	return { suite: data, folder: dest }
}

const verifyPanel = (data: Suite, design: Design, freeze: Freeze): string => {
	const holdout = panelDigest(data)
	if (freeze.holdout !== null && freeze.holdout !== holdout) {
		throw new Error("confirmation panel is not registered")
	}
	freeze.checkDesign(design)
	const { models } = freeze.experiment
	if (!isRecord(models)) throw new Error("Invalid confirmation freeze")
	const frozen = new Set<string>()
	for (const group of Object.values(models)) {
		if (!Array.isArray(group)) throw new Error("Invalid confirmation freeze")
		for (const id of group) {
			if (typeof id !== "string") throw new Error("Invalid confirmation freeze")
			frozen.add(withoutProvider(id))
		}
	}
	for (const item of [...data.cases, ...(data.routing ?? [])]) {
		if (!item.author) throw new Error("missing confirmation author")
		const author = item.author.model.trim()
		if (possibleModels(author).some((id) => frozen.has(id))) {
			throw new Error(
				"confirmation author must differ from the frozen trial and worker models",
			)
		}
	}
	return holdout
}

export const register = (
	db: Ledger,
	id: string,
	suite: string,
	root: string,
): void => {
	const freeze = db.available(id)
	const path = realpathSync(suite)
	if (!isConfirm(path)) {
		throw new Error("register requires a confirmation suite")
	}
	const digest = treeDigest(dirname(path))
	const { suite: data } = snapshot(path, root, digest, true)
	const design = designFor(data)
	const holdout = verifyPanel(data, design, freeze)
	console.log(feasibility(design, true))
	db.register(digest, id, design, holdout)
	console.log(`Registered ${digest}`)
}

const confirmationDigest = (directory: string): string => {
	// Do not materialize a holdout or reveal fixture names on failed lookup.
	try {
		return treeDigest(directory)
	} catch (error) {
		throw new Error(
			"cannot identify confirmation batch; check the suite and its fixtures",
			{ cause: error },
		)
	}
}

export type Batch = {
	suite: Suite
	folder: string
	digest: string
	design: Design
	// Present exactly when this is a confirmation batch.
	freeze: Freeze | undefined
}

/** Snapshot a suite. Look up a confirmation batch before copying its files. */
export const openBatch = (
	file: string,
	root: string,
	registration: (batch: string) => Freeze | null,
): Batch => {
	const path = realpathSync(file)
	const confirm = isConfirm(path)
	const directory = dirname(path)
	const digest = confirm
		? confirmationDigest(directory)
		: developmentDigest(directory)
	const freeze = confirm ? registration(digest) : undefined
	if (freeze === null) {
		throw new Error(
			"confirmation batch is not registered; register before inspection",
		)
	}
	const { suite, folder } = snapshot(path, root, digest, confirm)
	const design = designFor(suite)
	if (freeze) verifyPanel(suite, design, freeze)
	return { suite, folder, digest, design, freeze }
}
