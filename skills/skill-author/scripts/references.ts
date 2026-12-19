import { existsSync, realpathSync } from "node:fs"
import { basename, dirname, extname, isAbsolute, join, sep } from "node:path"
import { unescape as unquote } from "node:querystring"

import { capture, code, slug } from "./document.ts"
import {
	bareFile,
	isDir,
	isFile,
	partition,
	pathToken,
	within,
} from "./paths.ts"

import type { Catalog } from "./catalog.ts"
import type { Workspace } from "./workspace.ts"

const markdown = new Set([".md", ".mdc", ".markdown"])
const link = /\]\(\s*<?(?<target>[^\s<>()]+)>?(?:\s+"[^"]*")?\s*\)/gu
const linkDef = /^\s*\[[^\]]+\]:\s*<?(?<target>[^\s<>]+)/u
const uri =
	/\b(?<kind>rule|skill):\/\/(?<token>[\p{L}\p{N}_@~-][\p{L}\p{N}_.@~%/-]*(?:#[\p{L}\p{N}_%.-]+)?)/gu
const proseHeading =
	/\bthe\s+(?:[`"“](?<quoted>[^`"”\n]+)[`"”]|(?<plain>(?:(?!\bthe\b)[\p{L}\p{N}_ /:()&-]){1,71}))\s+(?:section|heading)\s+(?:of|in)\s+`?(?<filename>(?:[.\p{L}\p{N}_-]+\/)*[\p{L}\p{N}_.-]+\.(?:mdc?|markdown))\b/giu
const pathSuffix = /(?::\d+(?:-\d+)?(?::\d+)?|#L\d+(?:-L\d+)?)$/u

export type Lead = {
	line: number
	kind:
		| "dangling-path"
		| "dangling-anchor"
		| "dangling-uri"
		| "skill-layout"
		| "skill-structure"
		| "skill-root-file"
	text: string
	target?: string
}

type AddLead = (kind: Lead["kind"], target: string) => void

export class References {
	private readonly catalog: Catalog
	private readonly workspace: Workspace
	public constructor(catalog: Catalog) {
		this.catalog = catalog
		this.workspace = catalog.workspace
	}
	public leads(path: string): Lead[] {
		const doc = this.workspace.doc(path)
		const missingImports = this.workspace.missingImports.get(path)
		const portable =
			this.catalog.bundles.has(path) ||
			within(path, this.workspace.profile) ||
			dirname(path) === this.workspace.bench
		const leads: Lead[] = []
		for (const [line, source] of doc.prose()) {
			const text = source.trim()
			if (!text) continue
			const add: AddLead = (kind, target) => {
				leads.push({ line, kind, text, target })
			}
			const missing = missingImports?.get(line)
			if (missing) {
				for (const token of missing) add("dangling-path", token)
			}

			if (text.includes("://")) this.uris(text, add)
			if (text.includes("]")) this.links(text, path, add)
			if (/the/iu.test(text)) {
				this.headings(text, path, doc.lines[line]?.trim(), add)
			}
			if (text.includes("`")) {
				for (const match of text.matchAll(code)) {
					const target = this.repoPath(capture(match, "text"), path, portable)
					if (target) add("dangling-path", target)
				}
			}
		}
		return leads
	}

	private uris(text: string, add: AddLead): void {
		for (const match of text.matchAll(uri)) {
			// Never backtrack to a shorter name before a /<skill> placeholder.
			if (/[<{$*]/u.test(text.charAt(match.index + match[0].length))) continue
			const kind = capture(match, "kind")
			const token = capture(match, "token")
			const value = token.endsWith("/..") ? token : token.replace(/\.+$/u, "")
			const [target, fragment] = partition(value, "#")
			const found = this.uriPath(kind, target)
			if (!found) add("dangling-uri", `${kind}://${value}`)
			else if (fragment && !this.hasAnchor(found, unquote(fragment))) {
				add("dangling-anchor", `${kind}://${value}`)
			}
		}
	}
	private links(text: string, path: string, add: AddLead): void {
		const prose = text.replace(code, "`")
		const links = Array.from(prose.matchAll(link), (match) =>
			capture(match, "target"),
		)
		const definition = linkDef.exec(prose)
		if (definition) links.push(capture(definition, "target"))
		for (const target of links) {
			const [raw, fragment] = partition(target, "#")
			const name = unquote(raw)
			if ((!name && !fragment) || /^(?:[\p{L}\p{N}_+.-]+:|\/\/)/u.test(name)) {
				continue
			}
			const suffix = extname(name).toLowerCase()
			const checkAnchor = !name || markdown.has(suffix)
			if (!checkAnchor && !(this.catalog.bundles.has(path) && suffix)) continue
			const found = this.linkTarget(path, name)
			if (!found) add("dangling-path", target)
			else if (
				checkAnchor &&
				fragment &&
				!this.hasAnchor(found, unquote(fragment))
			) {
				add("dangling-anchor", target)
			}
		}
	}
	private headings(
		text: string,
		path: string,
		following: string | undefined,
		add: AddLead,
	): void {
		const wrapped =
			following && /^\p{Ll}/u.test(following) ? `${text} ${following}` : text
		for (const match of wrapped.matchAll(proseHeading)) {
			if (match.index >= text.length) continue
			const heading = slug(match.groups?.quoted ?? capture(match, "plain"))
			const name = capture(match, "filename")
			if (!this.hasAnchor(this.localPath(name, path), heading)) {
				add("dangling-anchor", `${name}#${heading}`)
			}
		}
	}
	private repoPath(
		text: string,
		source: string,
		portable: boolean,
	): string | undefined {
		// Portable guidance often names config files in the consumer's checkout.
		if (portable && (!text.includes("/") || text.startsWith(".omp/"))) {
			return undefined
		}
		const name = text.replace(pathSuffix, "")
		if (
			!pathToken.test(name) ||
			name === "." ||
			name === ".." ||
			name.startsWith("../") ||
			this.catalog.filenames.has(name)
		) {
			return undefined
		}
		const looksLocal =
			name.startsWith("./") ||
			name.startsWith(".omp/") ||
			bareFile.test(basename(name)) ||
			(name.includes("/") &&
				isDir(join(this.workspace.root, partition(name, "/")[0])))
		return looksLocal && !this.localPath(name, source) ? name : undefined
	}
	private localPath(
		name: string,
		source: string,
		relativeOnly = false,
	): string | undefined {
		if (isAbsolute(name) || name.includes("\0")) return undefined
		const bases =
			relativeOnly || /^\.{1,2}\//u.test(name)
				? [dirname(source)]
				: [dirname(source), this.workspace.cwd, this.workspace.root]
		for (const base of bases) {
			const path = join(base, name)
			if (
				existsSync(path) &&
				within(realpathSync(path), this.workspace.boundary)
			) {
				return path
			}
		}

		return undefined
	}
	private uriPath(kind: string, value: string): string | undefined {
		let [name, suffix] = partition(value, "/")
		if (kind === "rule") {
			return suffix ? undefined : this.catalog.rules.get(name)
		}
		const [segment, resource] = partition(suffix, "/")
		const alias = `${name}/${segment}`
		if (this.catalog.skills.has(alias)) {
			name = alias
			suffix = resource
		}
		const skill = this.catalog.skills.get(name)
		if (!skill || !suffix) return skill
		const decoded = unquote(suffix)
		if (
			decoded.includes("\0") ||
			isAbsolute(decoded) ||
			decoded.split(sep).includes("..")
		) {
			return undefined
		}
		const dir = dirname(skill)
		const target = join(dir, decoded)
		if (existsSync(target) && within(realpathSync(target), realpathSync(dir))) {
			return target
		}

		return undefined
	}
	private hasAnchor(path: string | undefined, fragment: string): boolean {
		return (
			path !== undefined &&
			markdown.has(extname(path)) &&
			isFile(path) &&
			this.workspace.doc(path).anchors().has(fragment)
		)
	}

	private linkTarget(path: string, name: string): string | undefined {
		if (!name) return path
		if (name.includes("\0")) return undefined
		if (!name.startsWith("/")) return this.localPath(name, path, true)
		const target = join(this.workspace.root, name.slice(1))
		if (isFile(target) && within(realpathSync(target), this.workspace.root)) {
			return target
		}

		return undefined
	}
}
