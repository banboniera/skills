import { trimLog } from "./logs.ts"
import {
	parseAuthors,
	parseChecks,
	parseThreads,
	parseView,
} from "./responses.ts"

import type { Exec, FailedCheck, PrData, PrTarget } from "../pr-resolve.ts"
import type { GhAuthor, GhCheck, GhView, ReviewData } from "./responses.ts"

type Checks = Pick<PrData, "failedChecks" | "pendingChecks">

const THREADS_QUERY =
	"query($owner:String!,$repo:String!,$number:Int!){viewer{login} repository(owner:$owner,name:$repo){pullRequest(number:$number)" +
	"{reviewThreads(first:100){pageInfo{hasNextPage} nodes{id isResolved isOutdated path line comments(first:50){nodes{databaseId body author{login __typename}}}}}}}}"

const ERROR_COMMAND_WORDS = 3
const ERROR_OUTPUT_CHARS = 300

const NO_CHECKS = /no checks reported/iu
const RUN_ID = /\/actions\/runs\/(?<id>\d+)/u
const JOB_ID = /\/job\/(?<id>\d+)/u

export const run = async (
	exec: Exec,
	command: string,
	args: string[],
	timeoutMs?: number,
): Promise<string> => {
	const result = await exec(command, args, timeoutMs)
	if (result.code !== 0) {
		throw new Error(
			`${command} ${args.slice(0, ERROR_COMMAND_WORDS).join(" ")} failed: ${(result.stderr || result.stdout).trim().slice(0, ERROR_OUTPUT_CHARS)}`,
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

// `gh pr view` omits account types. Read all GraphQL pages to identify earlier bots.
const fetchAuthors = async (
	exec: Exec,
	target: PrTarget,
	connection: "comments" | "reviews",
): Promise<GhAuthor[]> => {
	const query =
		"query($owner:String!,$repo:String!,$number:Int!,$endCursor:String){repository(owner:$owner,name:$repo)" +
		`{pullRequest(number:$number){${connection}(first:100,after:$endCursor){pageInfo{hasNextPage endCursor} nodes{author{login __typename}}}}}}`
	const args = graphqlArgs(target, query, "--paginate", "--slurp")
	return parseAuthors(await run(exec, "gh", args), connection)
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

export type Remote = ReviewData & {
	authors: GhAuthor[]
	checks: Checks
	view: GhView
}

export const fetchRemote = async (
	exec: Exec,
	target: PrTarget,
): Promise<Remote> => {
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
			run(exec, "gh", graphqlArgs(target, THREADS_QUERY)),
			fetchChecks(exec, target),
			fetchAuthors(exec, target, "comments"),
			fetchAuthors(exec, target, "reviews"),
		])
	return {
		authors: [...commentAuthors, ...reviewAuthors],
		checks,
		view: parseView(viewJson),
		...parseThreads(threadJson),
	}
}
