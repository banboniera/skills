import { errorMessage } from "@oh-my-pi/pi-utils/type-guards"

import { prepareFeedback } from "./pr/feedback.ts"
import { assertCleanTree, fetchRemote, run } from "./pr/github.ts"

import type { ExtensionAPI } from "@oh-my-pi/pi-coding-agent"

export { stripBotNoise } from "./pr/feedback.ts"
export { trimLog } from "./pr/logs.ts"

export type PrTarget = {
	owner: string
	repo: string
	number: string
	url: string
}
export type Exec = (
	command: string,
	args: string[],
	timeoutMs?: number,
) => Promise<{ stdout: string; stderr: string; code: number }>

export type Comment = {
	author: string
	body: string
}
export type Thread = {
	id: string
	path: string
	line: number | null
	outdated: boolean
	replyTo: number
	comments: Comment[]
}
export type FailedCheck = {
	name: string
	description: string
	log: string
}
export type PrData = {
	title: string
	body: string
	author: string
	base: string
	comments: Comment[]
	reviews: Comment[]
	threads: Thread[]
	threadsTruncated: boolean
	viewer: string
	failedChecks: FailedCheck[]
	pendingChecks: string[]
}

const EXEC_TIMEOUT_MS = 60_000
const CHECKOUT_TIMEOUT_MS = 300_000

const PROMPT_ID_BYTES = 3

const PR_URL =
	/^https:\/\/github\.com\/(?<owner>[A-Za-z0-9][A-Za-z0-9-]*)\/(?<repo>[A-Za-z0-9_.-]+)\/pull\/(?<number>[1-9]\d*)\/?(?:[?#][^\s]*)?$/u
const PR_SHORT =
	/^(?<owner>[A-Za-z0-9][A-Za-z0-9-]*)\/(?<repo>[A-Za-z0-9_.-]+)(?:#|\s+)(?<number>[1-9]\d*)$/u

export const parsePrTarget = (args: string): PrTarget => {
	const input = args.trim()
	const match = (PR_URL.exec(input) ?? PR_SHORT.exec(input))?.groups
	const { owner, repo, number } = match ?? {}
	if (!owner || !repo || !number || repo === "." || repo === "..") {
		throw new Error(
			"Usage: /pr-resolve https://github.com/OWNER/REPO/pull/NUMBER or OWNER/REPO#NUMBER",
		)
	}
	return {
		number,
		owner,
		repo,
		url: `https://github.com/${owner}/${repo}/pull/${number}`,
	}
}

// Reject dirty worktrees and unreachable PRs before checking out the PR in place.
export const fetchPrData = async (
	exec: Exec,
	target: PrTarget,
): Promise<PrData> => {
	await assertCleanTree(exec)
	const remote = await fetchRemote(exec, target)
	const { view, viewer, threadsTruncated, checks } = remote
	const data: PrData = {
		author: view.author?.login ?? "ghost",
		base: view.baseRefName ?? "",
		...prepareFeedback(remote),
		threadsTruncated,
		title: view.title ?? "",
		viewer,
		...checks,
	}
	await run(
		exec,
		"gh",
		["pr", "checkout", target.number, "-R", `${target.owner}/${target.repo}`],
		CHECKOUT_TIMEOUT_MS,
	)
	return data
}

const renderHeader = (data: PrData): string[] => [
	`# Pull request: ${data.title}`,
	`Author: ${data.author}`,
	`Base branch: ${data.base}`,
	...(data.viewer ? [`You post as: ${data.viewer}`] : []),
	"",
	data.body || "(no description)",
]

const renderThread = (thread: Thread): string[] => {
	const { line, path } = thread
	const where = line !== null && line ? `${path}:${line}` : path
	const outdated = thread.outdated
		? ", outdated: the code has changed since"
		: ""
	return [
		"",
		`### Thread ${thread.id}: ${where} (reply to comment ${thread.replyTo})${outdated}`,
		thread.comments
			.map(({ author, body }) => `${author}: ${body}`)
			.join("\n\n"),
	]
}

const renderThreads = (data: PrData): string[] => [
	"",
	`## Unresolved review threads (${data.threads.length})`,
	...(data.threadsTruncated
		? ["Only the first 100 threads are shown; the pull request has more."]
		: []),
	...data.threads.flatMap(renderThread),
]

const renderComments = (title: string, comments: Comment[]): string[] => [
	"",
	`## ${title} (${comments.length})`,
	...comments.flatMap(({ author, body }) => ["", `From ${author}:`, body]),
]

// Shared steps can produce identical failure logs across jobs.
const renderChecks = (data: PrData): string[] => {
	const firstByLog = new Map<string, FailedCheck>()
	const renderCheck = (check: FailedCheck): string[] => {
		const first = firstByLog.get(check.log)
		const suffix = first ? `: same log as ${first.name}` : ""
		const lines = ["", `### ${check.name}${suffix}`]
		if (check.description) lines.push(check.description)
		if (!first) {
			firstByLog.set(check.log, check)
			lines.push(`\`\`\`\n${check.log}\n\`\`\``)
		}
		return lines
	}
	return [
		"",
		`## Failed checks (${data.failedChecks.length})`,
		...data.failedChecks.flatMap(renderCheck),
		...(data.pendingChecks.length > 0
			? ["", `Checks still running: ${data.pendingChecks.join(", ")}`]
			: []),
	]
}

// Use a random tag ID to distinguish third-party text from the user's words.
export const renderPrData = (data: PrData, id: string): string => {
	const text = [
		...renderHeader(data),
		...renderThreads(data),
		...renderComments("Review summaries", data.reviews),
		...renderComments("Top-level comments", data.comments),
		...renderChecks(data),
	].join("\n")
	return `<pr_content id="${id}">\n${text.trim()}\n</pr_content id="${id}">`
}

export const buildPrompt = (
	template: string,
	target: PrTarget,
	data: PrData,
	id: string,
): string => {
	const values: Record<string, string> = {
		$1: target.url,
		OWNER: target.owner,
		REPO: target.repo,
		NUMBER: target.number,
	}
	const instructions = template.replaceAll(
		/\$1|\b(?:OWNER|REPO|NUMBER)\b/gu,
		(key) => values[key] ?? key,
	)
	return `${renderPrData(data, id)}\n\n---\n\n${instructions}`
}

export default function prResolve(pi: ExtensionAPI): void {
	pi.registerCommand("pr-resolve", {
		description:
			"Judge PR review comments and failed checks, fix the true ones locally, reply or resolve on GitHub. No commit or push.",
		handler: async (args, ctx) => {
			try {
				const target = parsePrTarget(args)
				const exec: Exec = async (
					command,
					commandArgs,
					timeoutMs = EXEC_TIMEOUT_MS,
				) => pi.exec(command, commandArgs, { cwd: ctx.cwd, timeout: timeoutMs })
				const data = await fetchPrData(exec, target)
				const template = await Bun.file(
					new URL("pr-resolve.md", import.meta.url),
				).text()
				const id = crypto
					.getRandomValues(new Uint8Array(PROMPT_ID_BYTES))
					.toHex()
				await pi.sendUserMessage(buildPrompt(template.trim(), target, data, id))
			} catch (error) {
				ctx.ui.notify(errorMessage(error), "error")
			}
		},
	})
}
