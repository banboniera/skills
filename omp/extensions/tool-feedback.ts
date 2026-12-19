import { mkdirSync, statSync, writeFileSync } from "node:fs"
import { homedir } from "node:os"
import { join } from "node:path"
import process from "node:process"

import type { ExtensionAPI } from "@oh-my-pi/pi-coding-agent"

const COOLDOWN_MS = 3_600_000
const PRIVATE_DIR = 0o700
const PRIVATE_FILE = 0o600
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

const isContext7Lookup = (toolName: string, input: unknown): boolean => {
	if (toolName !== "bash") return CONTEXT7_TOOLS.includes(toolName)
	if (input === null || typeof input !== "object" || !("command" in input)) {
		return false
	}
	const { command } = input
	return typeof command === "string" && BASH_LOOKUP.test(command)
}

const isCoolingDown = (marker: string): boolean => {
	try {
		const modified = statSync(marker, { throwIfNoEntry: false })?.mtimeMs
		if (modified === undefined) return false
		// Filesystem timestamps can be fractionally ahead of the millisecond clock.
		const age = Date.now() - Math.floor(modified)
		return age >= 0 && age < COOLDOWN_MS
	} catch {
		// Cache unavailable: let the provider decide.
		return false
	}
}

const POLICY_DENIAL = /^Tool "(?:bash|eval)" is blocked by tool policy\./u

const recordQuota = (directory: string, marker: string): void => {
	try {
		mkdirSync(directory, { mode: PRIVATE_DIR, recursive: true })
		// Other sessions must see the marker when this hook returns.
		writeFileSync(marker, ".", { flag: "a", mode: PRIVATE_FILE })
	} catch {
		// A read-only profile must still receive the fallback advice.
	}
}

export const install = (
	pi: Pick<ExtensionAPI, "on">,
	directory: string,
): void => {
	const marker = join(directory, "context7-quota")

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
		if (POLICY_DENIAL.test(text)) {
			return {
				additionalContext:
					"Respect the denial. For permitted reads use read, grep or find; for authorized changes use edit. If the operation itself is forbidden, stop.",
			}
		}
		if (
			event.toolName === "bash" &&
			text.includes("command not found") &&
			text.includes("codegraph_explore:")
		) {
			return {
				additionalContext:
					"Check the mounted tool list for mcp__codegraph_explore. If unavailable, use find or grep.",
			}
		}

		if (!(lookup && text.startsWith("Error: Monthly quota reached."))) {
			return undefined
		}
		recordQuota(directory, marker)
		return { additionalContext: FALLBACK }
	})
}

export default function feedback(pi: ExtensionAPI): void {
	const { env } = process
	const profile = env.OMP_PROFILE || env.PI_PROFILE
	const root = profile
		? join(homedir(), ".omp", "profiles", profile, "agent")
		: env.PI_CODING_AGENT_DIR || join(homedir(), ".omp", "agent")
	install(pi, join(root, "cache", "tool-feedback"))
}
