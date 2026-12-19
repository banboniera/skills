import { realpath } from "node:fs/promises"
import { resolve } from "node:path"
import process from "node:process"

import { hasFsCode } from "@oh-my-pi/pi-utils/fs-error"
import { ConcatSink } from "@oh-my-pi/pi-utils/stream"
import { isRecord } from "@oh-my-pi/pi-utils/type-guards"

import type { JsonObject } from "../../../bench/scripts/core.ts"
import type {
	Ask,
	Batch,
	calibrateDevelopment as calibrateFunction,
	grade as gradeFunction,
} from "../../../bench/scripts/results/grade.ts"
import type { Panel } from "./panel.ts"
import type { ExtensionAsyncJobRunContext } from "@oh-my-pi/pi-coding-agent"

const CONCURRENCY = 8

export type PaidOperation = { approval: string } & (
	| { name: "run"; args: string[] }
	| {
			name: "grade" | "calibrate"
			target: string
			panel: Panel
			models: string[]
	  }
)
export type Operation =
	{ name: "inspect" | "compare"; args: string[] } | PaidOperation

const answers = async (
	panel: Panel,
	batch: Batch,
	job: ExtensionAsyncJobRunContext,
): Promise<(JsonObject | null)[]> => {
	const { states } = batch
	const results: (JsonObject | null)[] = []
	for (let offset = 0; offset < states.length; offset += CONCURRENCY) {
		job.signal.throwIfAborted()
		// Progress can cancel the job before the next group starts.
		await job.reportProgress(`${batch.intent}: ${offset}/${states.length}`)
		job.signal.throwIfAborted()
		const group = states.slice(offset, offset + CONCURRENCY)
		const replies = await Promise.all(
			group.map(async (state) => {
				try {
					return await panel.answer(batch, state, job.signal)
				} catch {
					// Provider errors can contain private payloads. Missing items remain unresolved.
					return null
				}
			}),
		)
		job.signal.throwIfAborted()
		results.push(...replies)
	}
	return results
}

export const outputLines = async function* (
	stdout: Bun.ReadableSubprocess["stdout"],
): AsyncGenerator<string> {
	const sink = new ConcatSink()
	const decoder = new TextDecoder("utf-8", { ignoreBOM: true })
	for await (const chunk of stdout) {
		const text = sink.appendAndFlushText(chunk, decoder)
		if (text === undefined) continue
		const lines = text.split(/\r\n?|\n/u)
		// The complete block always ends with a delimiter.
		lines.pop()
		yield* lines
	}
	if (!sink.isEmpty) yield decoder.decode(sink.flush())
}

const readOutput = async (
	stdout: Bun.ReadableSubprocess["stdout"],
	job: ExtensionAsyncJobRunContext,
): Promise<string> => {
	let output = ""
	for await (const line of outputLines(stdout)) {
		job.signal.throwIfAborted()
		output += `${line}\n`
		await job.reportProgress(line)
	}
	return output
}

const cancellation = (
	child: Bun.Subprocess,
	signal: AbortSignal,
): (() => void) => {
	const stop = (): void => {
		// The gateway must stop accepting launches too. Bubblewrap uses --die-with-parent.
		if (!child.pid || child.exitCode !== null || child.signalCode !== null) {
			return
		}
		try {
			process.kill(-child.pid, "SIGTERM")
		} catch (error) {
			if (!hasFsCode(error, "ESRCH")) throw error
		}
	}
	signal.addEventListener("abort", stop, { once: true })
	return (): void => {
		signal.removeEventListener("abort", stop)
		stop()
	}
}

type Grading = {
	grade: typeof gradeFunction
	calibrateDevelopment: typeof calibrateFunction
}
const gradeModule = (mod: unknown): mod is Grading =>
	isRecord(mod) &&
	typeof mod.grade === "function" &&
	typeof mod.calibrateDevelopment === "function"
const gradeRun = async (
	op: Extract<Operation, { panel: Panel }>,
	root: string,
	job: ExtensionAsyncJobRunContext,
): Promise<string> => {
	// OMP may load this extension through a symlink outside the checkout.
	const mod: unknown = await import(resolve(root, "scripts/results/grade.ts"))
	if (!gradeModule(mod)) throw new Error("Missing grading functions")
	const { calibrateDevelopment, grade } = mod
	if ((await realpath(op.target)) !== op.target) {
		throw new Error("Approved target changed.")
	}
	job.signal.throwIfAborted()
	const ask: Ask = async (batch) => answers(op.panel, batch, job)
	return op.name === "calibrate"
		? JSON.stringify(
				await calibrateDevelopment(op.target, ask, op.panel.second, op.models),
			)
		: grade(op.target, ask, op.panel.second)
}
export const execute = async (
	op: Operation,
	root: string,
	cwd: string,
	job: ExtensionAsyncJobRunContext,
): Promise<string> => {
	job.signal.throwIfAborted()
	if ("panel" in op) return gradeRun(op, root, job)
	const script = resolve(root, "scripts/bench.ts")
	const child = Bun.spawn(
		[
			"bun",
			"--no-install",
			"--no-env-file",
			`--config=${resolve(root, "../bunfig.toml")}`,
			script,
			...op.args,
		],
		{
			cwd,
			detached: true,
			stdin: "pipe",
			stdout: "pipe",
			stderr: "pipe",
		},
	)
	const cleanup = cancellation(child, job.signal)
	try {
		const [code, output, errors] = await Promise.all([
			child.exited,
			readOutput(child.stdout, job),
			child.stderr.text(),
		])
		job.signal.throwIfAborted()
		if (code !== 0 || !output) {
			throw new Error(output + (errors || `Bench ${op.name} failed.`))
		}
		return output
	} finally {
		cleanup()
	}
}
