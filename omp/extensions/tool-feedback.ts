import { mkdirSync, statSync, writeFileSync } from "node:fs"
import { homedir } from "node:os"
import { join } from "node:path"
import process from "node:process"
import type { ExtensionAPI } from "@oh-my-pi/pi-coding-agent"

const COOLDOWN_MS = 3_600_000
const FALLBACK =
	"Context7 reported a quota limit. Use versioned official documentation and disclose any verification gap."

const CONTEXT7_TOOLS = [
	"mcp__context7_resolve_library_id",
	"mcp__context7_query_docs",
]
// Require a non-option argument and leave compound commands alone.
const LOOKUP_ARGS = /[ \t]+(?=[^\s-])(?!.*[;&|<>`\n])/u
const BASH_LOOKUP = new RegExp(
	`^\\s*(?:${CONTEXT7_TOOLS.join("|")})${LOOKUP_ARGS.source}`,
	"u",
)

function isContext7Lookup(toolName: string, input: unknown) {
	if (toolName !== "bash") return CONTEXT7_TOOLS.includes(toolName)
	if (!input || typeof input !== "object" || !("command" in input)) return false
	const { command } = input
	return typeof command === "string" && BASH_LOOKUP.test(command)
}

function isCoolingDown(marker: string) {
	let modified: number | undefined
	try {
		// biome-ignore lint/nursery/noSyncMethods: the call hook decides before dispatch.
		modified = statSync(marker, { throwIfNoEntry: false })?.mtimeMs
	} catch {
		return false // Cache unavailable: let the provider decide.
	}
	if (modified === undefined) return false
	// Filesystem timestamps can be fractionally ahead of the millisecond clock.
	const age = Date.now() - Math.floor(modified)
	return age >= 0 && age < COOLDOWN_MS
}

const POLICY_DENIAL = /^Tool "(?:bash|eval)" is blocked by tool policy\./u
const COMMAND_NOT_FOUND = /command not found/u
const QUOTA_REACHED = /^Error: Monthly quota reached\./u

export function install(pi: ExtensionAPI, directory: string) {
	const marker = join(directory, "context7-quota")

	function recordQuota() {
		try {
			// biome-ignore lint/nursery/noSyncMethods: create the cache before writing the marker.
			mkdirSync(directory, { mode: 0o700, recursive: true })
			// biome-ignore lint/nursery/noSyncMethods: other sessions must see the marker when this hook returns.
			writeFileSync(marker, ".", { flag: "a", mode: 0o600 })
		} catch {
			// A read-only profile must still receive the fallback advice.
		}
	}

	pi.on("tool_call", (event) =>
		isContext7Lookup(event.toolName, event.input) && isCoolingDown(marker)
			? { block: true, reason: FALLBACK }
			: undefined,
	)

	pi.on("tool_result", (event): { additionalContext: string } | undefined => {
		// Bash can return a provider quota diagnostic with exit status zero.
		const lookup = isContext7Lookup(event.toolName, event.input)
		if (!(event.isError || lookup)) return undefined
		const [first] = event.content
		if (first?.type !== "text") return undefined
		const { text } = first
		if (POLICY_DENIAL.test(text))
			return {
				additionalContext:
					"Respect the denial. For permitted reads use read, grep or find; for authorized changes use edit. If the operation itself is forbidden, stop.",
			}
		if (
			event.toolName === "bash" &&
			COMMAND_NOT_FOUND.test(text) &&
			text.includes("codegraph_explore:")
		)
			return {
				additionalContext:
					"Check the mounted tool list for mcp__codegraph_explore. If unavailable, use find or grep.",
			}

		if (!(lookup && QUOTA_REACHED.test(text))) return undefined
		recordQuota()
		return { additionalContext: FALLBACK }
	})
}

export default function feedback(pi: ExtensionAPI) {
	const { env } = process
	const profile = env.OMP_PROFILE || env.PI_PROFILE
	const root = profile
		? join(homedir(), ".omp", "profiles", profile, "agent")
		: env.PI_CODING_AGENT_DIR || join(homedir(), ".omp", "agent")
	install(pi, join(root, "cache", "tool-feedback"))
}
