import { asRecord, isRecord } from "@oh-my-pi/pi-utils/type-guards"

export type GhCheck = {
	name: string
	bucket: string
	link?: string | null
	description?: string | null
}
export type GhAuthor = {
	login?: string
	is_bot?: boolean
	__typename?: string
} | null
export type GhComment = Record<string, unknown> & {
	author?: GhAuthor
	body?: string | null
}
export type GhThread = {
	id: string
	isResolved: boolean
	isOutdated: boolean
	path: string
	line: number | null
	comments: { nodes: (GhComment & { databaseId: number })[] }
}
export type GhView = {
	title?: string
	baseRefName?: string
	comments?: GhComment[]
	reviews?: GhComment[]
} & GhComment

const isAuthor = (author: unknown): author is GhAuthor | undefined =>
	author === null ||
	author === undefined ||
	(isRecord(author) &&
		(author.login === undefined || typeof author.login === "string") &&
		(author.__typename === undefined ||
			typeof author.__typename === "string") &&
		(author.is_bot === undefined || typeof author.is_bot === "boolean"))

const isComment = (value: unknown): value is GhComment =>
	isRecord(value) &&
	isAuthor(value.author) &&
	(value.body === undefined ||
		value.body === null ||
		typeof value.body === "string")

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

const optionalComments = (value: unknown): value is GhComment[] | undefined =>
	value === undefined ||
	(Array.isArray(value) && value.every((item: unknown) => isComment(item)))

export const parseView = (json: string): GhView => {
	const view: unknown = JSON.parse(json)
	if (
		!isComment(view) ||
		(view.title !== undefined && typeof view.title !== "string") ||
		(view.baseRefName !== undefined && typeof view.baseRefName !== "string") ||
		!optionalComments(view.comments) ||
		!optionalComments(view.reviews)
	) {
		throw new TypeError("Invalid GitHub pull request")
	}
	return view
}

const pullRequest = (data: unknown): Record<string, unknown> | null => {
	const repository = asRecord(asRecord(data)?.repository)
	return asRecord(repository?.pullRequest)
}

export const parseAuthors = (json: string, connection: string): GhAuthor[] => {
	const pages: unknown = JSON.parse(json)
	if (!Array.isArray(pages)) throw new TypeError("Invalid GitHub author pages")
	return pages.flatMap((page: unknown) => {
		const pr = pullRequest(asRecord(page)?.data)
		const nodes = asRecord(pr?.[connection])?.nodes ?? []
		if (!Array.isArray(nodes)) throw new TypeError("Invalid GitHub authors")
		return nodes.map((node: unknown) => {
			if (!isRecord(node) || !isAuthor(node.author)) {
				throw new TypeError("Invalid GitHub author")
			}
			return node.author ?? null
		})
	})
}

export type ReviewData = {
	viewer: string
	threads: GhThread[]
	threadsTruncated: boolean
}

export const parseThreads = (json: string): ReviewData => {
	const data = asRecord(asRecord(JSON.parse(json))?.data)
	const reviews = asRecord(pullRequest(data)?.reviewThreads)
	if (!reviews) throw new Error("The pull request review data is unavailable.")
	const nodes = reviews.nodes ?? []
	if (
		!Array.isArray(nodes) ||
		!nodes.every((value: unknown) => isThread(value))
	) {
		throw new TypeError("Invalid GitHub review threads")
	}
	const login = asRecord(data?.viewer)?.login
	return {
		viewer: typeof login === "string" ? login : "",
		threads: nodes.filter(
			(thread) => !thread.isResolved && thread.comments.nodes.length > 0,
		),
		threadsTruncated: Boolean(asRecord(reviews.pageInfo)?.hasNextPage),
	}
}
