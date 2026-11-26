import { randomBytes } from "node:crypto"
import { readFile } from "node:fs/promises"
import type { ExtensionAPI } from "@oh-my-pi/pi-coding-agent"

export interface PrTarget {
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

interface Comment {
	author: string
	body: string
}
interface Thread {
	id: string
	path: string
	line: number | null
	outdated: boolean
	replyTo: number
	comments: Comment[]
}
interface FailedCheck {
	name: string
	description: string
	log: string
}
export interface PrData {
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

const THREADS_QUERY =
	"query($owner:String!,$repo:String!,$number:Int!){viewer{login} repository(owner:$owner,name:$repo){pullRequest(number:$number)" +
	"{reviewThreads(first:100){pageInfo{hasNextPage} nodes{id isResolved isOutdated path line comments(first:50){nodes{databaseId body author{login __typename}}}}}}}}"
const EXEC_TIMEOUT_MS = 60_000
const CHECKOUT_TIMEOUT_MS = 300_000
// A failed command is named by its first words, and its output is cut to this many characters.
const ERROR_COMMAND_WORDS = 3
const ERROR_OUTPUT_CHARS = 300
const PROMPT_ID_BYTES = 3
const LOG_LINES = 60
const LOG_CHARS = 6000
// Lines kept before and after each ##[error] marker.
const LOG_CONTEXT_BEFORE = 40
const LOG_CONTEXT_AFTER = 3

const PR_URL =
	/^https:\/\/github\.com\/(?<owner>[A-Za-z0-9][A-Za-z0-9-]*)\/(?<repo>[A-Za-z0-9_.-]+)\/pull\/(?<number>[1-9]\d*)\/?(?:[?#][^\s]*)?$/u
const PR_SHORT =
	/^(?<owner>[A-Za-z0-9][A-Za-z0-9-]*)\/(?<repo>[A-Za-z0-9_.-]+)(?:#|\s+)(?<number>[1-9]\d*)$/u
const NO_CHECKS = /no checks reported/iu
const RUN_ID = /\/actions\/runs\/(?<id>\d+)/u
const JOB_ID = /\/job\/(?<id>\d+)/u
const THREAD_LINK_ITEM = /^- .*\/blob\/\w+\/(?<line>[^)#\s]+#L\d+)\).*\n?/gmu
const ALT_TEXT = /\balt="(?<alt>[^"]*)"/u
const SUMMARY = /<summary>(?<summary>[\s\S]*?)<\/summary>/u
const RUNNER_PREFIX = /^[^\t]*\t[^\t]*\t(?=\uFEFF?\d{4}-\d\d-\d\dT)/u
const TIMESTAMP = /^\uFEFF?\d{4}-\d\d-\d\dT[\d:.]+Z ?/u
// biome-ignore lint/suspicious/noControlCharactersInRegex: matches the ESC that starts a terminal color code
const COLOR_CODE = /(?:\x1b|\^\[)\[[0-9;]*m/gu
const ACTION_MARKER = /^##\[(?:start|end)-action\b/u
const PYTHON_CARETS = /^\s*[~^]+\s*$/u
const PYTHON_FRAME = /^\s*File "/u
const SOURCE_LINE = /^\s{4,}\S/u
const LIBRARY_FRAME =
	/^\s*(?:\[[^\]]+\] *)?(?:at .*(?:node_modules|node:internal)|File ".*(?:site-packages|\/lib\/python\d))/u

export function parsePrTarget(args: string): PrTarget {
	const input = args.trim()
	const match = (input.match(PR_URL) ?? input.match(PR_SHORT))?.groups
	if (!match || match.repo === "." || match.repo === "..") {
		throw new Error(
			"Usage: /pr-resolve https://github.com/OWNER/REPO/pull/NUMBER or OWNER/REPO#NUMBER",
		)
	}
	const { owner, repo, number } = match
	return {
		number,
		owner,
		repo,
		url: `https://github.com/${owner}/${repo}/pull/${number}`,
	}
}

async function run(
	exec: Exec,
	command: string,
	args: string[],
	timeoutMs?: number,
) {
	const result = await exec(command, args, timeoutMs)
	if (result.code !== 0) {
		throw new Error(
			`${command} ${args.slice(0, ERROR_COMMAND_WORDS).join(" ")} failed: ${(result.stderr || result.stdout).trim().slice(0, ERROR_OUTPUT_CHARS)}`,
		)
	}
	return result.stdout
}

interface GhCheck {
	name: string
	bucket: string
	link?: string
	description?: string
}
// biome-ignore lint/style/useNamingConvention: GitHub's field names
type GhAuthor = { login?: string; is_bot?: boolean; __typename?: string } | null
interface GhComment {
	author?: GhAuthor
	body?: string | null
}
interface GhThread {
	id: string
	isResolved: boolean
	isOutdated: boolean
	path: string
	line: number | null
	comments: { nodes: (GhComment & { databaseId: number })[] }
}
interface GhView extends GhComment {
	title?: string
	baseRefName?: string
	comments?: GhComment[]
	reviews?: GhComment[]
}
interface GhThreadData {
	viewer?: { login?: string }
	repository?: {
		pullRequest?: {
			reviewThreads?: {
				pageInfo?: { hasNextPage?: boolean }
				nodes?: GhThread[]
			}
		}
	}
}

// gh pr view reports comment and review authors by login only; GraphQL also gives their account type. Every page
// is read, so a bot that commented long ago is still known.
async function fetchAuthors(
	exec: Exec,
	target: PrTarget,
	connection: "comments" | "reviews",
): Promise<GhAuthor[]> {
	const query =
		"query($owner:String!,$repo:String!,$number:Int!,$endCursor:String){repository(owner:$owner,name:$repo)" +
		`{pullRequest(number:$number){${connection}(first:100,after:$endCursor){pageInfo{hasNextPage endCursor} nodes{author{login __typename}}}}}}`
	const pages: {
		data?: {
			repository?: { pullRequest?: Record<string, { nodes?: GhComment[] }> }
		}
	}[] = JSON.parse(
		await run(exec, "gh", [
			"api",
			"graphql",
			"--paginate",
			"--slurp",
			"-f",
			`query=${query}`,
			"-f",
			`owner=${target.owner}`,
			"-f",
			`repo=${target.repo}`,
			"-F",
			`number=${target.number}`,
		]),
	)
	return pages
		.flatMap(
			(page) => page.data?.repository?.pullRequest?.[connection]?.nodes ?? [],
		)
		.map((node) => node.author ?? null)
}

async function fetchFailedCheck(
	exec: Exec,
	repoArg: string,
	check: GhCheck,
): Promise<FailedCheck> {
	const runId = check.link?.match(RUN_ID)?.groups?.id
	const jobId = check.link?.match(JOB_ID)?.groups?.id
	let log = "No GitHub Actions log: this check reports from another service."
	if (runId) {
		// A job id gives that job's log alone; the run id would mix in every failed job of the run.
		const args = jobId
			? ["run", "view", "--job", jobId]
			: ["run", "view", runId]
		const result = await exec("gh", [...args, "-R", repoArg, "--log-failed"])
		log =
			result.code === 0
				? trimLog(result.stdout)
				: `Log unavailable: ${result.stderr.trim().slice(0, ERROR_OUTPUT_CHARS)}`
	}
	return { description: check.description ?? "", log, name: check.name }
}

// gh exits 1 when a check failed and 8 when one is pending, so trust the JSON rather than the exit code.
async function fetchChecks(exec: Exec, target: PrTarget) {
	const repoArg = `${target.owner}/${target.repo}`
	const result = await exec("gh", [
		"pr",
		"checks",
		target.number,
		"-R",
		repoArg,
		"--json",
		"name,bucket,link,description",
	])
	let checks: GhCheck[] = []
	if (result.stdout.trimStart().startsWith("["))
		checks = JSON.parse(result.stdout)
	else if (!NO_CHECKS.test(result.stderr + result.stdout)) {
		throw new Error(
			`gh pr checks failed: ${(result.stderr || result.stdout).trim().slice(0, ERROR_OUTPUT_CHARS)}`,
		)
	}
	const failedChecks = await Promise.all(
		checks
			.filter((c) => c.bucket === "fail")
			.map((check) => fetchFailedCheck(exec, repoArg, check)),
	)
	return {
		failedChecks,
		pendingChecks: checks
			.filter((c) => c.bucket === "pending")
			.map((c) => c.name),
	}
}

async function assertCleanTree(exec: Exec) {
	const status = await exec("git", [
		"status",
		"--porcelain",
		"--untracked-files=normal",
	])
	if (status.code !== 0) throw new Error("Not a git repository.")
	if (status.stdout.trim()) {
		throw new Error(
			"The working tree has uncommitted changes. Commit or stash them first, so they are not mixed into the PR.",
		)
	}
}

async function fetchRemote(exec: Exec, target: PrTarget) {
	const repoArg = `${target.owner}/${target.repo}`
	const [viewJson, threadJson, checks, commentAuthors, reviewAuthors] =
		await Promise.all([
			run(exec, "gh", [
				"pr",
				"view",
				target.number,
				"-R",
				repoArg,
				"--json",
				"title,body,author,baseRefName,comments,reviews",
			]),
			run(exec, "gh", [
				"api",
				"graphql",
				"-f",
				`query=${THREADS_QUERY}`,
				"-f",
				`owner=${target.owner}`,
				"-f",
				`repo=${target.repo}`,
				"-F",
				`number=${target.number}`,
			]),
			fetchChecks(exec, target),
			fetchAuthors(exec, target, "comments"),
			fetchAuthors(exec, target, "reviews"),
		])
	const view: GhView = JSON.parse(viewJson)
	const threadData: GhThreadData | undefined = JSON.parse(threadJson).data
	return {
		authors: [...commentAuthors, ...reviewAuthors],
		checks,
		threadData,
		view,
	}
}

function botLogins(authors: (GhAuthor | undefined)[]): Set<string> {
	return new Set(
		authors.flatMap((a) =>
			// biome-ignore lint/nursery/noDanglingUnderscore: GraphQL's meta field
			a?.login && (a.__typename === "Bot" || a.is_bot === true)
				? [a.login]
				: [],
		),
	)
}

type Cleaner = (c: GhComment) => Comment

// Only bots get their noise stripped, so a person's words always reach the prompt intact.
function commentCleaner(bots: Set<string>): Cleaner {
	return (c) => ({
		author: c.author?.login ?? "ghost",
		body: bots.has(c.author?.login ?? "")
			? stripBotNoise(c.body ?? "")
			: (c.body ?? ""),
	})
}

function openThreads(threadData: GhThreadData | undefined) {
	const reviewThreads = threadData?.repository?.pullRequest?.reviewThreads
	if (!reviewThreads)
		throw new Error("The pull request review data is unavailable.")
	return {
		nodes: (reviewThreads.nodes ?? []).filter(
			(t) => !t.isResolved && t.comments.nodes.length > 0,
		),
		truncated: Boolean(reviewThreads.pageInfo?.hasNextPage),
	}
}

function toThread(t: GhThread, clean: Cleaner): Thread {
	return {
		comments: t.comments.nodes.map(clean),
		id: t.id,
		line: t.line,
		outdated: Boolean(t.isOutdated),
		path: t.path,
		replyTo: t.comments.nodes[0].databaseId,
	}
}

// A summary's list item that links to a line with its own thread repeats that thread.
function summaryCleaner(threads: Thread[], clean: Cleaner) {
	const threadLines = new Set(threads.map((t) => `${t.path}#L${t.line}`))
	return (items: GhComment[]): Comment[] =>
		items
			.map((item) => {
				const { author, body } = clean(item)
				return {
					author,
					body: body
						.replace(THREAD_LINK_ITEM, (listItem, line) =>
							threadLines.has(line) ? "" : listItem,
						)
						.replace(/^\*\*`[^`\n]+`\*\*\n+(?=\*\*`|\s*$(?![\s\S]))/gmu, "") // file headings left with no items
						.trim(),
				}
			})
			.filter((c) => c.body)
}

// Fails fast on uncommitted changes or an unreachable PR, checks the PR out in place, and fetches everything to resolve.
export async function fetchPrData(
	exec: Exec,
	target: PrTarget,
): Promise<PrData> {
	await assertCleanTree(exec)
	// Read and parse the remote data before changing the checked-out branch.
	const { view, threadData, checks, authors } = await fetchRemote(exec, target)
	const open = openThreads(threadData)
	const clean = commentCleaner(
		botLogins([
			view.author,
			...open.nodes.flatMap((t) => t.comments.nodes.map((c) => c.author)),
			...authors,
		]),
	)
	const threads = open.nodes.map((t) => toThread(t, clean))
	const summaries = summaryCleaner(threads, clean)
	const data: PrData = {
		author: view.author?.login ?? "ghost",
		base: view.baseRefName ?? "",
		body: clean(view).body,
		comments: summaries(view.comments ?? []),
		reviews: summaries(view.reviews ?? []),
		threads,
		threadsTruncated: open.truncated,
		title: view.title ?? "",
		viewer: threadData?.viewer?.login ?? "",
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

// Review bots repeat each comment as a prompt for AI agents, summarize the PR back to its author, and append run
// metadata, status tables, and footers: none of it is feedback, and all of it costs context.
const NOISE_SUMMARY =
	/prompt (?:for|to fix with) ai|fix with agent prompt|prompt to fix review comments|review info|about codex|supported by static analysis|walkthrough|passed checks/iu
// CodeRabbit wraps each section in <!-- NAME_start --> ... <!-- NAME_end -->; these sections hold no feedback.
const NOISE_SECTIONS =
	/<!--\s*(?<section>review_stack_entry|walkthrough|pre_merge_checks_walkthrough|autofix_checkbox|tips)_start\s*-->[\s\S]*?<!--\s*\k<section>_end\s*-->/gu
// Comments that only report a bot's status, or only announce findings posted as threads.
const STATUS_ONLY =
	/<!--\s*(?:codex-pull-request-review-summary|This is an auto-generated comment: rate limited by coderabbit\.ai)\s*-->/u
const HEADER_ONLY =
	/^(?:### 💡 Codex Review\s+Here are some automated review suggestions for this pull request\.\s+\*\*Reviewed commit:\*\* `\w+`|\*\*Actionable comments posted: \d+\*\*|`[^`]+` has reached the \d+-credit limit for trial accounts\..*)$/u

function stripMarkup(body: string): string {
	return (
		body
			.replace(NOISE_SECTIONS, "")
			// A bot's warnings about its own setup (paused MCP tools, rate limits) follow a "resource warnings" marker.
			.replace(/<!--[^>]*resource warnings[^>]*-->\s*(?:>[^\n]*\n?)+/gu, "")
			// A list item that only links to an inline review comment repeats a thread that is listed on its own.
			.replace(/^.*#discussion_r\d+.*$\n?/gmu, "")
			.replace(/<!--[\s\S]*?-->/gu, "")
			.replace(/<picture>[\s\S]*?<\/picture>/gu, "")
			.replace(
				/<img\b[^>]*>/gu,
				(img) => img.match(ALT_TEXT)?.groups?.alt ?? "",
			)
			.replace(/<a\b[^>]*>(?<text>[\s\S]*?)<\/a>/gu, "$<text>")
			.replace(
				/<(?<tag>h[1-6])>(?<inner>[\s\S]*?)<\/\k<tag>>/gu,
				(_, heading: string, inner: string) =>
					`${"#".repeat(Number(heading[1]))} ${inner}`,
			)
			.replace(/&nbsp;/gu, " ")
			.replace(/^\s*<sub>[\s\S]*?<\/sub>\s*$/gmu, "")
			.replace(
				/^Note: If this suggestion doesn't match your team's coding style.*$/gmu,
				"",
			)
			.replace(/^Useful\? React with 👍 \/ 👎\.$/gmu, "")
	)
}

// Closes the <details> block that ends at `end`: drops it when its own summary is noise. Returns the text and
// where scanning resumes.
function closeDetails(
	text: string,
	start: number | undefined,
	end: number,
): [string, number] {
	if (start === undefined) return [text, end]
	const summary = text.slice(start, end).match(SUMMARY)?.groups?.summary ?? ""
	return NOISE_SUMMARY.test(summary)
		? [text.slice(0, start) + text.slice(end), start]
		: [text, end]
}

// Blocks nest (a nitpick holds its own agent prompt), so every block is judged by its own summary.
function stripNoiseDetails(input: string): string {
	let text = input
	const tag = /<details\b[^>]*>|<\/details>/gu
	const starts: number[] = []
	for (let match = tag.exec(text); match; match = tag.exec(text)) {
		if (match[0].startsWith("</")) {
			;[text, tag.lastIndex] = closeDetails(text, starts.pop(), tag.lastIndex)
		} else {
			starts.push(match.index)
		}
	}
	return text
}

function tidy(text: string): string {
	return (
		text
			.replace(/<summary>(?<summary>[\s\S]*?)<\/summary>/gu, "$<summary>:")
			.replace(/<\/?(?:details|blockquote|sup)\b[^>]*>/gu, "")
			.replace(/^#{1,6} [^\n]*\n\s*(?=#{1,6} |$(?![\s\S]))/gmu, "") // headings left with nothing under them
			// Separators left around removed sections.
			.replace(/^(?:\s*---\s*\n)+|(?:\n\s*---\s*)+$/gu, "")
			.replace(/\n---\s*\n(?:\s*\n)*(?=---\s*\n)/gu, "\n")
			.replace(/\n{3,}/gu, "\n\n")
			.trim()
	)
}

export function stripBotNoise(body: string): string {
	if (STATUS_ONLY.test(body)) return ""
	const text = tidy(stripNoiseDetails(stripMarkup(body)))
	return HEADER_ONLY.test(text) ? "" : text
}

// GitHub Actions logs end with the runner's own cleanup; lines lose the job/step/timestamp prefix, step plumbing,
// and color codes.
function logLines(log: string): string[] {
	const lines = log
		.trimEnd()
		.split("\n")
		.map((line) =>
			line
				.replace(RUNNER_PREFIX, "")
				.replace(TIMESTAMP, "")
				.replace(COLOR_CODE, ""),
		)
		.filter((line) => !ACTION_MARKER.test(line))
	const cleanup = lines.findIndex((line) =>
		line.startsWith("Post job cleanup."),
	)
	return cleanup === -1 ? lines : lines.slice(0, cleanup)
}

// A step's "##[group]Run ..." header echoes its command, shell, and env up to ##[endgroup]; the title line says enough.
function stepEnd(lines: string[], i: number): number {
	return lines[i].startsWith("##[group]Run ")
		? lines.findIndex((line, j) => j > i && line.startsWith("##[endgroup]"))
		: -1
}

// A Python frame is followed by its source line, indented deeper than the frame itself.
function lastSourceLine(lines: string[], frame: number): number {
	let i = frame
	while (
		SOURCE_LINE.test(lines[i + 1] ?? "") &&
		!PYTHON_FRAME.test(lines[i + 1])
	)
		i += 1
	return i
}

// Stack frames inside dependencies and the runtime rarely locate the bug; the project's own frames do.
// Adds line `i` to `body` and returns the last line it consumed.
function addLine(body: string[], lines: string[], i: number): number {
	const line = lines[i]
	if (!LIBRARY_FRAME.test(line)) {
		// Python's carets under the failing expression are dropped.
		if (!PYTHON_CARETS.test(line)) body.push(line)
		return i
	}
	if (body.at(-1) !== "    ...") body.push("    ...")
	return PYTHON_FRAME.test(line) ? lastSourceLine(lines, i) : i
}

function logBody(lines: string[]): string[] {
	const body: string[] = []
	for (let i = 0; i < lines.length; i += 1) {
		const end = stepEnd(lines, i)
		i = addLine(body, lines, i)
		if (
			end !== -1 &&
			lines.slice(i, end).every((line) => !line.includes("##[error]"))
		)
			i = end
	}
	return body
}

// Context starts at the failing step's header, so earlier steps that passed stay out.
function errorContext(body: string[], marker: number): number[] {
	const step = body.findLastIndex(
		(line, j) => j <= marker && line.startsWith("##[group]Run "),
	)
	const context: number[] = []
	for (
		let j = Math.max(0, step, marker - LOG_CONTEXT_BEFORE);
		j <= Math.min(body.length - 1, marker + LOG_CONTEXT_AFTER);
		j += 1
	) {
		if (j > marker && body[j].startsWith("##[group]Run ")) break // the next step
		context.push(j)
	}
	return context
}

// Keeps the failing step's lines leading up to each ##[error] marker, or the log's tail without one.
function keptLines(body: string[]): string[] {
	const markers = body.flatMap((line, i) =>
		line.includes("##[error]") ? [i] : [],
	)
	if (markers.length === 0) return body.slice(-LOG_LINES)
	const keep = new Set(markers.flatMap((i) => errorContext(body, i)))
	return [...keep]
		.sort((a, b) => a - b)
		.flatMap((j, k, sorted) =>
			k > 0 && j !== sorted[k - 1] + 1 ? ["...", body[j]] : [body[j]],
		)
}

export function trimLog(log: string): string {
	const text = keptLines(logBody(logLines(log))).join("\n")
	return text.length > LOG_CHARS ? text.slice(-LOG_CHARS) : text
}

function renderHeader(data: PrData): string[] {
	return [
		`# Pull request: ${data.title}`,
		`Author: ${data.author}`,
		`Base branch: ${data.base}`,
		...(data.viewer ? [`You post as: ${data.viewer}`] : []),
		"",
		data.body || "(no description)",
	]
}

function renderThread(t: Thread): string[] {
	const where = t.line ? `${t.path}:${t.line}` : t.path
	const outdated = t.outdated ? ", outdated: the code has changed since" : ""
	return [
		"",
		`### Thread ${t.id}: ${where} (reply to comment ${t.replyTo})${outdated}`,
		t.comments.map((c) => `${c.author}: ${c.body}`).join("\n\n"),
	]
}

function renderThreads(data: PrData): string[] {
	return [
		"",
		`## Unresolved review threads (${data.threads.length})`,
		...(data.threadsTruncated
			? ["Only the first 100 threads are shown; the pull request has more."]
			: []),
		...data.threads.flatMap(renderThread),
	]
}

function renderComments(title: string, comments: Comment[]): string[] {
	return [
		"",
		`## ${title} (${comments.length})`,
		...comments.flatMap((c) => ["", `From ${c.author}:`, c.body]),
	]
}

// Jobs that fail in a shared step (install, build) print the same log; show it once.
function renderCheck(check: FailedCheck, earlier: FailedCheck[]): string[] {
	const same = earlier.find((prev) => prev.log === check.log)
	const text = [check.description, same ? "" : `\`\`\`\n${check.log}\n\`\`\``]
		.filter(Boolean)
		.join("\n")
	return [
		"",
		same ? `### ${check.name}: same log as ${same.name}` : `### ${check.name}`,
		...(text ? [text] : []),
	]
}

function renderChecks(data: PrData): string[] {
	return [
		"",
		`## Failed checks (${data.failedChecks.length})`,
		...data.failedChecks.flatMap((c, i) =>
			renderCheck(c, data.failedChecks.slice(0, i)),
		),
		...(data.pendingChecks.length > 0
			? ["", `Checks still running: ${data.pendingChecks.join(", ")}`]
			: []),
	]
}

// Everything other people wrote goes inside tags carrying a random id, so the model can tell it from the user's own words.
export function renderPrData(data: PrData, id: string): string {
	const text = [
		...renderHeader(data),
		...renderThreads(data),
		...renderComments("Review summaries", data.reviews),
		...renderComments("Top-level comments", data.comments),
		...renderChecks(data),
	].join("\n")
	return `<pr_content id="${id}">\n${text.trim()}\n</pr_content id="${id}">`
}

export function buildPrompt(
	template: string,
	target: PrTarget,
	data: PrData,
	id: string,
): string {
	const values = new Map([
		["$1", target.url],
		["OWNER", target.owner],
		["REPO", target.repo],
		["NUMBER", target.number],
	])
	const instructions = template.replace(
		/\$1|\b(?:OWNER|REPO|NUMBER)\b/gu,
		(key) => values.get(key) ?? key,
	)
	return `${renderPrData(data, id)}\n\n---\n\n${instructions}`
}

export default function prResolve(pi: ExtensionAPI) {
	pi.registerCommand("pr-resolve", {
		description:
			"Judge PR review comments and failed checks, fix the true ones locally, reply or resolve on GitHub. No commit or push.",
		handler: async (args, ctx) => {
			try {
				const target = parsePrTarget(args)
				const exec: Exec = (
					command,
					commandArgs,
					timeoutMs = EXEC_TIMEOUT_MS,
				) => pi.exec(command, commandArgs, { cwd: ctx.cwd, timeout: timeoutMs })
				const data = await fetchPrData(exec, target)
				const template = await readFile(
					new URL("./pr-resolve.md", import.meta.url),
					"utf8",
				)
				pi.sendUserMessage(
					buildPrompt(
						template.trim(),
						target,
						data,
						randomBytes(PROMPT_ID_BYTES).toString("hex"),
					),
				)
			} catch (error) {
				ctx.ui.notify(
					error instanceof Error ? error.message : String(error),
					"error",
				)
			}
		},
	})
}
