import { statSync } from "node:fs"
import { join } from "node:path"

import { getAgentDir } from "@oh-my-pi/pi-utils/dirs"

import type { ExtensionAPI } from "@oh-my-pi/pi-coding-agent"

const COOLDOWN_MS = 3_600_000
const FALLBACK =
	"Context7 reported a quota limit. Use versioned official documentation and disclose any verification gap."

// Tool commands run inside bash emit their own events under the MCP tool name.
const TOOL_PREFIX = "mcp__context7_"

export const install = (
	pi: Pick<ExtensionAPI, "on">,
	// The file's mtime shares the cooldown across sessions and subagents.
	marker: string,
): void => {
	pi.on("tool_call", (event) =>
		event.toolName.startsWith(TOOL_PREFIX) &&
		Date.now() - (statSync(marker, { throwIfNoEntry: false })?.mtimeMs ?? 0) <
			COOLDOWN_MS
			? { block: true, reason: FALLBACK }
			: undefined,
	)

	pi.on(
		"tool_result",
		async (event): Promise<{ additionalContext: string } | undefined> => {
			const [first] = event.content
			if (
				!event.toolName.startsWith(TOOL_PREFIX) ||
				first?.type !== "text" ||
				!first.text.startsWith("Error: Monthly quota reached.")
			) {
				return undefined
			}
			await Bun.write(marker, ".")
			return { additionalContext: FALLBACK }
		},
	)
}

export default function feedback(pi: ExtensionAPI): void {
	install(pi, join(getAgentDir(), "cache", "tool-feedback", "context7-quota"))
}
