const LOG_LINES = 60
const LOG_CHARS = 6000
const LOG_CONTEXT_BEFORE = 40
const LOG_CONTEXT_AFTER = 3

const RUNNER_PREFIX = /^[^\t]*\t[^\t]*\t(?=\uFEFF?\d{4}-\d\d-\d\dT)/u
const TIMESTAMP = /^\uFEFF?\d{4}-\d\d-\d\dT[\d:.]+Z ?/u
// eslint-disable-next-line no-control-regex -- ANSI color sequences start with ESC.
const COLOR_CODE = /(?:\u001B|\^\[)\[[0-9;]*m/gu
const ACTION_MARKER = /^##\[(?:start|end)-action\b/u
const STEP_START = /^(?:##\[group\]Run |Post job cleanup\.)/u
const ERROR_MARKER = "##[error]"
const JS_LIBRARY = /^\s*(?:\[[^\]]+\] *)?at .*(?:node_modules|node:internal)/u
const PYTHON_LIBRARY = /^\s*File ".*(?:site-packages|\/lib\/python\d)/u
const PYTHON_SOURCE = /^\s{4,}(?!File ")\S/u

// Keep the command but omit its shell and environment when the header is complete.
const logBody = (log: string): string[] => {
	const body: string[] = []
	let header = 0
	let pythonFrame = -1
	let jsFrame = false
	for (const raw of log.trimEnd().split("\n")) {
		const line = raw
			.replace(RUNNER_PREFIX, "")
			.replace(TIMESTAMP, "")
			.replace(COLOR_CODE, "")
		if (ACTION_MARKER.test(line)) continue
		// JS lists the innermost frame first; Python lists it last.
		const error = line.includes(ERROR_MARKER)
		if (!error && JS_LIBRARY.test(line)) {
			pythonFrame = -1
			if (!jsFrame) body.push(line)
			else if (body.at(-1) !== "    ...") body.push("    ...")
			jsFrame = true
			continue
		}
		jsFrame = false
		if (!error && PYTHON_LIBRARY.test(line)) {
			if (pythonFrame >= 0) {
				body.length = pythonFrame
				body.push("    ...")
			} else pythonFrame = body.length
		} else if (error || !PYTHON_SOURCE.test(line)) pythonFrame = -1
		if (header > 0 && line.startsWith("##[endgroup]")) {
			body.length = header
			header = 0
			continue
		}
		body.push(line)
		if (error) header = 0
		else if (line.startsWith("##[group]Run ")) header = body.length
	}
	return body
}

const keptLines = (body: string[]): string[] => {
	const result: string[] = []
	let step = 0
	let next = 0
	for (const [index, line] of body.entries()) {
		if (STEP_START.test(line)) step = index
		if (!line.includes(ERROR_MARKER)) continue

		const start = Math.max(step, index - LOG_CONTEXT_BEFORE)
		if (next > 0 && start > next) result.push("...")
		next = Math.max(next, start)
		while (next <= index + LOG_CONTEXT_AFTER) {
			const context = body[next]
			if (context === undefined) break
			if (next > index && STEP_START.test(context)) break
			result.push(context)
			next++
		}
	}
	return result.length > 0 ? result : body.slice(-LOG_LINES)
}

export const trimLog = (log: string): string =>
	keptLines(logBody(log)).join("\n").slice(-LOG_CHARS)
