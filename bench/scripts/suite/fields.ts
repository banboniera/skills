import { isAbsolute } from "node:path"

import { isRecord } from "@oh-my-pi/pi-utils/type-guards"

import { isCaseId } from "../core.ts"
import { SAMPLES } from "../stats.ts"

import type { JsonObject } from "../core.ts"

export const kinds = [...SAMPLES, "critical", "control", "stop", "proceed"]

export const text = (value: unknown): value is string =>
	typeof value === "string" && value.trim().length > 0

export const suitePath = (value: unknown): value is string =>
	text(value) &&
	!value.includes("\0") &&
	!isAbsolute(value) &&
	!value.split("/").includes("..")

export const positive = (value: unknown): value is number =>
	typeof value === "number" && Number.isFinite(value) && value > 0

export const rate = (value: unknown): value is number =>
	typeof value === "number" && value >= 0 && value <= 1

type Predicate = (value: unknown) => boolean

// Validate siblings after errors so authors can fix the suite in one pass.
export class Fields {
	public readonly errors: string[]
	public readonly data: JsonObject
	public readonly prefix: string
	public constructor(errors: string[], data: JsonObject, prefix = "") {
		this.errors = errors
		this.data = data
		this.prefix = prefix
	}

	public check(key: string, predicate: Predicate, expected: string): void {
		if (!predicate(this.data[key])) {
			this.errors.push(`${this.prefix}${key} must be ${expected}`)
		}
	}

	public optional(key: string, predicate: Predicate, expected: string): void {
		if (Object.hasOwn(this.data, key)) this.check(key, predicate, expected)
	}

	public texts(key: string): unknown[] {
		if (!Object.hasOwn(this.data, key)) return []
		const values = this.data[key]
		if (!Array.isArray(values)) {
			this.errors.push(`${this.prefix}${key} must be a list of strings`)
			return []
		}
		for (const [i, value] of values.entries()) {
			if (!text(value)) {
				this.errors.push(`${this.prefix}${key}[${i}] must be a nonempty string`)
			}
		}
		return values
	}

	public identity(ids: Set<string>): void {
		const { id, author } = this.data
		if (isCaseId(id)) {
			if (ids.has(id)) {
				this.errors.push(
					`${this.prefix}id is a duplicate: ${JSON.stringify(id)}`,
				)
			}
			ids.add(id)
		} else {
			this.errors.push(`${this.prefix}id must be a nonempty path component`)
		}
		if (!(
			"source" in this.data ||
			"origin" in this.data ||
			"author" in this.data
		)) {
			return
		}
		this.check(
			"source",
			(source) => source === "local" || source === "external",
			"local or external",
		)
		this.check("origin", text, "a nonempty string")
		if (!isRecord(author)) {
			this.errors.push(
				`${this.prefix}author must be an object with agent and model`,
			)
			return
		}
		const fields = new Fields(this.errors, author, `${this.prefix}author.`)
		for (const key of ["agent", "model"]) {
			fields.check(key, text, "a nonempty string")
		}
	}
}

export const objects = function* (
	errors: string[],
	value: unknown,
	label: string,
): Generator<[string, JsonObject]> {
	if (!Array.isArray(value)) {
		errors.push(`${label} must be a list`)
		return
	}
	for (const [index, item] of value.entries()) {
		const prefix = `${label}[${index}]`
		if (isRecord(item)) yield [prefix, item]
		else errors.push(`${prefix} must be an object`)
	}
}

export const rejectUnknown = (
	errors: string[],
	values: Iterable<string>,
	known: ReadonlySet<string>,
	message: string,
): void => {
	const extra = [...values].filter((value) => !known.has(value))
	if (extra.length === 0) return
	extra.sort()
	errors.push(`${message} ${JSON.stringify(extra)}`)
}

export const names = (
	errors: string[],
	values: Iterable<unknown>,
	label: string,
): Set<string> => {
	const unique = new Set<string>()
	for (const name of values) {
		if (!text(name)) continue
		if (unique.has(name)) {
			errors.push(`${label}: duplicate ${JSON.stringify(name)}`)
		}
		unique.add(name)
	}
	return unique
}
