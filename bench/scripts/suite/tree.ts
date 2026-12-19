import {
	closeSync,
	constants,
	fstatSync,
	lstatSync,
	openSync,
	readdirSync,
	readlinkSync,
	readSync,
} from "node:fs"
import { basename, dirname, join, resolve } from "node:path"

const modeBytes = 4
const chunkSize = 65_536

/** Hash relative names, modes and contents. The pruning predicate receives absolute child paths. */
export const treeDigest = (
	root: string,
	skip?: (path: string) => boolean,
): string => {
	const digest = new Bun.CryptoHasher("sha256")
	const mode = Buffer.allocUnsafe(modeBytes)
	const decoder = new TextDecoder("utf-8", { fatal: true, ignoreBOM: true })
	let buffer: Buffer | undefined
	const visit = (path: string, relative: string): void => {
		const stat = lstatSync(path)
		mode.writeUInt32BE(stat.mode)
		digest.update(relative).update("\0").update(mode)
		if (stat.isSymbolicLink()) {
			digest.update(readlinkSync(path, { encoding: "buffer" })).update("\0")
		} else if (stat.isDirectory()) {
			const names = readdirSync(path, { encoding: "buffer" })
			names.sort((a, b) => Buffer.compare(a, b))
			for (const name of names) {
				const child = decoder.decode(name)
				const full = join(path, child)
				if (!skip?.(full)) visit(full, join(relative, child))
			}
		} else if (stat.isFile()) {
			const fd = openSync(
				path,
				constants.O_RDONLY | constants.O_NOFOLLOW | constants.O_NONBLOCK,
			)
			try {
				if (!fstatSync(fd).isFile()) {
					throw new Error(`cannot fingerprint special file ${path}`)
				}
				const file = new Bun.CryptoHasher("sha256")
				buffer ??= Buffer.allocUnsafe(chunkSize)
				for (;;) {
					const n = readSync(fd, buffer, 0, buffer.length, null)
					if (!n) break
					file.update(buffer.subarray(0, n))
				}
				digest.update(file.digest())
			} finally {
				closeSync(fd)
			}
		} else throw new Error(`cannot fingerprint special file ${path}`)
	}
	visit(resolve(root), ".")
	return digest.digest("hex")
}

// Development snapshots and their digests must omit exactly the same directories.
export const isHoldoutPath = (root: string, path: string): boolean =>
	basename(path).startsWith("confirm-") && dirname(path) === root

export const developmentDigest = (root: string): string => {
	const base = resolve(root)
	return treeDigest(
		base,
		(path) => isHoldoutPath(base, path) && lstatSync(path).isDirectory(),
	)
}
