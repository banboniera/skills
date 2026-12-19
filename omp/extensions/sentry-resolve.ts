import { errorMessage } from "@oh-my-pi/pi-utils/type-guards"

import type { ExtensionAPI } from "@oh-my-pi/pi-coding-agent"

export type SentryTarget =
	| { kind: "list"; url: string; searchArgs: Record<string, string | number> }
	| { kind: "issue"; url: string; organization: string }

// `search_issues` limits; omitted URL filters use the issue stream's defaults.
const ISSUE_LIMIT = 100
const PERIODS = ["1h", "24h", "7d", "14d", "30d", "90d"]
const SORTS = ["date", "freq", "new", "user", "recommended"]
const DEFAULTS = {
	query: "is:unresolved issue.priority:[high, medium]",
	sort: "recommended",
	statsPeriod: "14d",
}
const USAGE =
	"Usage: /sentry-resolve https://ORG.sentry.io/issues/?project=PROJECT_ID (an issue list) or https://ORG.sentry.io/issues/ISSUE_ID/"

const WHITESPACE = /\s/u
const ORGANIZATION_PATH =
	/^\/organizations\/(?<organization>[a-z0-9][a-z0-9-]*)(?<rest>\/.*)$/u
const ORGANIZATION_HOST = /^(?<organization>[a-z0-9][a-z0-9-]*)\.sentry\.io$/u
const FEEDBACK_PATH = /^\/issues\/feedback(?:\/|$)/u
const ISSUE_PATH =
	/^\/issues\/(?<issue>[A-Za-z0-9-]+)(?:\/events\/[A-Za-z0-9-]+)?\/?$/u
const ISSUE_LIST_PATH = /^\/issues\/?$/u
const PROJECT_ID = /^[1-9]\d*$/u
const ENVIRONMENT_SYNTAX = /[\s,[\]"]/u

const parseUrl = (args: string): URL => {
	const input = args.trim()
	const url = WHITESPACE.test(input) ? null : URL.parse(input)
	if (url?.protocol !== "https:" || url.username || url.password || url.port) {
		throw new Error(USAGE)
	}
	return url
}

const organizationPath = (url: URL): { organization: string; rest: string } => {
	const path =
		url.hostname === "sentry.io"
			? ORGANIZATION_PATH.exec(url.pathname)?.groups
			: undefined
	const organization =
		path?.organization ??
		ORGANIZATION_HOST.exec(url.hostname)?.groups?.organization
	if (!organization) throw new Error(USAGE)
	return { organization, rest: path?.rest ?? url.pathname }
}

const assertSingleValues = (params: URLSearchParams): void => {
	for (const key of ["project", "query", "sort", "statsPeriod"]) {
		const values = params.getAll(key)
		if (values.length > 1 || values[0]?.trim() === "") {
			throw new Error(`The URL must have at most one non-empty ${key} value.`)
		}
	}
}

const projectId = (params: URLSearchParams): string => {
	const project = params.get("project")
	if (!project || !PROJECT_ID.test(project)) {
		throw new Error(
			"Pick exactly one project in Sentry, then copy the URL again.",
		)
	}
	return project
}

const searchPeriod = (params: URLSearchParams): string => {
	if (params.has("start") || params.has("end")) {
		throw new Error(
			`The Sentry MCP cannot search an absolute date range; pick one of ${PERIODS.join(", ")}.`,
		)
	}
	const period = params.get("statsPeriod") ?? DEFAULTS.statsPeriod
	if (!PERIODS.includes(period)) {
		throw new Error(
			`The Sentry MCP cannot search the period ${period}; pick one of ${PERIODS.join(", ")}.`,
		)
	}
	return period
}

const searchSort = (params: URLSearchParams): string => {
	const sort = params.get("sort") ?? DEFAULTS.sort
	if (!SORTS.includes(sort)) {
		throw new Error(
			`The Sentry MCP cannot sort by ${sort}; pick one of ${SORTS.join(", ")}.`,
		)
	}
	return sort
}

// `search_issues` accepts environment only in the query.
const searchQuery = (params: URLSearchParams): string => {
	const environments = params.getAll("environment").filter((env) => env.trim())
	if (environments.some((env) => ENVIRONMENT_SYNTAX.test(env))) {
		throw new Error(
			"An environment name in the URL contains whitespace, a comma, a bracket or a quote, which this command can't add to the search query.",
		)
	}
	const query = params.get("query") ?? DEFAULTS.query
	if (environments.length === 0) return query
	const names = environments.join(",")
	return `${query} environment:${environments.length === 1 ? names : `[${names}]`}`
}

const searchArgs = (
	params: URLSearchParams,
	organization: string,
): Record<string, string | number> => {
	assertSingleValues(params)
	const project = projectId(params)
	const period = searchPeriod(params)
	const sort = searchSort(params)
	return {
		limit: ISSUE_LIMIT,
		organizationSlug: organization,
		period,
		projectSlugOrId: project,
		query: searchQuery(params),
		sort,
	}
}

export const parseSentryTarget = (args: string): SentryTarget => {
	const url = parseUrl(args)
	const { organization, rest } = organizationPath(url)
	if (FEEDBACK_PATH.test(rest)) {
		throw new Error(
			"This is a feedback page, not a Sentry error issue. Copy an issue or issue-list URL.",
		)
	}
	const issue = ISSUE_PATH.exec(rest)?.groups?.issue
	if (issue) {
		return {
			kind: "issue",
			organization,
			url: `https://${organization}.sentry.io/issues/${issue}/`,
		}
	}
	if (!ISSUE_LIST_PATH.test(rest)) throw new Error(USAGE)
	return {
		kind: "list",
		searchArgs: searchArgs(url.searchParams, organization),
		url: url.href,
	}
}

export const buildPrompt = (template: string, target: SentryTarget): string => {
	const scope =
		target.kind === "issue"
			? `Work on the single Sentry issue ${target.url} (organization \`${target.organization}\`).`
			: `Work on every issue that \`search_issues\` returns for these arguments, which reproduce the filters of ${target.url}; pass them exactly as written:\n\n\`\`\`json\n${JSON.stringify(target.searchArgs)}\n\`\`\`\n\nThe search returns at most ${ISSUE_LIMIT} issues. If it returns ${ISSUE_LIMIT}, more may exist: say so in the report.`
	return `${scope}\n\n${template}`
}

export default function sentryResolve(pi: ExtensionAPI): void {
	pi.registerCommand("sentry-resolve", {
		description:
			"Judge Sentry issues against the code, fix the real ones locally, update their status in Sentry. No commit.",
		handler: async (args, ctx) => {
			try {
				const target = parseSentryTarget(args)
				const template = await Bun.file(
					new URL("sentry-resolve.md", import.meta.url),
				).text()
				await pi.sendUserMessage(buildPrompt(template.trim(), target))
			} catch (error) {
				ctx.ui.notify(errorMessage(error), "error")
			}
		},
	})
}
