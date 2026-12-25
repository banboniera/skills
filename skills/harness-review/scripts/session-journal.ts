import { closeSync, openSync, readSync } from "node:fs"

export type Fields = Record<string, unknown>
export type Row = Fields & { type: string }
export type Counts = Record<string, number>
export type Coverage = {
	transcripts: number
	workers: number
	live_skipped: number
	excluded: number
	copies_skipped: number
	gaps: Counts
	lineage?: Counts
}
export type Scope = {
	project: string
	sessions: string
	exclude: RegExp[]
	since: bigint
	until: bigint
}
export type Source = {
	path: string
	family: string
	shared: boolean
	worker?: string
}

export const increment = (counts: Counts, key: string, count = 1): void => {
	counts[key] = (counts[key] ?? 0) + count
}

export const isObject = (value: unknown): value is Fields =>
	typeof value === "object" && value !== null && !Array.isArray(value)

export const compare = (a: string, b: string): number => {
	if (a === b) return 0
	return a < b ? -1 : 1
}

// Tool and model identifiers may include constructor or __proto__.
export const dictionary = <T>(): Record<string, T> => {
	const entries: Record<string, T> = {}
	Object.setPrototypeOf(entries, null)
	return entries
}
const sourceIdLength = 12
const newline = 10
export const sourceId = (path: string): string =>
	Bun.SHA256.hash(path, "hex").slice(0, sourceIdLength)

class CorruptArchiveError extends Error {
	public override readonly name = "CorruptArchiveError"
}

export const journalError = (error: unknown): boolean =>
	error instanceof CorruptArchiveError ||
	(Error.isError(error) &&
		"code" in error &&
		typeof error.code === "string" &&
		/^E[A-Z]+$/u.test(error.code))

const decoder = new TextDecoder("utf-8", { fatal: true })
const isRow = (value: unknown): value is Row =>
	isObject(value) && typeof value.type === "string"
export const decode = (raw: Uint8Array): Row | undefined => {
	try {
		const value: unknown = JSON.parse(decoder.decode(raw))
		if (isRow(value)) return value
	} catch (error) {
		if (!(
			error instanceof SyntaxError ||
			error instanceof TypeError ||
			error instanceof RangeError
		)) {
			throw error
		}
	}
	return undefined
}

const chunkSize = 65_536
const plainChunks = function* (path: string): Generator<Buffer> {
	const fd = openSync(path, "r")
	try {
		for (;;) {
			const buffer = Buffer.allocUnsafe(chunkSize)
			const n = readSync(fd, buffer, 0, buffer.length, null)
			if (!n) return
			yield buffer.subarray(0, n)
		}
	} finally {
		closeSync(fd)
	}
}

// Yield original line terminators: worker entry identities hash the raw bytes.
export const lines = async function* (
	path: string,
): AsyncGenerator<Buffer, void> {
	const gzip = path.endsWith(".gz")
	const chunks = gzip
		? Bun.file(path).stream().pipeThrough(new DecompressionStream("gzip"))
		: plainChunks(path)
	const fragments: Buffer[] = []
	try {
		for await (const chunk of chunks) {
			const bytes = Buffer.isBuffer(chunk)
				? chunk
				: Buffer.from(chunk.buffer, chunk.byteOffset, chunk.byteLength)
			let start = 0
			for (
				let end = bytes.indexOf(newline);
				end !== -1;
				end = bytes.indexOf(newline, start)
			) {
				const part = bytes.subarray(start, end + 1)
				if (fragments.length > 0) {
					fragments.push(part)
					yield Buffer.concat(fragments)
					fragments.length = 0
				} else yield part
				start = end + 1
			}
			if (start < bytes.length) fragments.push(bytes.subarray(start))
		}
		if (fragments.length > 0) yield Buffer.concat(fragments)
	} catch (error) {
		// DecompressionStream reports corrupt data as a TypeError without a code.
		if (gzip && error instanceof TypeError) {
			throw new CorruptArchiveError("corrupt gzip journal", { cause: error })
		}
		throw error
	}
}
