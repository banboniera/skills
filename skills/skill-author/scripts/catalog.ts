import { basename, dirname, extname, join } from "node:path"

import {
	ancestors,
	children,
	contextNames,
	isFile,
	projectFiles,
	providers,
	within,
} from "./paths.ts"

import type { Workspace } from "./workspace.ts"

const providerDirs = new Set(["rules", "commands", "agents", "extensions"])
const nativeFiles = new Set(["RULES.md", "WATCHDOG.md", "SYSTEM.md"])

const namespaceFor = (base: string): string => {
	const dir = basename(base)
	if (dir === ".omp") return "native"
	if (dir === ".agent") return "agents"
	const namespace = dir
		.replace(/^\./u, "")
		.replaceAll(/[^\p{L}\p{N}_-]+/gu, "-")
		.replaceAll(/^-+|-+$/gu, "")
	return namespace || "omp-plugins"
}

export class Catalog {
	public readonly workspace: Workspace
	public readonly guidance = new Set<string>()
	public readonly bundles = new Map<string, string>()
	public readonly misplaced = new Set<string>()
	public readonly filenames = new Set<string>()
	public readonly rules = new Map<string, string>()
	public readonly skills = new Map<string, string>()

	public constructor(workspace: Workspace) {
		this.workspace = workspace
		this.ruleCatalog()
		this.skillCatalog()
		this.catalog()
	}

	private enabled(path: string): boolean {
		return (
			this.workspace.nonempty(path) &&
			this.workspace.doc(path).field("enabled").toLowerCase() !== "false"
		)
	}

	private ruleCatalog(): void {
		const roots = [
			this.workspace.native ?? join(this.workspace.cwd, ".omp"),
			this.workspace.profile,
			this.workspace.agent,
			...this.workspace.parents.flatMap((dir) => [
				join(dir, ".agent"),
				join(dir, ".agents"),
			]),
			join(this.workspace.home, ".agent"),
			join(this.workspace.home, ".agents"),
			this.workspace.root,
		]
		for (const base of roots) {
			const local = within(base, this.workspace.root)
			for (const path of children(join(base, "rules"))) {
				if (!/\.mdc?$/u.test(extname(path)) || !this.enabled(path)) continue
				const name = basename(path, extname(path))
				if (local) this.guidance.add(path)
				if (this.rules.has(name)) continue
				if (
					local &&
					base !== this.workspace.root &&
					base !== this.workspace.profile &&
					this.workspace.doc(path).sticky()
				) {
					this.workspace.always.add(path)
				}
				this.rules.set(name, path)
			}
		}
		for (const base of [this.workspace.profile, this.workspace.agent]) {
			const path = join(base, "RULES.md")
			if (this.workspace.nonempty(path) && !this.rules.has("RULES")) {
				this.rules.set("RULES", path)
			}
		}
		for (const path of this.workspace.always) {
			if (basename(path) === "RULES.md" && !this.rules.has("RULES@project")) {
				this.rules.set("RULES@project", path)
			}
		}
	}

	private strictRoots(): string[] {
		// The checkout's own skills/ is a custom source. Plugin directory names
		// approximate identities for collision aliases.
		const plugins = children(
			join(this.workspace.home, ".omp/plugins/node_modules"),
		)
		return [
			this.workspace.root,
			this.workspace.native ?? join(this.workspace.cwd, ".omp"),
			this.workspace.profile,
			this.workspace.agent,
			...plugins,
			...plugins
				.filter((path) => basename(path).startsWith("@"))
				.flatMap((path) => children(path)),
		]
	}
	private skillCatalog(): void {
		const strict = this.strictRoots()
		const roots = [
			...strict,
			join(this.workspace.cwd, ".claude"),
			join(this.workspace.cwd, ".agent"),
			join(this.workspace.cwd, ".agents"),
			join(this.workspace.home, ".agent"),
			join(this.workspace.home, ".agents"),
			join(this.workspace.cwd, ".codex"),
			join(this.workspace.cwd, ".opencode"),
		]
		const variants = new Map<string, string[][]>()
		for (const [index, base] of roots.entries()) {
			for (const dir of children(join(base, "skills"))) {
				const path = join(dir, "SKILL.md")
				if (!this.enabled(path)) continue
				if (
					base === this.workspace.root ||
					base === this.workspace.profile ||
					dirname(base) === this.workspace.cwd
				) {
					this.addSkill(path)
				}
				const doc = this.workspace.doc(path)
				if (index < strict.length && !doc.description()) continue
				const name = doc.name() || basename(dir)
				if (/[\\/]/u.test(name)) continue
				const copies = variants.get(name) ?? []
				if (
					copies.some(
						(lines) =>
							lines.length === doc.lines.length &&
							lines.every((line, i) => line === doc.lines[i]),
					)
				) {
					continue
				}
				copies.push(doc.lines)
				variants.set(name, copies)
				this.skills.set(this.skillKey(base, name), path)
			}
		}
	}

	private skillKey(base: string, name: string): string {
		if (!this.skills.has(name)) return name

		const alias = `${namespaceFor(base)}/${name}`
		let key = alias
		let index = 2
		while (this.skills.has(key)) key = `${alias}~${index++}`
		return key
	}

	private addSkill(path: string): void {
		for (const doc of projectFiles(dirname(path))) {
			if (extname(doc) !== ".md" || !isFile(doc)) continue
			this.guidance.add(doc)
			this.bundles.set(doc, path)
		}
	}

	private localSkill(path: string): void {
		if (this.bundles.has(path) || !isFile(path)) return
		for (const dir of ancestors(dirname(path), this.workspace.root)) {
			if (dir === this.workspace.root) return
			const base = dirname(dir)
			if (
				basename(dir) !== "skills" ||
				(base !== this.workspace.root &&
					base !== this.workspace.profile &&
					!providers.includes(basename(base)))
			) {
				continue
			}
			if (this.workspace.doc(path).field("enabled").toLowerCase() !== "false") {
				if (dir === dirname(dirname(path))) this.addSkill(path)
				else this.misplaced.add(path)
			}
			return
		}
	}

	private catalog(): void {
		for (const path of projectFiles(this.workspace.root)) {
			const name = basename(path)
			this.filenames.add(name)
			if (!/\.mdc?$/u.test(name)) continue
			if (name === "SKILL.md") this.localSkill(path)
			const parent = dirname(path)
			const base = dirname(parent)
			if (
				(contextNames.has(name) ||
					(providerDirs.has(basename(parent)) &&
						(providers.includes(basename(base)) ||
							base === this.workspace.profile)) ||
					((basename(parent) === ".omp" || parent === this.workspace.profile) &&
						nativeFiles.has(name)) ||
					(parent === this.workspace.bench && extname(path) === ".md")) &&
				isFile(path)
			) {
				this.guidance.add(path)
			}
		}
		for (const path of this.workspace.always) this.guidance.add(path)
	}
}
