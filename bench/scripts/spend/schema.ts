import { Database } from "bun:sqlite"
import { lstatSync, mkdirSync } from "node:fs"
import { dirname } from "node:path"

const privateDirectory = 0o700
const sharedPermissions = 0o077
const schema = `
CREATE TABLE IF NOT EXISTS plans (
    id TEXT PRIMARY KEY,
    fields TEXT NOT NULL,
    answer TEXT NOT NULL,
    budget TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS sessions (
    id INTEGER PRIMARY KEY,
    plan_id TEXT NOT NULL REFERENCES plans(id),
    key TEXT NOT NULL,
    amount TEXT NOT NULL,
    cost TEXT
);
CREATE INDEX IF NOT EXISTS sessions_plan ON sessions(plan_id);
CREATE TABLE IF NOT EXISTS pending_launch (
    ticket INTEGER PRIMARY KEY REFERENCES sessions(id)
);
CREATE TABLE IF NOT EXISTS freezes (
    id TEXT PRIMARY KEY,
    target TEXT NOT NULL,
    digest TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS experiments (
    freeze_id TEXT PRIMARY KEY REFERENCES freezes(id),
    fields TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS batches (
    digest TEXT PRIMARY KEY,
    freeze_id TEXT NOT NULL REFERENCES freezes(id),
    plan_id TEXT REFERENCES plans(id)
);
CREATE TABLE IF NOT EXISTS panels (
    batch_digest TEXT PRIMARY KEY REFERENCES batches(digest),
    holdout TEXT NOT NULL UNIQUE
);`

export const openLedger = (path: string): Database => {
	const directory = dirname(path)
	mkdirSync(directory, { mode: privateDirectory, recursive: true })
	const parent = lstatSync(directory)
	if (!parent.isDirectory() || parent.mode & sharedPermissions) {
		throw new Error(`Expected private ledger directory at ${directory}`)
	}
	const file = lstatSync(path, { throwIfNoEntry: false })
	if (file && !file.isFile()) {
		throw new Error(`Expected regular ledger file at ${path}`)
	}
	const db = new Database(path, { create: true, strict: true })
	try {
		db.run(`PRAGMA busy_timeout = 5000; PRAGMA foreign_keys = ON; ${schema}`)
	} catch (error) {
		db.close()
		throw error
	}
	return db
}
