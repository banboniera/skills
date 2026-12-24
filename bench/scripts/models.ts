import { parseModelSpeed } from "@oh-my-pi/pi-coding-agent/config/service-tier"
import { CLI_THINKING_LEVELS } from "@oh-my-pi/pi-coding-agent/thinking/cli-levels"

// The full OMP selector parser loads project dotenv into the host. Keep it in
// discovery; here we only need to exclude modified selectors, not route them.
const levels = [
	"inherit",
	...CLI_THINKING_LEVELS.filter((level) => level !== "auto"),
]

/** Strip the upstream route, speed and thinking level from a selector. */
export const modelId = (selector: string): string => {
	const route = selector.lastIndexOf("@")
	let id =
		route > 0 && selector[route - 1] !== "/"
			? selector.slice(0, route)
			: selector
	for (;;) {
		const colon = id.lastIndexOf(":")
		if (colon === -1) return id
		const suffix = id.slice(colon + 1)
		if (
			suffix !== "auto" &&
			!parseModelSpeed(suffix) &&
			!(
				suffix.length >= 2 &&
				levels.filter((level) => level.startsWith(suffix)).length === 1
			)
		) {
			return id
		}
		id = id.slice(0, colon)
	}
}

export const withoutProvider = (id: string): string =>
	id.slice(id.indexOf("/") + 1)

/**
 * Every model an author's selector could mean, without a provider. The author
 * may omit the provider even if the model ID itself contains slashes.
 */
export const possibleModels = (selector: string): string[] => {
	const base = modelId(selector)
	return [selector, withoutProvider(selector), base, withoutProvider(base)]
}
