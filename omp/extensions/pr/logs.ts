const LOG_LINES = 60
const LOG_CHARS = 6000
const LOG_CONTEXT_BEFORE = 40
const LOG_CONTEXT_AFTER = 3

const RUNNER_PREFIX = /^[^\t]*\t[^\t]*\t(?=\uFEFF?\d{4}-\d\d-\d\dT)/u
const TIMESTAMP = /^\uFEFF?\d{4}-\d\d-\d\dT[\d:.]+Z ?/u
// eslint-disable-next-line no-control-regex -- ANSI color sequences start with ESC.
const COLOR_CODE = /(?:\u001B|\^\[)\[[0-9;]*m/gu
const ACTION_MARKER = /^##\[(?:start|end)-action\b/u
const STEP_HEADER = "##[group]Run "
const ERROR_MARKER = "##[error]"
const PYTHON_CARETS = /^\s*[~^]+\s*$/u
const PYTHON_FRAME = /^\s*File "/u
const SOURCE_LINE = /^\s{4,}\S/u
const LIBRARY_FRAME =
	/^\s*(?:\[[^\]]+\] *)?(?:at .*(?:node_modules|node:internal)|File ".*(?:site-packages|\/lib\/python\d))/u

const logLines = (log: string): string[] => {
	const lines = log
		.trimEnd()
		.split("\n")
		.map((line) =>
			line
				.replace(RUNNER_PREFIX, "")
				.replace(TIMESTAMP, "")
				.replace(COLOR_CODE, ""),
		)
		.filter((line) => !ACTION_MARKER.test(line))
	const cleanup = lines.findIndex((line) =>
		line.startsWith("Post job cleanup."),
	)
	return cleanup === -1 ? lines : lines.slice(0, cleanup)
}

// Python indents source lines more deeply than their frame.
const lastSourceLine = (lines: string[], frame: number): number => {
	let i = frame
	let next = lines[i + 1]
	while (
		next !== undefined &&
		SOURCE_LINE.test(next) &&
		!PYTHON_FRAME.test(next)
	) {
		i++
		next = lines[i + 1]
	}
	return i
}

// Skip the echoed command, shell and env only for a complete header without errors.
const lastHeaderLine = (lines: string[], start: number): number => {
	for (let i = start; i < lines.length; i += 1) {
		const line = lines[i]
		if (line?.startsWith("##[endgroup]")) return i
		if (line?.includes(ERROR_MARKER)) break
	}
	return start
}

// Dependency and runtime frames rarely locate the bug.
const logBody = (lines: string[]): string[] => {
	const body: string[] = []
	let i = 0
	for (let line = lines[i]; line !== undefined; line = lines[++i]) {
		if (LIBRARY_FRAME.test(line)) {
			if (body.at(-1) !== "    ...") body.push("    ...")
			if (PYTHON_FRAME.test(line)) i = lastSourceLine(lines, i)
		} else if (!PYTHON_CARETS.test(line)) {
			body.push(line)
			if (line.startsWith(STEP_HEADER)) i = lastHeaderLine(lines, i)
		}
	}
	return body
}

const keptLines = (body: string[]): string[] => {
	const result: string[] = []
	let step = 0
	let next = 0
	for (const [index, line] of body.entries()) {
		if (line.startsWith(STEP_HEADER)) step = index
		if (!line.includes(ERROR_MARKER)) continue

		const start = Math.max(step, index - LOG_CONTEXT_BEFORE)
		if (next > 0 && start > next) result.push("...")
		next = Math.max(next, start)
		while (next <= index + LOG_CONTEXT_AFTER) {
			const context = body[next]
			if (context === undefined) break
			if (next > index && context.startsWith(STEP_HEADER)) break
			result.push(context)
			next++
		}
	}
	return result.length > 0 ? result : body.slice(-LOG_LINES)
}

export const trimLog = (log: string): string => {
	const text = keptLines(logBody(logLines(log))).join("\n")
	return text.length > LOG_CHARS ? text.slice(-LOG_CHARS) : text
}
