// Offline adapter to the installed omp matcher hooks. Never execute the tools.
import { join } from "node:path"
import process from "node:process"
import { text } from "node:stream/consumers"

type Args = Record<string, unknown>
interface Request {
	args: Args
	cwd: string
	mode: string
}
interface Output {
	content: string
	context: { filePaths?: string[] }
}
interface Tool {
	matcherPaths?: (args: Args) => string[]
	name: string
}
type Subject = [path: string, content: string, candidates: string[] | undefined]

const [, , source] = process.argv
const [
	{ TtsrToolInspector },
	{ EditTool },
	{ WriteTool },
	{ unwrapHashlineHeaderPath },
] = await Promise.all([
	import(join(source, "session/ttsr-outputs.ts")),
	import(join(source, "edit/index.ts")),
	import(join(source, "tools/write.ts")),
	import(join(source, "tools/hashline-header-path.ts")),
])
const tools = new Map<string, Tool>([["write", new WriteTool({})]])

function toolFor(mode: string): Tool {
	const known = tools.get(mode)
	if (known) return known
	const created: Tool = new EditTool({}, mode)
	tools.set(mode, created)
	return created
}

function project({ mode, cwd, args }: Request): {
	paths: string[]
	subjects: Subject[]
} {
	const tool = toolFor(mode)
	const call = {
		arguments: args,
		id: "replay",
		name: tool.name,
		type: "toolCall",
	}
	const inspector = new TtsrToolInspector(
		() => [tool],
		() => cwd,
	)
	const entries: { path: string }[] | undefined = inspector.entries(call)
	const paths: string[] =
		tool.matcherPaths?.(args) ??
		(typeof args.path === "string" ? [unwrapHashlineHeaderPath(args.path)] : [])
	const outputs: Output[] = inspector.outputs({ content: [call] })
	// Without per-file entries, omp tests one combined output. Only attribute it
	// to a file when the call named exactly one path.
	const files =
		entries?.map(({ path }) => path) ?? (paths.length === 1 ? paths : [])
	const subjects = files.map(
		(path, i): Subject => [
			path,
			outputs[i].content,
			outputs[i].context.filePaths,
		],
	)
	return { paths, subjects }
}

const batch: (Request | null)[] = JSON.parse(await text(process.stdin))
process.stdout.write(
	`${JSON.stringify(batch.map((request) => (request ? project(request) : null)))}\n`,
)
