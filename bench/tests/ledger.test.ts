import { Database } from "bun:sqlite"
import { afterEach, beforeEach, expect, test } from "bun:test"
import { chmodSync, mkdtempSync, rmSync, statSync, symlinkSync } from "node:fs"
import { tmpdir } from "node:os"
import { dirname, join } from "node:path"
import process from "node:process"
import { fileURLToPath } from "node:url"

import { fingerprint } from "../scripts/core.ts"
import { Ledger } from "../scripts/spend/ledger.ts"

const design = { families: { target: 10 } }
const experiment = { design, profiles: { candidate: "candidate" } }
const freezeDigest = fingerprint(experiment)
let root: string
let path: string
let ledger: Ledger
let plan: string

beforeEach(() => {
	root = mkdtempSync(join(tmpdir(), "bench-ledger-"))
	path = join(root, "omp-trials/ledger.db")
	ledger = new Ledger(path)
	plan = ledger.recordPlan(
		{ model: "vendor/model" },
		"approve this plan",
		"1.00",
	)
})

afterEach(() => {
	ledger.close()
	rmSync(root, { force: true, recursive: true })
})

// Release the contenders only when each process has its own open connection.
const contender = `
import { Ledger } from "./spend/ledger.ts"
const ledger = new Ledger()
const { promise, resolve } = Promise.withResolvers()
process.once("message", resolve)
process.send("ready")
const [operation, ...args] = await promise
process.disconnect()
try {
	console.log(JSON.stringify(ledger[operation](...args) ?? null))
} catch (error) {
	if (operation !== "register" || !error.message.includes("already")) throw error
	console.log(JSON.stringify("already"))
} finally {
	ledger.close()
}`

const compete = async (operations: unknown[][]): Promise<unknown[]> => {
	let ready = 0
	const children = operations.map(() =>
		Bun.spawn(
			[process.execPath, "--no-install", "--no-env-file", "-e", contender],
			{
				cwd: fileURLToPath(new URL("../scripts", import.meta.url)),
				env: { HOME: root, XDG_STATE_HOME: root },
				stderr: "pipe",
				timeout: 4000,
				ipc() {
					if (++ready === operations.length) {
						for (const [index, child] of children.entries()) {
							child.send(operations[index])
						}
					}
				},
			},
		),
	)
	return Promise.all(
		children.map(async (child) => {
			const [status, error, output] = await Promise.all([
				child.exited,
				child.stderr.text(),
				child.stdout.text(),
			])
			if (status !== 0) {
				throw new Error(error || `ledger contender exited ${status}`)
			}
			const result: unknown = JSON.parse(output)
			return result
		}),
	)
}

const reserve = <const K extends string[]>(
	id: string,
	keys: K,
	amount: string,
): { [I in keyof K]: number } => {
	const tickets = ledger.reserveSessions(id, keys, amount)
	const complete = (
		values: number[] | null,
	): values is { [I in keyof K]: number } => values?.length === keys.length
	if (!complete(tickets)) throw new Error("Expected a ticket per session")
	return tickets
}

test("persists the approved fields and answer under private storage", () => {
	expect(statSync(dirname(path)).mode & 0o777).toBe(0o700)
	using db = new Database(path, { readonly: true })
	const row = db
		.query<{ fields: string; answer: string }, [string]>(
			"SELECT fields, answer FROM plans WHERE id = ?",
		)
		.get(plan)
	if (!row) throw new Error("Missing recorded plan")
	expect(JSON.parse(row.fields)).toStrictEqual({ model: "vendor/model" })
	expect(row.answer).toBe("approve this plan")
	expect(() => ledger.recordPlan({ cost: Number.NaN }, "yes", "1")).toThrow(
		"Non-finite number",
	)
})

test("refuses symlinked ledger files and shared ledger directories", () => {
	const linked = join(root, "link")
	symlinkSync(path, linked)
	expect(() => new Ledger(linked)).toThrow(/regular ledger file/u)
	chmodSync(dirname(path), 0o755)
	expect(() => new Ledger(path)).toThrow(/private ledger directory/u)
})

test("reopened ledger preserves budget and pending charges", () => {
	ledger.reserveSessions(plan, ["a", "b"], "0.41")
	ledger.close()
	ledger = new Ledger(path)
	expect(ledger.status(plan).left).toBe("0.18")
	expect(ledger.reserveSessions(plan, ["c"], "0.19")).toBeNull()
	expect(() => ledger.status("unknown")).toThrow(/unknown plan/u)
	expect(() => ledger.recover("unknown")).toThrow(/unknown plan/u)
})

test("recovers only unstarted reservations for the requested plan", () => {
	const [settled, running, unstarted] = reserve(plan, ["a", "b", "c"], ".2")

	const other = ledger.recordPlan({}, "yes", "2")
	const [otherTicket] = reserve(other, ["d"], "1")
	expect(ledger.start(settled)).toBe(true)
	ledger.settle(settled, ".1")
	expect(ledger.start(running)).toBe(true)
	expect(ledger.start(running)).toBe(false)
	ledger.close()
	ledger = new Ledger(path)
	expect(ledger.recover(plan)).toBe(1)
	expect(ledger.start(unstarted)).toBe(false)
	expect(ledger.recover(plan)).toBe(0)
	expect(ledger.status(plan)).toStrictEqual({
		budget: "1",
		settled: "0.1",
		reserved: "0.2",
		left: "0.7",
	})
	expect(ledger.start(otherTicket)).toBe(true)
})

test("launch and recovery are mutually exclusive across processes", async () => {
	const [ticket] = reserve(plan, ["one"], "1")
	const [started, recovered] = await compete([
		["start", ticket],
		["recover", plan],
	])
	expect(started).toBeBoolean()
	expect(recovered).toBeNumber()
	expect(Number(started) + Number(recovered)).toBe(1)
	expect(ledger.status(plan).reserved).toBe(started === true ? "1" : "0")
})

test("unfunded batches reserve nothing", () => {
	expect(ledger.reserveSessions(plan, ["a", "b"], "0.51")).toBeNull()
	const [first, second] = reserve(plan, ["a", "b"], "0.50")
	expect(first).not.toBe(second)
	expect(ledger.status(plan).left).toBe("0")
})

test("concurrent reservations never overspend", async () => {
	const requests = Array.from({ length: 10 }, (_item, n) => [
		"reserveSessions",
		plan,
		[`attempt-${n}`],
		"0.30",
	])
	const outcomes = await compete(requests)
	const tickets = outcomes.filter(Boolean).flat()
	expect(tickets).toHaveLength(3)
	expect(new Set(tickets).size).toBe(3)
	expect(ledger.status(plan).left).toBe("0.1")
})

test("settlement releases the reservation exactly once", () => {
	const [session] = reserve(plan, ["attempt"], "0.80")
	ledger.settle(session, "0.15")
	expect(ledger.start(session)).toBe(false)
	expect(() => {
		ledger.settle(session, "0")
	}).toThrow(/no open reservation/u)
	expect(ledger.status(plan)).toStrictEqual({
		budget: "1",
		settled: "0.15",
		reserved: "0",
		left: "0.85",
	})
	expect(ledger.reserveSessions(plan, ["attempt"], "0.85")).not.toBeNull()
})

test("admission never rounds a fractional dollar up or a charge down", () => {
	expect(ledger.reserveSessions(plan, ["first"], "0.991")).not.toBeNull()
	expect(ledger.reserveSessions(plan, ["second"], "0.01")).toBeNull()
	expect(ledger.status(plan).left).toBe("0.009")
	expect(
		ledger.reserveSessions(plan, ["a", "b"], "0.00450000000000000001"),
	).toBeNull()
	expect(ledger.reserveSessions(plan, ["a", "b"], "4.5e-3")).not.toBeNull()
	expect(ledger.status(plan).left).toBe("0")
})

test("negative or nonfinite money cannot change a balance or consume a launch", () => {
	const [session] = reserve(plan, ["first"], "0.6")
	const current = ledger
	const id = plan
	for (const amount of ["-1", "NaN", "Infinity"]) {
		expect(() => current.recordPlan({}, "yes", amount)).toThrow(
			"money must be finite and nonnegative",
		)
		expect(() => current.reserveSessions(id, ["invalid"], amount)).toThrow(
			"money must be finite and nonnegative",
		)
		expect(() => {
			current.settle(session, amount)
		}).toThrow("money must be finite and nonnegative")
	}
	expect(ledger.status(plan).left).toBe("0.4")
	expect(ledger.start(session)).toBe(true)
})

test("settlement records overage and blocks further spend", () => {
	const [session] = reserve(plan, ["first"], "1.00")
	ledger.settle(session, "1.01")
	expect(ledger.status(plan).left).toBe("-0.01")
	expect(ledger.reserveSessions(plan, ["second"], "0.00")).toBeNull()
})

test("incomplete registrations remain unclaimable and still protect disclosed panels", () => {
	using db = new Database(path)
	db.run(`
		INSERT INTO freezes VALUES ('old', 'widget', 'candidate');
		INSERT INTO batches VALUES ('old-tree', 'old', NULL);
		INSERT INTO panels VALUES ('old-tree', 'panel');`)
	expect(() => ledger.registration("old-tree", true)).toThrow(/experiment/u)
	expect(ledger.claim("old-tree", plan, "candidate")).not.toBeNull()
	const fresh = ledger.freeze("skills/widget", experiment)
	expect(() => {
		ledger.register("new-tree", fresh, design, "panel")
	}).toThrow(/already/u)
	expect(ledger.registration("new-tree", true)).toBeNull()
	ledger.register("new-tree", fresh, design, "independent")
	expect(ledger.registration("new-tree", false)?.holdout).toBe("independent")
})

test("a freeze binds the design and a single batch across processes", async () => {
	expect(() => ledger.freeze("skills/widget", { design: {} })).toThrow(
		/design/u,
	)
	expect(() => ledger.available("missing")).toThrow(/unknown freeze/u)
	const id = ledger.freeze("skills/widget", experiment)
	expect(ledger.available(id).experiment).toStrictEqual(experiment)
	expect(() => {
		ledger.register("wrong", id, { families: { target: 9 } }, "a")
	}).toThrow(/design/u)
	const batches = ["first", "second"]
	const outcomes = await compete(
		batches.map((digest) => ["register", digest, id, design, "a"]),
	)
	expect(outcomes.filter((result) => result === "already")).toHaveLength(1)
	const batch = batches[outcomes.indexOf(null)]
	if (!batch) throw new Error("Missing winning batch")
	expect(ledger.claim(batch, plan, "candidate")).toMatch(/freeze/u)
	expect(() => {
		ledger.register("third", id, design, "b")
	}).toThrow(/already/u)
	const second = ledger.freeze("skills/widget", experiment)
	expect(() => {
		ledger.register("reformatted", second, design, "a")
	}).toThrow(/already/u)
})

test("only a matching experiment and recorded plan can claim a batch", () => {
	expect(ledger.claim("batch", plan, freezeDigest)).toMatch(/not registered/u)
	const id = ledger.freeze("skills/widget", experiment)
	ledger.register("batch", id, design, "panel")
	expect(ledger.claim("batch", plan, "other")).toMatch(/freeze/u)
	expect(ledger.claim("batch", "missing", freezeDigest)).toMatch(/plan/u)
	expect(ledger.claim("batch", plan, freezeDigest)).toBeNull()
})

test("batch registration cannot be rebound and a claimed batch is inspection only", () => {
	const id = ledger.freeze("skills/widget", experiment)
	ledger.register("batch", id, design, "panel")
	const other = ledger.freeze("other", experiment)
	expect(() => {
		ledger.register("batch", other, design, "other")
	}).toThrow(/already/u)
	expect(ledger.claim("batch", plan, freezeDigest)).toBeNull()
	expect(ledger.claim("batch", plan, freezeDigest)).toMatch(/already/u)
	const second = ledger.recordPlan({}, "yes", "1")
	expect(ledger.claim("batch", second, freezeDigest)).toMatch(/already/u)
	expect(() => ledger.registration("batch", false)).toThrow(/already/u)
	expect(ledger.registration("batch", true)).toMatchObject({
		id,
		digest: freezeDigest,
		experiment,
		holdout: "panel",
	})
})
