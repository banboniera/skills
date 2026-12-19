import { existsSync, readdirSync, readFileSync, realpathSync } from "node:fs"
import { homedir } from "node:os"
import { basename, dirname, extname, join, relative, resolve } from "node:path"
import process from "node:process"

import { capture, code, Document } from "./document.ts"
import {
	ancestors,
	bareFile,
	contextNames,
	expandHome,
	isDir,
	isFile,
	pathToken,
	within,
} from "./paths.ts"

const importDepth = 5
const contextImport = /(?:^|[ \t])@(?<token>[^\s`]+)/gu

// Only the simple block and inline list spellings, not effective configuration.
const extraContext = (config: string): string[] => {
	if (!isFile(config)) return []
	const text = readFileSync(config, "utf8").replaceAll(/\r\n?/gu, "\n")
	const block =
		/^contextFiles:[^\n]*\n(?<block>(?:[ \t]+[^\n]*\n?|\n)*)/mu.exec(text)
			?.groups?.block
	if (!block) return []
	const extra =
		/^(?<indent>[ \t]+)extra:[ \t]*(?:\[(?<inline>[^\n]*?)\])?[^\n]*\n?/mu.exec(
			block,
		)
	if (!extra) return []
	const indent = capture(extra, "indent")
	const values =
		extra.groups?.inline?.split(",") ??
		Array.from(
			block
				.slice(extra.index + extra[0].length)
				.matchAll(
					new RegExp(`^${indent}[ \\t]*-[ \\t]+(?<item>[^\\n#]+)`, "gmu"),
				),
			(match) => capture(match, "item"),
		)
	return values
		.map((value) => value.replaceAll(/^[ \t'"]+|[ \t'"]+$/gu, ""))
		.filter((name) => !contextNames.has(name) && bareFile.test(name))
}

// Resolve the nearest existing parent so a symlink can't make a missing
// @ import in another workspace look local.
const importPath = (path: string): string => {
	let parent = path
	while (!existsSync(parent) && parent !== dirname(parent)) {
		parent = dirname(parent)
	}
	return join(realpathSync(parent), relative(parent, path))
}

const looksLikeImport = (token: string, target: string): boolean => {
	const name = token.replace(/^(?:~\/)?\/*/u, "")
	return (
		pathToken.test(name) &&
		(/^(?:\.{1,2}|~)?\//u.test(token) ||
			bareFile.test(basename(name)) ||
			(name.includes("/") &&
				(extname(target) !== "" || isDir(dirname(target)))))
	)
}

export class Workspace {
	public readonly root: string
	public readonly cwd: string
	public readonly home = homedir()
	public readonly agent: string
	public readonly profile: string
	public readonly bench: string
	public readonly boundary: string
	public readonly parents: string[]
	public readonly native: string | undefined
	public readonly always = new Set<string>()
	public readonly missingImports = new Map<string, Map<number, Set<string>>>()

	private readonly docs = new Map<string, Document>()

	public constructor(cwd: string) {
		const { PI_CODING_AGENT_DIR: configured } = process.env
		this.agent = configured
			? expandHome(configured)
			: join(this.home, ".omp/agent")
		this.cwd = cwd
		this.root =
			ancestors(cwd).find((dir) => existsSync(join(dir, ".git"))) ?? cwd
		this.profile = join(this.root, "omp")
		this.bench = join(this.root, "bench/references")
		this.boundary = within(this.root, this.home) ? this.home : this.root
		this.parents = ancestors(cwd, this.root)
		this.native = this.parents
			.map((dir) => join(dir, ".omp"))
			.find((dir) => isDir(dir) && readdirSync(dir).length > 0)
		this.context()
	}

	public doc(path: string): Document {
		let doc = this.docs.get(path)
		if (!doc) {
			doc = new Document(path)
			this.docs.set(path, doc)
		}
		return doc
	}

	public display(path: string): string {
		return within(path, this.root) ? relative(this.root, path) : path
	}

	public nonempty(path: string): boolean {
		return isFile(path) && this.doc(path).lines.some((line) => line.trim())
	}

	private context(): void {
		if (this.native) {
			const sticky = join(this.native, "RULES.md")
			if (this.nonempty(sticky)) this.always.add(sticky)
		}
		const extra = this.native
			? extraContext(join(this.native, "config.yml"))
			: []
		const underGit = existsSync(join(this.root, ".git"))
		const context = new Set<string>()
		for (const dir of ancestors(this.cwd, this.boundary)) {
			if (underGit && dir === this.home && dir !== this.root) continue
			const choices: string[] = []
			if (this.native && dirname(this.native) === dir) {
				choices.push(join(this.native, "AGENTS.md"))
			}
			if (dir === this.cwd) choices.push(join(dir, ".claude/CLAUDE.md"))
			if (this.parents.includes(dir)) {
				choices.push(
					join(dir, ".agent/AGENTS.md"),
					join(dir, ".agents/AGENTS.md"),
				)
			}
			const conventional = !basename(dir).startsWith(".") || dir === this.root
			if (conventional) {
				choices.push(join(dir, "AGENTS.md"), join(dir, "CLAUDE.md"))
			}
			const chosen = choices.find((path) => this.nonempty(path))
			if (chosen) context.add(chosen)
			if (conventional) {
				for (const name of extra) {
					const path = join(dir, name)
					if (this.nonempty(path)) context.add(path)
				}
			}
		}
		const seen = new Map<string, number>()
		for (const path of context) {
			this.always.add(path)
			this.imports(path, seen, importDepth)
		}
	}

	private imports(
		path: string,
		seen: Map<string, number>,
		remaining: number,
	): void {
		if (remaining <= (seen.get(path) ?? 0)) return
		seen.set(path, remaining)
		for (const [number, line] of this.doc(path).prose()) {
			if (!line.includes("@")) continue
			for (const match of line.replace(code, "`").matchAll(contextImport)) {
				const token = capture(match, "token").replace(/[.,;:!?)\]}"']+$/u, "")
				if (!token || token === "~" || token.includes("\0")) continue
				const target = importPath(resolve(dirname(path), expandHome(token)))
				if (!within(target, this.boundary)) continue
				if (isFile(target)) {
					if (!this.nonempty(target)) continue
					this.always.add(target)
					this.imports(target, seen, remaining - 1)
				} else if (looksLikeImport(token, target)) {
					const lines =
						this.missingImports.get(path) ?? new Map<number, Set<string>>()
					const tokens = lines.get(number) ?? new Set<string>()
					tokens.add(token)
					lines.set(number, tokens)
					this.missingImports.set(path, lines)
				}
			}
		}
	}
}
