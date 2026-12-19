import type { Comment, PrData, Thread } from "../pr-resolve.ts"
import type { Remote } from "./github.ts"
import type { GhAuthor, GhComment, GhThread } from "./responses.ts"

const THREAD_LINK_ITEM = /^- .*\/blob\/\w+\/(?<line>[^)#\s]+#L\d+)\).*\n?/gmu
const ALT_TEXT = /\balt="(?<alt>[^"]*)"/u
const SUMMARY = /<summary>(?<summary>[\s\S]*?)<\/summary>/u

// Bot prompts repeat feedback. PR summaries and run metadata add none.
const NOISE_SUMMARY =
	/prompt (?:for|to fix with) ai|fix with agent prompt|prompt to fix review comments|review info|about codex|supported by static analysis|walkthrough|passed checks/iu
// CodeRabbit sections without feedback.
const NOISE_SECTIONS =
	/<!--\s*(?<section>review_stack_entry|walkthrough|pre_merge_checks_walkthrough|autofix_checkbox|tips)_start\s*-->[\s\S]*?<!--\s*\k<section>_end\s*-->/gu
// Bot status updates and notices of findings already in threads.
const STATUS_ONLY =
	/<!--\s*(?:codex-pull-request-review-summary|This is an auto-generated comment: rate limited by coderabbit\.ai)\s*-->/u
const HEADER_ONLY =
	/^(?:### 💡 Codex Review\s+Here are some automated review suggestions for this pull request\.\s+\*\*Reviewed commit:\*\* `\w+`|\*\*Actionable comments posted: \d+\*\*|`[^`]+` has reached the \d+-credit limit for trial accounts\..*)$/u

const stripMarkup = (body: string): string =>
	body
		.replace(NOISE_SECTIONS, "")
		// Resource warnings concern the bot's setup, not the PR.
		.replaceAll(/<!--[^>]*resource warnings[^>]*-->\s*(?:>[^\n]*\n?)+/gu, "")
		// Inline threads appear separately.
		.replaceAll(/^.*#discussion_r\d+.*$\n?/gmu, "")
		.replaceAll(/<!--[\s\S]*?-->/gu, "")
		.replaceAll(/<picture>[\s\S]*?<\/picture>/gu, "")
		.replaceAll(
			/<img\b[^>]*>/gu,
			(img) => ALT_TEXT.exec(img)?.groups?.alt ?? "",
		)
		.replaceAll(/<a\b[^>]*>(?<text>[\s\S]*?)<\/a>/gu, "$<text>")
		.replaceAll(
			/<(?<tag>h[1-6])>(?<inner>[\s\S]*?)<\/\k<tag>>/gu,
			(_match: string, heading: string, inner: string) =>
				`${"#".repeat(Number(heading[1]))} ${inner}`,
		)
		.replaceAll("&nbsp;", " ")
		.replaceAll(/^\s*<sub>[\s\S]*?<\/sub>\s*$/gmu, "")
		.replaceAll(
			/^Note: If this suggestion doesn't match your team's coding style.*$/gmu,
			"",
		)
		.replaceAll(/^Useful\? React with 👍 \/ 👎\.$/gmu, "")

const closeDetails = (
	text: string,
	start: number | undefined,
	end: number,
): [string, number] => {
	if (start === undefined) return [text, end]
	const summary = SUMMARY.exec(text.slice(start, end))?.groups?.summary ?? ""
	return NOISE_SUMMARY.test(summary)
		? [text.slice(0, start) + text.slice(end), start]
		: [text, end]
}

// An agent prompt can nest inside a useful nitpick. Check each block's own summary.
const stripNoiseDetails = (input: string): string => {
	let text = input
	const tag = /<details\b[^>]*>|<\/details>/gu
	const starts: number[] = []
	for (let match = tag.exec(text); match; match = tag.exec(text)) {
		if (match[0].startsWith("</")) {
			;[text, tag.lastIndex] = closeDetails(text, starts.pop(), tag.lastIndex)
		} else starts.push(match.index)
	}
	return text
}

const tidy = (text: string): string =>
	text
		.replaceAll(/<summary>(?<summary>[\s\S]*?)<\/summary>/gu, "$<summary>:")
		.replaceAll(/<\/?(?:details|blockquote|sup)\b[^>]*>/gu, "")
		// Headings left with nothing under them.
		.replaceAll(/^#{1,6} [^\n]*\n\s*(?=#{1,6} |$(?![\s\S]))/gmu, "")
		// Separators left around removed sections.
		.replaceAll(/^(?:\s*---\s*\n)+|(?:\n\s*---\s*)+$/gu, "")
		.replaceAll(/\n---\s*\n(?:\s*\n)*(?=---\s*\n)/gu, "\n")
		.replaceAll(/\n{3,}/gu, "\n\n")
		.trim()

export const stripBotNoise = (body: string): string => {
	if (STATUS_ONLY.test(body)) return ""
	const text = tidy(stripNoiseDetails(stripMarkup(body)))
	return HEADER_ONLY.test(text) ? "" : text
}

type Cleaner = (comment: GhComment) => Comment

// Resolve bot identities across all sources before cleaning any comment.
const commentCleaner = ({ view, threads, authors }: Remote): Cleaner => {
	const bots = new Set<string>()
	const register = (author: GhAuthor | undefined): void => {
		if (author?.login && (author.__typename === "Bot" || author.is_bot)) {
			bots.add(author.login)
		}
	}
	register(view.author)
	for (const { comments } of threads) {
		for (const { author } of comments.nodes) register(author)
	}
	for (const author of authors) register(author)

	return ({ author, body }) => ({
		author: author?.login ?? "ghost",
		body: bots.has(author?.login ?? "")
			? stripBotNoise(body ?? "")
			: (body ?? ""),
	})
}

const toThread = (thread: GhThread, clean: Cleaner): Thread => {
	const [first] = thread.comments.nodes
	if (!first) throw new Error("Missing initial review comment")
	return {
		comments: thread.comments.nodes.map(clean),
		id: thread.id,
		line: thread.line,
		outdated: thread.isOutdated,
		path: thread.path,
		replyTo: first.databaseId,
	}
}

const summaryCleaner = (
	threads: Thread[],
	clean: Cleaner,
): ((items: GhComment[]) => Comment[]) => {
	const threadLines = new Set(
		threads.map(({ path, line }) => `${path}#L${String(line)}`),
	)
	return (items: GhComment[]): Comment[] =>
		items
			.map((item) => {
				const { author, body } = clean(item)
				return {
					author,
					body: body
						.replace(THREAD_LINK_ITEM, (listItem, line: string) =>
							threadLines.has(line) ? "" : listItem,
						)
						// File headings left with no items.
						.replaceAll(/^\*\*`[^`\n]+`\*\*\n+(?=\*\*`|\s*$(?![\s\S]))/gmu, "")
						.trim(),
				}
			})
			.filter(({ body }) => body)
}

export const prepareFeedback = (
	remote: Remote,
): Pick<PrData, "comments" | "reviews" | "threads" | "body"> => {
	const { view } = remote
	const clean = commentCleaner(remote)
	const threads = remote.threads.map((thread) => toThread(thread, clean))
	const summaries = summaryCleaner(threads, clean)
	return {
		body: clean(view).body,
		comments: summaries(view.comments ?? []),
		reviews: summaries(view.reviews ?? []),
		threads,
	}
}
