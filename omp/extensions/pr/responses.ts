import { asRecord, isRecord } from "@oh-my-pi/pi-utils/type-guards"

export type GhCheck = {
	name: string
	bucket: string
	link?: string | null
	description?: string | null
}
export type GhComment = {
	// Null for deleted accounts.
	author: { login: string; __typename: string } | null
	body: string
}
export type GhThread = {
	id: string
	isResolved: boolean
	isOutdated: boolean
	path: string
	line: number | null
	comments: { nodes: (GhComment & { databaseId: number })[] }
}
export type PullRequest = GhComment & {
	title: string
	base: string
	viewer: string
	threads: GhThread[]
	threadsTruncated: boolean
}

const isAuthor = (author: unknown): author is GhComment["author"] =>
	author === null ||
	(isRecord(author) &&
		typeof author.login === "string" &&
		typeof author.__typename === "string")

const isComment = (value: unknown): value is GhComment =>
	isRecord(value) && isAuthor(value.author) && typeof value.body === "string"

const isThread = (value: unknown): value is GhThread => {
	if (!isRecord(value) || !isRecord(value.comments)) return false
	const { nodes } = value.comments
	return (
		typeof value.id === "string" &&
		typeof value.path === "string" &&
		typeof value.isResolved === "boolean" &&
		typeof value.isOutdated === "boolean" &&
		(value.line === null || typeof value.line === "number") &&
		Array.isArray(nodes) &&
		nodes.every(
			(node: unknown) =>
				isComment(node) &&
				"databaseId" in node &&
				typeof node.databaseId === "number",
		)
	)
}

const isCheck = (value: unknown): value is GhCheck =>
	isRecord(value) &&
	typeof value.name === "string" &&
	typeof value.bucket === "string" &&
	(value.link === undefined ||
		value.link === null ||
		typeof value.link === "string") &&
	(value.description === undefined ||
		value.description === null ||
		typeof value.description === "string")

export const parseChecks = (json: string): GhCheck[] => {
	const checks: unknown = JSON.parse(json)
	if (
		!Array.isArray(checks) ||
		!checks.every((value: unknown) => isCheck(value))
	) {
		throw new TypeError("Invalid GitHub checks")
	}
	return checks
}

const pullRequest = (data: unknown): Record<string, unknown> | null => {
	const repository = asRecord(asRecord(data)?.repository)
	return asRecord(repository?.pullRequest)
}

export const parseComments = (
	json: string,
	connection: "comments" | "reviews",
): GhComment[] => {
	const pages: unknown = JSON.parse(json)
	if (!Array.isArray(pages)) throw new TypeError(`Invalid GitHub ${connection}`)
	return pages.flatMap((page: unknown) => {
		const pr = pullRequest(asRecord(page)?.data)
		const nodes = asRecord(pr?.[connection])?.nodes
		if (
			!Array.isArray(nodes) ||
			!nodes.every((value: unknown) => isComment(value))
		) {
			throw new TypeError(`Invalid GitHub ${connection}`)
		}
		return nodes
	})
}

export const parsePullRequest = (json: string): PullRequest => {
	const data = asRecord(asRecord(JSON.parse(json))?.data)
	const viewer = asRecord(data?.viewer)?.login
	const pr = pullRequest(data)
	if (!pr) throw new Error("The pull request review data is unavailable.")
	const { title, baseRefName: base } = pr
	const reviews = asRecord(pr.reviewThreads)
	const nodes = reviews?.nodes
	if (
		!isComment(pr) ||
		typeof title !== "string" ||
		typeof base !== "string" ||
		typeof viewer !== "string"
	) {
		throw new TypeError("Invalid GitHub pull request")
	}
	if (
		!Array.isArray(nodes) ||
		!nodes.every((value: unknown) => isThread(value))
	) {
		throw new TypeError("Invalid GitHub review threads")
	}
	return {
		author: pr.author,
		base,
		body: pr.body,
		threads: nodes.filter((thread) => !thread.isResolved),
		threadsTruncated: Boolean(asRecord(reviews?.pageInfo)?.hasNextPage),
		title,
		viewer,
	}
}
