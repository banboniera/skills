import { cpSync, lstatSync, realpathSync } from "node:fs"
import { basename, dirname, join, relative } from "node:path"

import { parseModelSpeed } from "@oh-my-pi/pi-coding-agent/config/service-tier"
import { CLI_THINKING_LEVELS } from "@oh-my-pi/pi-coding-agent/thinking/cli-levels"
import { isRecord } from "@oh-my-pi/pi-utils/type-guards"

import {
	designFor,
	feasibility,
	panelDigest,
	readDesign,
} from "./suite/design.ts"
import { isConfirm, load } from "./suite/suite.ts"
import { developmentDigest, isHoldoutPath, treeDigest } from "./suite/tree.ts"

import type { Freeze, Ledger } from "./spend/ledger.ts"
import type { Design } from "./suite/design.ts"
import type { Suite } from "./suite/suite.ts"

// The full OMP selector parser loads project dotenv into the host. Keep it in
// discovery; here we only need to exclude modified selectors, not route them.
const levels = [
	"inherit",
	...CLI_THINKING_LEVELS.filter((level) => level !== "auto"),
]
export const modelId = (selector: string): string => {
	const route = selector.lastIndexOf("@")
	let id =
		route > 0 && selector[route - 1] !== "/"
			? selector.slice(0, route)
			: selector
	for (;;) {
		const colon = id.lastIndexOf(":")
		if (colon === -1) return id
		const suffix = id.slice(colon + 1)
		if (
			suffix !== "auto" &&
			!parseModelSpeed(suffix) &&
			!(
				suffix.length >= 2 &&
				levels.filter((level) => level.startsWith(suffix)).length === 1
			)
		) {
			return id
		}
		id = id.slice(0, colon)
	}
}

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
			frozen.add(id.slice(id.indexOf("/") + 1))
		}
	}
	for (const item of [...data.cases, ...(data.routing ?? [])]) {
		// An author may specify a bare ID, including an ID containing slashes.
		if (!item.author) throw new Error("missing confirmation author")
		const author = item.author.model.trim()
		const base = modelId(author)
		if (
			frozen.has(author) ||
			frozen.has(author.slice(author.indexOf("/") + 1)) ||
			frozen.has(base) ||
			frozen.has(base.slice(base.indexOf("/") + 1))
		) {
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
	freeze: Freeze | undefined
}

// Freezing uses the design alone, before a batch exists.
export type Selection = { count: number; design: Design; batch?: Batch }
export const select = (
	command: string,
	file: string,
	root: string,
	ledger: () => Ledger,
): Selection => {
	if (command === "freeze") return readDesign(file)
	const path = realpathSync(file)
	const confirm = isConfirm(path)
	const directory = dirname(path)
	const digest = confirm
		? confirmationDigest(directory)
		: developmentDigest(directory)
	const freeze = confirm
		? ledger().registration(digest, command === "inspect")
		: undefined
	if (freeze === null) {
		throw new Error(
			"confirmation batch is not registered; register before inspection",
		)
	}
	const { suite, folder } = snapshot(path, root, digest, confirm)
	const design = designFor(suite)
	if (freeze) verifyPanel(suite, design, freeze)
	return {
		count: suite.cases.length + (suite.routing?.length ?? 0),
		design,
		batch: { suite, folder, digest, freeze },
	}
}
