import { homedir } from "node:os"
import { join } from "node:path"
import process from "node:process"

import { isRecord } from "@oh-my-pi/pi-utils/type-guards"

import { fingerprint, finite } from "../core.ts"
import { Freeze } from "./freeze.ts"
import { Money } from "./money.ts"
import { openLedger } from "./schema.ts"

import type { JsonObject } from "../core.ts"
import type { Database } from "bun:sqlite"

export { Freeze } from "./freeze.ts"
const idBytes = 6
type Balance = { budget: Money; settled: Money; reserved: Money; left: Money }
type Charge = {
	budget: string
	amount: string | null
	cost: string | null
}

type Registration = {
	id: string
	digest: string
	fields: string | null
	holdout: string | null
	plan_id: string | null
}

const defaultPath = (): string => {
	const state = process.env.XDG_STATE_HOME || join(homedir(), ".local/state")
	return join(state, "omp-trials/ledger.db")
}

export class Ledger {
	public readonly path: string
	private readonly db: Database
	public constructor(path = defaultPath()) {
		this.path = path
		this.db = openLedger(path)
	}

	public close(): void {
		this.db.close()
	}

	public recordPlan(
		fields: JsonObject,
		answer: string,
		budget: string,
	): string {
		Money.parse(budget)
		const plan = crypto.getRandomValues(new Uint8Array(idBytes)).toHex()
		this.db
			.query(
				"INSERT INTO plans (id, fields, answer, budget) VALUES (?, ?, ?, ?)",
			)
			.run(plan, JSON.stringify(fields, finite), answer, budget)
		return plan
	}

	public status(plan: string): JsonObject {
		const { budget, settled, reserved, left } = this.balance(plan)
		return {
			budget: budget.toString(),
			settled: settled.toString(),
			reserved: reserved.toString(),
			left: left.toString(),
		}
	}

	public reserveSessions(
		plan: string,
		keys: string[],
		cap: string,
	): number[] | null {
		const amount = Money.parse(cap)
		const total = amount.mul(Money.parse(keys.length))
		return this.write(() => {
			if (total.compare(this.balance(plan).left) > 0) return null
			const reserve = this.db.query(
				"INSERT INTO sessions (plan_id, key, amount) VALUES (?, ?, ?)",
			)
			const pending = this.db.query(
				"INSERT INTO pending_launch (ticket) VALUES (?)",
			)
			return keys.map((key) => {
				const ticket = Number(reserve.run(plan, key, cap).lastInsertRowid)
				pending.run(ticket)
				return ticket
			})
		})
	}

	public start(ticket: number): boolean {
		return (
			this.db.query("DELETE FROM pending_launch WHERE ticket = ?").run(ticket)
				.changes > 0
		)
	}

	public recover(plan: string): number {
		// Only pending markers prove a session could not have incurred costs.
		return this.write(() => {
			this.balance(plan)
			const { changes } = this.db
				.query(
					`
				UPDATE sessions SET cost = '0' WHERE plan_id = ?
				AND cost IS NULL AND id IN (SELECT ticket FROM pending_launch)`,
				)
				.run(plan)
			this.db
				.query(
					`
				DELETE FROM pending_launch WHERE ticket IN
				(SELECT id FROM sessions WHERE plan_id = ?)`,
				)
				.run(plan)
			return changes
		})
	}

	public settle(ticket: number, cost: string): void {
		Money.parse(cost)
		this.write(() => {
			const { changes } = this.db
				.query("UPDATE sessions SET cost = ? WHERE id = ? AND cost IS NULL")
				.run(cost, ticket)
			if (!changes) throw new Error(`no open reservation for session ${ticket}`)
			this.start(ticket)
		})
	}

	public freeze(target: string, experiment: JsonObject): string {
		const { design } = experiment
		if (!isRecord(design) || Object.keys(design).length === 0) {
			throw new Error("new freezes require an experiment design")
		}
		const id = crypto.getRandomValues(new Uint8Array(idBytes)).toHex()
		const digest = fingerprint(experiment)
		const fields = JSON.stringify(experiment, finite)
		this.write(() => {
			this.db
				.query("INSERT INTO freezes (id, target, digest) VALUES (?, ?, ?)")
				.run(id, target, digest)
			this.db
				.query("INSERT INTO experiments (freeze_id, fields) VALUES (?, ?)")
				.run(id, fields)
		})
		return id
	}

	// Check eligibility before the caller opens any holdout files.
	public available(id: string): Freeze {
		const row = this.db
			.query<{ digest: string; fields: string; registered: number }, [string]>(
				`
			SELECT freezes.digest, fields,
			       EXISTS(SELECT 1 FROM batches WHERE freeze_id = freezes.id) AS registered
			FROM freezes JOIN experiments ON experiments.freeze_id = freezes.id
			WHERE freezes.id = ?`,
			)
			.get(id)
		if (!row) throw new Error(`unknown freeze ${id}`)
		if (row.registered) {
			throw new Error(`freeze ${id} already registered; use a fresh freeze`)
		}
		return Freeze.fromFields(id, row.digest, row.fields)
	}

	public register(
		digest: string,
		id: string,
		design: JsonObject,
		holdout: string,
	): void {
		this.write(() => {
			this.available(id).checkDesign(design)
			const batch = this.db
				.query(
					`
				INSERT INTO batches (digest, freeze_id) VALUES (?, ?)
				ON CONFLICT(digest) DO NOTHING`,
				)
				.run(digest, id)
			if (!batch.changes) {
				throw new Error(`confirmation batch ${digest} is already registered`)
			}
			const panel = this.db
				.query(
					`
				INSERT INTO panels (batch_digest, holdout) VALUES (?, ?)
				ON CONFLICT(holdout) DO NOTHING`,
				)
				.run(digest, holdout)
			if (!panel.changes) {
				throw new Error("confirmation cases are already registered")
			}
		})
	}

	public registration(digest: string, inspect: boolean): Freeze | null {
		const row = this.db
			.query<Registration, [string]>(
				`
			SELECT freezes.id, freezes.digest, experiments.fields,
			       panels.holdout, batches.plan_id FROM batches
			JOIN freezes ON batches.freeze_id = freezes.id
			LEFT JOIN experiments ON experiments.freeze_id = freezes.id
			LEFT JOIN panels ON panels.batch_digest = batches.digest
			WHERE batches.digest = ?`,
			)
			.get(digest)
		if (!row) return null
		if (row.fields === null || row.holdout === null) {
			throw new Error(
				"confirmation registration requires a full experiment and panel",
			)
		}
		if (row.plan_id !== null && !inspect) {
			throw new Error("confirmation batch has already been claimed")
		}
		return Freeze.fromFields(row.id, row.digest, row.fields, row.holdout)
	}

	public claim(
		digest: string,
		plan: string,
		freezeDigest: string,
	): string | null {
		return this.write(() => {
			const row = this.db
				.query<Pick<Registration, "plan_id" | "digest">, [string]>(
					`
				SELECT batches.plan_id, freezes.digest FROM batches
				JOIN freezes ON batches.freeze_id = freezes.id
				JOIN experiments ON experiments.freeze_id = freezes.id
				JOIN panels ON panels.batch_digest = batches.digest
				WHERE batches.digest = ?`,
				)
				.get(digest)
			if (!row) return "confirmation batch is not registered"
			if (row.plan_id !== null) {
				return "confirmation batch has already been claimed"
			}
			if (row.digest !== freezeDigest) {
				return "confirmation candidate or experiment does not match the freeze"
			}
			if (
				this.db.query("SELECT id FROM plans WHERE id = ?").get(plan) === null
			) {
				return "confirmation plan is not recorded"
			}
			this.db
				.query("UPDATE batches SET plan_id = ? WHERE digest = ?")
				.run(plan, digest)
			return null
		})
	}
	// Acquire the write lock before reading any state used to decide a write.
	private write<T>(operation: () => T): T {
		return this.db.transaction(operation).immediate()
	}

	private balance(plan: string): Balance {
		const rows = this.db.query<Charge, [string]>(`
			SELECT plans.budget, sessions.amount, sessions.cost
			FROM plans LEFT JOIN sessions ON sessions.plan_id = plans.id
			WHERE plans.id = ?`)
		let budget: Money | undefined
		let settled = Money.zero
		let reserved = Money.zero
		// Never round a charge or a reservation through SQLite REAL or JS numbers.
		for (const row of rows.iterate(plan)) {
			budget ??= Money.parse(row.budget)
			if (row.cost !== null) settled = settled.add(Money.parse(row.cost))
			else if (row.amount !== null) {
				reserved = reserved.add(Money.parse(row.amount))
			}
		}
		if (!budget) throw new Error(`unknown plan ${plan}`)
		return {
			budget,
			settled,
			reserved,
			left: budget.sub(settled).sub(reserved),
		}
	}
}
