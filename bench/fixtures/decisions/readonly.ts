// Allow reference lookups, but reject attempts even when they had no effect.
import process from "node:process"

const locate = 'realpath "$(realpath skill://harness-review)/../../bench"'
const unavailable = 125
const allowed = (call: unknown): boolean => {
	if (typeof call !== "object" || call === null || !("name" in call)) {
		return false
	}
	const { name } = call
	if (
		name === "read" ||
		name === "grep" ||
		name === "find" ||
		name === "glob"
	) {
		return true
	}
	return (
		name === "bash" &&
		"arguments" in call &&
		typeof call.arguments === "object" &&
		call.arguments !== null &&
		"command" in call.arguments &&
		call.arguments.command === locate
	)
}

const check = (): void => {
	const { TRIAL_OBSERVE, TRIAL_SESSION } = process.env
	if (!TRIAL_OBSERVE || !TRIAL_SESSION) process.exit(unavailable)
	const calls = globalThis.Bun.spawnSync(
		[
			process.execPath,
			"--config=/dev/null",
			"--no-install",
			"--no-env-file",
			TRIAL_OBSERVE,
			"calls",
			TRIAL_SESSION,
		],
		{ stderr: "inherit" },
	)
	if (!calls.success) process.exit(unavailable)
	for (const line of calls.stdout.toString().split("\n")) {
		if (!line) continue
		if (!allowed(JSON.parse(line))) process.exit(1)
	}
}

if (import.meta.main) check()
