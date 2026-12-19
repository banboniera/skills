import { basename, dirname } from "node:path"
import process from "node:process"

import { normalizeModelPatternList } from "@oh-my-pi/pi-coding-agent/config/model-resolver"
import {
	MAX_THINKING_SUFFIX_OPTIONS,
	parseModelString,
} from "@oh-my-pi/pi-coding-agent/config/model-selector"
import { Settings } from "@oh-my-pi/pi-coding-agent/config/settings"
import { initializeWithSettings } from "@oh-my-pi/pi-coding-agent/discovery"
import {
	cfgDisabledExtensions,
	cfgExtensions,
	cfgSkills,
} from "@oh-my-pi/pi-coding-agent/extensibility/settings"
import { loadSkills } from "@oh-my-pi/pi-coding-agent/extensibility/skills"
import {
	cfgTaskAgentModelOverrides,
	cfgTaskStructured,
} from "@oh-my-pi/pi-coding-agent/task/settings"
import {
	resolveEffectiveSubagentPolicy,
	StructuredSubagentError,
} from "@oh-my-pi/pi-coding-agent/task/structured-subagent"

type Request = {
	model: string
	skill: string | null
	tools: string[] | null
}
const parseRequest = (arg: string | undefined): Request => {
	if (arg === undefined) throw new Error("missing discovery request")
	const value: unknown = JSON.parse(arg)
	if (
		typeof value !== "object" ||
		value === null ||
		!("model" in value) ||
		!("skill" in value) ||
		!("tools" in value)
	) {
		throw new TypeError("invalid discovery request")
	}
	if (
		typeof value.model !== "string" ||
		(value.skill !== null && typeof value.skill !== "string") ||
		(value.tools !== null &&
			(!Array.isArray(value.tools) ||
				!value.tools.every((tool) => typeof tool === "string")))
	) {
		throw new TypeError("invalid discovery request")
	}
	return { model: value.model, skill: value.skill, tools: value.tools }
}
const { model, skill, tools } = parseRequest(process.argv[2])
const cwd = process.cwd()
const settings = await Settings.init({ cwd })
initializeWithSettings(settings)
const mode: "merge" | "explicit-only" =
	tools === null ? "merge" : "explicit-only"
const extensionRoots = {
	configured: cfgExtensions.get(settings),
	configuredLevel: settings.extensionsSourceLevel(),
	explicit: [],
	mode,
}

if (skill) {
	const { skills } = await loadSkills({
		...cfgSkills.get(settings),
		cwd,
		disabledExtensions: cfgDisabledExtensions.get(settings),
		extensionRoots,
	})
	const entry = skills.find((item) => item.filePath === skill)
	const name = basename(dirname(skill))
	if (entry?.name !== name || !entry.description.trim()) {
		throw new Error(`expected a discoverable skill named ${name} at ${skill}`)
	}
}

// Collect the whole billing scope before --model overrides the default role.
const configured = Object.entries(settings.getModelRoles()).filter(
	([, value]) => value,
)
settings.overrideModelRoles({ default: model })
const session = {
	cwd,
	effectiveExtensionRoots: (): typeof extensionRoots => extensionRoots,
	getActiveModelString: (): string => model,
	getSessionFile: (): null => null,
	getSessionSpawns: (): "*" => "*",
	hasUI: false,
	settings,
}

const dispatchable = async (
	agent: string,
	selector: string,
): Promise<boolean> => {
	if (tools !== null && !tools.includes("task")) return false
	try {
		const policy = await resolveEffectiveSubagentPolicy({
			agent,
			assignment: "",
			invocationKind: "task",
			session,
			structured: cfgTaskStructured.get(settings),
		})
		// ModelRole alone includes aliases in fallback chains. Bench requires
		// the single literal selector @<agent>, not just the same model ID.
		const override = normalizeModelPatternList(
			cfgTaskAgentModelOverrides.get(settings)[agent],
		)
		const source =
			override.length > 0
				? override
				: normalizeModelPatternList(policy.agent.model)
		return (
			source.length === 1 &&
			source[0] === `@${agent}` &&
			policy.modelRole === agent &&
			policy.modelOverride?.length === 1 &&
			policy.modelOverride[0] === selector
		)
	} catch (error) {
		if (error instanceof StructuredSubagentError) return false
		throw error
	}
}

const roles = new Map<string, string>()
const models = await Promise.all(
	configured.map(async ([role, value]) => {
		const selector = typeof value === "string" ? value : ""
		const parsed = parseModelString(selector, MAX_THINKING_SUFFIX_OPTIONS)
		if (!parsed?.id || selector.includes(",")) {
			throw new Error(`modelRoles.${role} requires one exact provider/model`)
		}
		const id = `${parsed.provider}/${parsed.id}`
		if (await dispatchable(role, selector)) roles.set(role, id)
		return id
	}),
)
process.stdout.write(
	JSON.stringify({ models, roles: Object.fromEntries(roles) }),
)
