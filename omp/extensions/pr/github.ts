import { trimLog } from "./logs.ts"
import { parseChecks, parseComments, parsePullRequest } from "./responses.ts"

import type { GhCheck, GhComment, PullRequest } from "./responses.ts"

export type PrTarget = {
	owner: string
	repo: string
	number: string
}
export type Exec = (
	command: string,
	args: string[],
	timeoutMs?: number,
) => Promise<{ stdout: string; stderr: string; code: number }>

export type FailedCheck = {
	name: string
	description: string
	log: string
}
export type Checks = {
	failedChecks: FailedCheck[]
	pendingChecks: string[]
}

const PULL_REQUEST_QUERY =
	"query($owner:String!,$repo:String!,$number:Int!){viewer{login} repository(owner:$owner,name:$repo){pullRequest(number:$number)" +
	"{title body baseRefName author{login __typename} reviewThreads(first:100){pageInfo{hasNextPage} nodes{id isResolved isOutdated path line comments(first:50){nodes{databaseId body author{login __typename}}}}}}}}"

const CHECKOUT_TIMEOUT_MS = 300_000
const ERROR_COMMAND_WORDS = 3
const ERROR_OUTPUT_CHARS = 300

const NO_CHECKS = /no checks reported/iu
const RUN_ID = /\/actions\/runs\/(?<id>\d+)/u
const JOB_ID = /\/job\/(?<id>\d+)/u

const runGh = async (
	exec: Exec,
	args: string[],
	timeoutMs?: number,
): Promise<string> => {
	const result = await exec("gh", args, timeoutMs)
	if (result.code !== 0) {
		throw new Error(
			`gh ${args.slice(0, ERROR_COMMAND_WORDS).join(" ")} failed: ${(result.stderr || result.stdout).trim().slice(0, ERROR_OUTPUT_CHARS)}`,
		)
	}
	return result.stdout
}

const graphqlArgs = (
	target: PrTarget,
	query: string,
	...options: string[]
): string[] => [
	"api",
	"graphql",
	...options,
	"-f",
	`query=${query}`,
	"-f",
	`owner=${target.owner}`,
	"-f",
	`repo=${target.repo}`,
	"-F",
	`number=${target.number}`,
]

// `gh pr view` omits the account types needed to recognize bots.
const fetchComments = async (
	exec: Exec,
	target: PrTarget,
	connection: "comments" | "reviews",
): Promise<GhComment[]> => {
	const query =
		"query($owner:String!,$repo:String!,$number:Int!,$endCursor:String){repository(owner:$owner,name:$repo)" +
		`{pullRequest(number:$number){${connection}(first:100,after:$endCursor){pageInfo{hasNextPage endCursor} nodes{body author{login __typename}}}}}}`
	const args = graphqlArgs(target, query, "--paginate", "--slurp")
	return parseComments(await runGh(exec, args), connection)
}

const fetchFailedCheck = async (
	exec: Exec,
	repoArg: string,
	check: GhCheck,
): Promise<FailedCheck> => {
	const runId = check.link?.match(RUN_ID)?.groups?.id
	const jobId = check.link?.match(JOB_ID)?.groups?.id
	let log = "No GitHub Actions log: this check reports from another service."
	if (runId) {
		// A run ID mixes logs from all failed jobs.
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

// Trust the JSON: gh exits 1 for failed checks and 8 for pending checks.
const fetchChecks = async (exec: Exec, target: PrTarget): Promise<Checks> => {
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
	if (result.stdout.trimStart().startsWith("[")) {
		checks = parseChecks(result.stdout)
	} else if (!NO_CHECKS.test(result.stderr + result.stdout)) {
		throw new Error(
			`gh pr checks failed: ${(result.stderr || result.stdout).trim().slice(0, ERROR_OUTPUT_CHARS)}`,
		)
	}
	const failedChecks = await Promise.all(
		checks
			.filter(({ bucket }) => bucket === "fail")
			.map(async (check) => fetchFailedCheck(exec, repoArg, check)),
	)
	return {
		failedChecks,
		pendingChecks: checks
			.filter(({ bucket }) => bucket === "pending")
			.map(({ name }) => name),
	}
}

export const assertCleanTree = async (exec: Exec): Promise<void> => {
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

export const checkout = async (exec: Exec, target: PrTarget): Promise<void> => {
	await runGh(
		exec,
		["pr", "checkout", target.number, "-R", `${target.owner}/${target.repo}`],
		CHECKOUT_TIMEOUT_MS,
	)
}

export type Remote = {
	pullRequest: PullRequest
	comments: GhComment[]
	reviews: GhComment[]
	checks: Checks
}

export const fetchRemote = async (
	exec: Exec,
	target: PrTarget,
): Promise<Remote> => {
	const [json, comments, reviews, checks] = await Promise.all([
		runGh(exec, graphqlArgs(target, PULL_REQUEST_QUERY)),
		fetchComments(exec, target, "comments"),
		fetchComments(exec, target, "reviews"),
		fetchChecks(exec, target),
	])
	return { pullRequest: parsePullRequest(json), comments, reviews, checks }
}
