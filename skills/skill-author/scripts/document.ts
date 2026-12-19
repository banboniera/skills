import assert from "node:assert/strict"
import { readFileSync } from "node:fs"

// Count Unicode and ASCII file/group/record separators as line boundaries too.
const separators = "\u001C\u001D\u001E"
const lineBreak = new RegExp(
	`\\r\\n|[\\n\\r\\v\\f${separators}\\x85\\u2028\\u2029]`,
	"u",
)
const utf8 = new TextDecoder()

export const code = /(?<!`)(?<ticks>`+)(?!`)(?<text>.+?)(?<!`)\k<ticks>(?!`)/gu
const fence = /^ {0,3}(?<marker>`{3,}|~{3,})/u
const atx = /^ {0,3}#{1,6}\s+(?<heading>.+?)\s*#*\s*$/u
const setext = /^ {0,3}(?:=+|-+)\s*$/u
const htmlAnchor =
	/<(?:a\b[^>]*?\b(?:name|id)|[a-z][^>]*?\bid)\s*=\s*["'](?<anchor>[^"']+)/giu

// RegExpExecArray doesn't distinguish mandatory captures from optional ones.
export const capture = (match: RegExpExecArray, name: string): string => {
	const value = match.groups?.[name]
	assert.ok(value !== undefined)
	return value
}

export const slug = (text: string): string =>
	text
		.replaceAll(/\[(?<label>[^\]]+)\]\([^)]*\)/gu, "$<label>")
		.replaceAll(/<[^>]*>|[*`]/gu, "")
		.toLowerCase()
		// Expand remaining case folds such as ß and final sigma. Cherokee folds up.
		.replaceAll(/\p{Changes_When_Casefolded}/gu, (char) => {
			const upper = char.toUpperCase()
			return /\p{Script=Cherokee}/u.test(char) ? upper : upper.toLowerCase()
		})
		.trim()
		.replaceAll(/[^\p{L}\p{N}_\s-]/gu, "")
		.replaceAll(" ", "-")

export class Document {
	public readonly lines: string[]
	public readonly size: number
	public readonly headerEnd: number
	private readonly fields = new Map<string, string>()
	private headings?: Set<string>

	public constructor(path: string) {
		const data = readFileSync(path)
		this.size = data.length
		this.lines = utf8.decode(data).split(lineBreak)
		if (this.lines.at(-1) === "") this.lines.pop()
		this.headerEnd =
			this.lines[0] === "---"
				? this.lines.findIndex(
						(line, i) => i > 0 && (line === "---" || line === "..."),
					) + 1
				: 0

		for (const [i, line] of this.lines.entries()) {
			if (i >= this.headerEnd - 1) break
			const match = /^(?<key>[\p{L}\p{N}_-]+):\s*(?<value>.*?)\s*$/u.exec(line)
			if (match) {
				this.fields.set(
					capture(match, "key"),
					this.value(capture(match, "value"), i),
				)
			}
		}
	}

	public field(name: string): string {
		return this.fields.get(name) ?? ""
	}

	public name(): string {
		return this.field("name").replaceAll(/^['"]+|['"]+$/gu, "")
	}

	public description(): string {
		return this.field("description").replaceAll(/^['" ]+|['" ]+$/gu, "")
	}

	public sticky(): boolean {
		return (
			this.field("alwaysApply").toLowerCase() === "true" &&
			["condition", "astCondition", "question", "ttsr_trigger"].every((key) =>
				["", "[]", '""', "''", "null"].includes(this.field(key)),
			)
		)
	}

	public *prose(): Generator<[number, string]> {
		let open = ""
		for (const [i, line] of this.lines.entries()) {
			if (i < this.headerEnd) continue
			const marker = fence.exec(line)
			if (open) {
				if (
					marker &&
					capture(marker, "marker").startsWith(open) &&
					!line.slice(marker[0].length).trim()
				) {
					open = ""
				}
			} else if (marker) open = capture(marker, "marker")
			else yield [i + 1, line]
		}
	}

	public anchors(): Set<string> {
		if (this.headings) return this.headings
		const anchors = new Set<string>()
		let previous = "",
			previousNumber = 0
		for (const [number, line] of this.prose()) {
			for (const match of line.matchAll(htmlAnchor)) {
				anchors.add(capture(match, "anchor"))
			}
			const heading = atx.exec(line)
			const underline = !heading && setext.test(line)
			if (heading || (underline && previous && previousNumber === number - 1)) {
				const base = slug(heading?.groups?.heading ?? previous)
				let candidate = base,
					suffix = 1
				while (anchors.has(candidate)) candidate = `${base}-${suffix++}`
				anchors.add(candidate)
			}
			previousNumber = number
			previous = heading || underline ? "" : line.trim()
		}
		this.headings = anchors
		return anchors
	}

	private value(raw: string, index: number): string {
		const value = /^['"]/u.test(raw)
			? raw.slice(0, raw.lastIndexOf(raw.charAt(0)) + 1)
			: raw.replace(/(?:^|\s)#.*/u, "").trim()
		if (value === "null" || value === "~") return ""
		if (value && !/^[|>][+-]*$/u.test(value)) return value
		for (let j = index + 1; j < this.headerEnd - 1; j++) {
			const continuation = this.lines[j]
			assert.ok(continuation !== undefined)
			if (!continuation.trim()) continue
			return /^[ \t]/u.test(continuation) ? continuation.trim() : ""
		}
		return ""
	}
}
