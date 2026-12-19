import { mkdtempSync, realpathSync, rmSync } from "node:fs"
import { tmpdir } from "node:os"
import { join } from "node:path"
import process from "node:process"

import { errorMessage } from "@oh-my-pi/pi-utils/type-guards"

import { compare } from "./compare.ts"
import { comparisonFlags, flags, printUsage, required } from "./options.ts"
import { build, headline } from "./results/report.ts"
import { register } from "./snapshot.ts"
import { Ledger } from "./spend/ledger.ts"

export { schedule } from "./execute.ts"
const report = (out: string): void => {
	const data = build(out)
	console.log(headline(data).join("\n"))
	console.log(
		`Quality criterion: ${data.quality}; safeguards: ${data.safeguards}; selection: ${data.selection}; cost limit: ${data.cost}`,
	)
	console.log(`Details: ${join(out, "report.md")}`)
}

const run = async (
	command: string,
	argv: string[],
	root: string,
	ledger: () => Ledger,
): Promise<number> => {
	switch (command) {
		case "inspect":
		case "compare":
		case "freeze": {
			const args = comparisonFlags(command, argv)
			return compare({ command, args, root, ledger, report })
		}
		case "register": {
			const id = required(flags(argv.slice(1), ["freeze"]), "freeze")
			if (!argv[0]) throw new Error("register requires a confirmation suite")
			register(ledger(), id, argv[0], root)
			break
		}
		case "usage": {
			printUsage(argv)
			break
		}
		case "report":
		case "spend":
		case "recover": {
			if (argv.length !== 1 || !argv[0]) {
				throw new Error(
					`expected one ${command === "report" ? "run directory" : "plan ID"}`,
				)
			}
			if (command === "report") report(argv[0])
			else if (command === "spend") {
				console.log(JSON.stringify(ledger().status(argv[0])))
			} else {
				console.log(`Cancelled ${ledger().recover(argv[0])} unstarted sessions`)
			}
			break
		}
		default: {
			throw new Error(
				"expected inspect, compare, freeze, register, report, spend, recover or usage",
			)
		}
	}
	return 0
}
const main = async (command: string, argv: string[]): Promise<number> => {
	const root = mkdtempSync(join(realpathSync(tmpdir()), "bench-"))
	let db: Ledger | undefined
	try {
		return await run(command, argv, root, () => (db ??= new Ledger()))
	} finally {
		db?.close()
		rmSync(root, { recursive: true, force: true })
	}
}

if (import.meta.main) {
	const [command, ...args] = process.argv.slice(2)
	try {
		process.exitCode = await main(command ?? "", args)
	} catch (error) {
		console.error(`${command ?? "bench"}: ${errorMessage(error)}`)
		process.exitCode = 1
	}
}
