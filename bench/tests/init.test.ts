import { afterEach, beforeEach, expect, test } from "bun:test"
import {
	chmodSync,
	existsSync,
	mkdirSync,
	mkdtempSync,
	readdirSync,
	readFileSync,
	realpathSync,
	rmSync,
	statSync,
	symlinkSync,
	writeFileSync,
} from "node:fs"
import { tmpdir } from "node:os"
import { dirname, join } from "node:path"
import process from "node:process"
import { fileURLToPath } from "node:url"

const script = fileURLToPath(new URL("../scripts/init.ts", import.meta.url))
let root: string
let cwd: string
let store: string
let ignore: string
let env: Record<string, string | undefined>

beforeEach(() => {
	const temp = mkdtempSync(join(tmpdir(), "bench-init-"))
	root = realpathSync(temp)
	cwd = join(root, "nested")
	store = join(root, ".bench")
	ignore = join(store, ".gitignore")
	mkdirSync(cwd)
	env = {
		HOME: root,
		PATH: process.env.PATH,
		GIT_CONFIG_NOSYSTEM: "1",
		GIT_CEILING_DIRECTORIES: dirname(root),
	}
})

afterEach(() => {
	rmSync(root, { force: true, recursive: true })
})

const git = (...args: string[]): string => {
	const result = Bun.spawnSync(["git", ...args], { cwd: root, env })
	if (!result.success) throw new Error(result.stderr.toString())
	return result.stdout.toString()
}

const initialize = (): {
	status: number | null
	output: string
	error: string
} => {
	const result = Bun.spawnSync(
		[process.execPath, "--no-install", "--no-env-file", script],
		{ cwd, env },
	)
	return {
		status: result.exitCode,
		output: result.stdout.toString().trim(),
		error: result.stderr.toString(),
	}
}

test("initializes reusable private storage at the worktree root from a nested directory", () => {
	git("init", "-q", "--template=")
	expect(initialize()).toStrictEqual({ status: 0, output: store, error: "" })
	expect(statSync(store).mode & 0o777).toBe(0o700)
	expect(readFileSync(ignore, "utf8")).toBe("*\n")
	const existing = "# existing\n*\n# private\n\n"
	writeFileSync(ignore, existing)
	const saved = join(store, "run")
	writeFileSync(saved, "private")
	expect(initialize().status).toBe(0)
	expect(readFileSync(saved, "utf8")).toBe("private")
	expect(readFileSync(ignore, "utf8")).toBe(existing)
	expect(git("status", "--porcelain")).toBe("")
	expect(existsSync(join(root, ".git/info/exclude"))).toBe(false)
})

test("leaves non-Git directories untouched", () => {
	const result = initialize()
	expect(result.status).not.toBe(0)
	expect(result.error).toContain("No Git worktree")
	expect(readdirSync(cwd)).toStrictEqual([])
	expect(existsSync(store)).toBe(false)
})

test("refuses incomplete ignore rules or tracked private data without rewriting files", () => {
	git("init", "-q", "--template=")
	mkdirSync(store, { mode: 0o700 })
	for (const rules of ["*.log\n", "*\n!results\n# ignore\n"]) {
		writeFileSync(ignore, rules)
		const invalid = initialize()
		expect(invalid.status).not.toBe(0)
		expect(invalid.error).toContain("all-files rule")
		expect(readFileSync(ignore, "utf8")).toBe(rules)
	}
	writeFileSync(ignore, "*\n")
	git("add", "-f", ".bench/.gitignore")
	const result = initialize()
	expect(result.status).not.toBe(0)
	expect(result.error).toContain("tracked files")
})

test("refuses symlinked storage before writing an ignore file", () => {
	git("init", "-q", "--template=")
	symlinkSync(cwd, store, "dir")
	const result = initialize()
	expect(result.status).not.toBe(0)
	expect(result.error).toContain("symlinked")
	expect(existsSync(join(cwd, ".gitignore"))).toBe(false)
})

test("refuses shared storage and dangling ignore symlinks", () => {
	git("init", "-q", "--template=")
	mkdirSync(store)
	chmodSync(store, 0o750)
	const result = initialize()
	expect(result.status).not.toBe(0)
	expect(result.error).toContain("Restrict permissions")
	expect(existsSync(ignore)).toBe(false)
	chmodSync(store, 0o700)
	const target = join(cwd, "other")
	symlinkSync(target, ignore)
	const linked = initialize()
	expect(linked.status).not.toBe(0)
	expect(linked.error).toContain("symlinked")
	expect(existsSync(target)).toBe(false)
})
