import { mkdtempSync, realpathSync, rmSync } from "node:fs"
import { tmpdir } from "node:os"
import { join } from "node:path"
import process from "node:process"

import { errorMessage } from "@oh-my-pi/pi-utils/type-guards"

import { compare, freeze, inspect, report } from "./compare.ts"
import { flags } from "./options.ts"
import { validateUsage } from "./results/usage.ts"
import { register } from "./snapshot.ts"
import { Ledger } from "./spend/ledger.ts"

import type { Context } from "./compare.ts"

const single = (argv: string[], description: string): string => {
	const [value] = argv
	if (argv.length !== 1 || !value) {
		throw new Error(`expected one ${description}`)
	}
	return value
}

const expected =
	"expected inspect, compare, freeze, register, report, spend, recover or usage"

const run = async (
	command: string,
	argv: string[],
	context: Context,
): Promise<number> => {
	const { root, ledger } = context
	switch (command) {
		case "inspect": {
			await inspect(argv, context)
			break
		}
		case "freeze": {
			await freeze(argv, context)
			break
		}
		case "compare": {
			return compare(argv, context)
		}
		case "register": {
			const args = flags(argv.slice(1), ["freeze"])
			if (!argv[0]) throw new Error("register requires a confirmation suite")
			register(ledger(), args.freeze, argv[0], root)
			break
		}
		case "usage": {
			const paths = flags(argv, ["report", "usage"])
			const usage = validateUsage(paths.report, paths.usage)
			console.log(JSON.stringify(usage, null, 2))
			break
		}
		case "report": {
			report(single(argv, "run directory"))
			break
		}
		case "spend": {
			const plan = single(argv, "plan ID")
			console.log(JSON.stringify(ledger().status(plan)))
			break
		}
		case "recover": {
			const plan = single(argv, "plan ID")
			console.log(`Cancelled ${ledger().recover(plan)} unstarted sessions`)
			break
		}
		default: {
			throw new Error(expected)
		}
	}
	return 0
}
const main = async (command: string, argv: string[]): Promise<number> => {
	const root = mkdtempSync(join(realpathSync(tmpdir()), "bench-"))
	let db: Ledger | undefined
	try {
		return await run(command, argv, {
			root,
			ledger: () => (db ??= new Ledger()),
		})
	} finally {
		db?.close()
		rmSync(root, { recursive: true, force: true })
	}
}

if (import.meta.main) {
	const [command, ...args] = Bun.argv.slice(2)
	try {
		process.exitCode = await main(command ?? "", args)
	} catch (error) {
		console.error(`${command ?? "bench"}: ${errorMessage(error)}`)
		process.exitCode = 1
	}
}
