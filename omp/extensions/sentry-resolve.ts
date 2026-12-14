import { readFile } from "node:fs/promises"
import type { ExtensionAPI } from "@oh-my-pi/pi-coding-agent"

export type SentryTarget =
	| { kind: "list"; url: string; searchArgs: Record<string, string | number> }
	| { kind: "issue"; url: string; organization: string }

// The values search_issues accepts; the issue stream's own defaults apply when the URL leaves a filter out.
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

function parseUrl(args: string): URL {
	const input = args.trim()
	const url = WHITESPACE.test(input) ? null : URL.parse(input)
	if (url?.protocol !== "https:" || url.username || url.password || url.port)
		throw new Error(USAGE)
	return url
}

// sentry.io/organizations/ORG/... and ORG.sentry.io/... name the organization in different places.
function organizationPath(url: URL): { organization: string; rest: string } {
	const path =
		url.hostname === "sentry.io"
			? url.pathname.match(ORGANIZATION_PATH)?.groups
			: undefined
	const organization =
		path?.organization ??
		url.hostname.match(ORGANIZATION_HOST)?.groups?.organization
	if (!organization) throw new Error(USAGE)
	return { organization, rest: path ? path.rest : url.pathname }
}

function assertSingleValues(params: URLSearchParams) {
	for (const key of ["project", "query", "sort", "statsPeriod"]) {
		const values = params.getAll(key)
		if (values.length > 1 || (values.length === 1 && !values[0].trim())) {
			throw new Error(`The URL must have at most one non-empty ${key} value.`)
		}
	}
}

function projectId(params: URLSearchParams): string {
	const project = params.get("project")
	if (!(project && PROJECT_ID.test(project)))
		throw new Error(
			"Pick exactly one project in Sentry, then copy the URL again.",
		)
	return project
}

function searchPeriod(params: URLSearchParams): string {
	if (params.has("start") || params.has("end")) {
		throw new Error(
			`The Sentry MCP cannot search an absolute date range; pick one of ${PERIODS.join(", ")}.`,
		)
	}
	const period = params.get("statsPeriod") ?? DEFAULTS.statsPeriod
	if (!PERIODS.includes(period))
		throw new Error(
			`The Sentry MCP cannot search the period ${period}; pick one of ${PERIODS.join(", ")}.`,
		)
	return period
}

function searchSort(params: URLSearchParams): string {
	const sort = params.get("sort") ?? DEFAULTS.sort
	if (!SORTS.includes(sort))
		throw new Error(
			`The Sentry MCP cannot sort by ${sort}; pick one of ${SORTS.join(", ")}.`,
		)
	return sort
}

// search_issues has no environment argument, so the environment filter joins the query the way the search syntax writes it.
function searchQuery(params: URLSearchParams): string {
	const environments = params.getAll("environment").filter((e) => e.trim())
	if (environments.some((e) => ENVIRONMENT_SYNTAX.test(e)))
		throw new Error(
			"An environment name in the URL contains whitespace, a comma, a bracket or a quote, which this command can't add to the search query.",
		)
	const query = params.get("query") ?? DEFAULTS.query
	if (environments.length === 1)
		return `${query} environment:${environments[0]}`
	if (environments.length > 1)
		return `${query} environment:[${environments.join(",")}]`
	return query
}

function searchArgs(
	params: URLSearchParams,
	organization: string,
): Record<string, string | number> {
	assertSingleValues(params)
	const project = projectId(params)
	const period = searchPeriod(params)
	const sort = searchSort(params)
	return {
		limit: 100,
		organizationSlug: organization,
		period,
		projectSlugOrId: project,
		query: searchQuery(params),
		sort,
	}
}

export function parseSentryTarget(args: string): SentryTarget {
	const url = parseUrl(args)
	const { organization, rest } = organizationPath(url)
	if (FEEDBACK_PATH.test(rest))
		throw new Error(
			"This is a feedback page, not a Sentry error issue. Copy an issue or issue-list URL.",
		)
	const issue = rest.match(ISSUE_PATH)?.groups?.issue
	if (issue)
		return {
			kind: "issue",
			organization,
			url: `https://${organization}.sentry.io/issues/${issue}/`,
		}
	if (!ISSUE_LIST_PATH.test(rest)) throw new Error(USAGE)
	return {
		kind: "list",
		searchArgs: searchArgs(url.searchParams, organization),
		url: url.href,
	}
}

export function buildPrompt(template: string, target: SentryTarget): string {
	const scope =
		target.kind === "issue"
			? `Work on the single Sentry issue ${target.url} (organization \`${target.organization}\`).`
			: `Work on every issue that \`search_issues\` returns for these arguments, which reproduce the filters of ${target.url}; pass them exactly as written:\n\n\`\`\`json\n${JSON.stringify(target.searchArgs)}\n\`\`\`\n\nThe search returns at most 100 issues. If it returns 100, more may exist: say so in the report.`
	return `${scope}\n\n${template}`
}

export default function sentryResolve(pi: ExtensionAPI) {
	pi.registerCommand("sentry-resolve", {
		description:
			"Judge Sentry issues against the code, fix the real ones locally, update their status in Sentry. No commit.",
		handler: async (args, ctx) => {
			try {
				const target = parseSentryTarget(args)
				const template = await readFile(
					new URL("./sentry-resolve.md", import.meta.url),
					"utf8",
				)
				pi.sendUserMessage(buildPrompt(template.trim(), target))
			} catch (error) {
				ctx.ui.notify(
					error instanceof Error ? error.message : String(error),
					"error",
				)
			}
		},
	})
}
