import type { Remote } from "./github.ts"
import type { GhComment, GhThread } from "./responses.ts"

// Bot prompts repeat findings. Strip known boilerplate, not lines that link to code.
const NOISE_SUMMARY =
	/prompt (?:for|to fix with) ai|fix with agent prompt|prompt to fix review comments|review info|about codex|supported by static analysis|walkthrough|passed checks/iu
const NOISE_SECTIONS =
	/<!--\s*(?<section>review_stack_entry|walkthrough|pre_merge_checks_walkthrough|autofix_checkbox|tips)_start\s*-->[\s\S]*?<!--\s*\k<section>_end\s*-->/gu
const STATUS_ONLY =
	/<!--\s*(?:codex-pull-request-review-summary|This is an auto-generated comment: rate limited by coderabbit\.ai)\s*-->/u
const HEADER_ONLY =
	/^(?:### 💡 Codex Review\s+Here are some automated review suggestions for this pull request\.\s+\*\*Reviewed commit:\*\* `\w+`|\*\*Actionable comments posted: \d+\*\*|`[^`]+` has reached the \d+-credit limit for trial accounts\..*)$/u

// A prompt can be nested inside a useful review. Match each block's own summary.
const stripNoiseDetails = (input: string): string => {
	let text = input
	const tag =
		/<details\b[^>]*>(?:\s*<summary>(?<title>[\s\S]*?)<\/summary>)?|<\/details>/gu
	const starts: (number | undefined)[] = []
	for (let match = tag.exec(text); match; match = tag.exec(text)) {
		if (match[0] !== "</details>") {
			const title = match.groups?.title
			starts.push(title && NOISE_SUMMARY.test(title) ? match.index : undefined)
			continue
		}
		const start = starts.pop()
		if (start === undefined) continue
		text = text.slice(0, start) + text.slice(tag.lastIndex)
		tag.lastIndex = start
	}
	return text
}

const bodyOf = ({ author, body }: GhComment): string => {
	if (author?.__typename !== "Bot") return body
	if (STATUS_ONLY.test(body)) return ""
	const text = stripNoiseDetails(
		body.replace(NOISE_SECTIONS, "").replaceAll(/<!--[\s\S]*?-->/gu, ""),
	)
		.replaceAll(/^Useful\? React with 👍 \/ 👎\.$/gmu, "")
		.replaceAll(/\n{3,}/gu, "\n\n")
		.trim()
	return HEADER_ONLY.test(text) ? "" : text
}

const authorOf = ({ author }: GhComment): string =>
	author?.__typename === "Bot"
		? `${author.login} [bot]`
		: (author?.login ?? "ghost")

const renderThread = (thread: GhThread): string => {
	const { nodes } = thread.comments
	const [first] = nodes
	if (!first) return ""
	const { id, path, line, isOutdated } = thread
	const where = line === null ? path : `${path}:${line}`
	const heading = `### Thread ${id}: ${where} (reply to comment ${first.databaseId})${isOutdated ? ", outdated" : ""}`
	return [
		heading,
		...nodes.map((item) => `${authorOf(item)}: ${bodyOf(item)}`),
	].join("\n\n")
}

const renderComments = (title: string, comments: GhComment[]): string => {
	const lines: string[] = []
	for (const item of comments) {
		const body = bodyOf(item)
		if (body) lines.push(`From ${authorOf(item)}:\n${body}`)
	}
	return lines.length > 0 ? `## ${title}\n\n${lines.join("\n\n")}` : ""
}

// Shared steps can produce identical failure logs across jobs.
const renderChecks = ({
	failedChecks,
	pendingChecks,
}: Remote["checks"]): string => {
	const firstByLog = new Map<string, string>()
	const lines: string[] = []
	for (const { name, description, log } of failedChecks) {
		const first = firstByLog.get(log)
		lines.push(`### ${name}${first ? `: same log as ${first}` : ""}`)
		if (description) lines.push(description)
		if (!first) {
			firstByLog.set(log, name)
			lines.push(`\`\`\`\n${log}\n\`\`\``)
		}
	}
	if (lines.length > 0) lines.unshift("## Failed checks")
	if (pendingChecks.length > 0) {
		lines.push(`Checks still running: ${pendingChecks.join(", ")}`)
	}
	return lines.join("\n")
}

export const renderFeedback = ({
	pullRequest: pr,
	reviews,
	comments,
	checks,
}: Remote): string =>
	[
		`# Pull request: ${pr.title}\nAuthor: ${authorOf(pr)}\nBase branch: ${pr.base}\nYou post as: ${pr.viewer}`,
		bodyOf(pr),
		"## Unresolved review threads",
		pr.threadsTruncated ? "Only the first 100 threads were fetched." : "",
		...pr.threads.map(renderThread),
		renderComments("Review summaries", reviews),
		renderComments("Top-level comments", comments),
		renderChecks(checks),
	]
		.filter(Boolean)
		.join("\n\n")
