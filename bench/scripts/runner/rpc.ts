import { closeSync, openSync, writeFileSync } from "node:fs"
import { join } from "node:path"

import { hasFsCode } from "@oh-my-pi/pi-utils/fs-error"
import { stringifyJsonLine } from "@oh-my-pi/pi-utils/json"
import { isRecord } from "@oh-my-pi/pi-utils/type-guards"

import { checkEvent, frames, RpcError } from "./protocol.ts"

import type { JsonObject } from "../core.ts"
import type { RpcCommand } from "@oh-my-pi/pi-coding-agent/modes/rpc/rpc-types"

const CAP_EXIT = 3
const MS = 1000
const STATE_SECONDS = 30
const DIAGNOSTIC_BYTES = 4096

export type Status = "done" | "exhausted" | "failed" | "timeout"
export type Outcome = [Status, number | null]
type Dialogue = (
	client: { prompt: (message: string) => Promise<void> },
	deadline: number,
) => Promise<Status>
type Run = { dialogue: Dialogue; exhausted: () => boolean }

class Client {
	private ticket = 0
	private readonly stdin: Bun.FileSink
	private readonly stream: AsyncGenerator<JsonObject, void>
	public constructor(
		stdin: Bun.FileSink,
		stream: AsyncGenerator<JsonObject, void>,
	) {
		this.stdin = stdin
		this.stream = stream
	}

	public async trial(
		{ dialogue, exhausted }: Run,
		deadline: number,
		errors: number,
	): Promise<Outcome> {
		await this.command({
			type: "set_event_filter",
			events: null,
			messageUpdates: "delta",
		})
		await this.command({ type: "set_subagent_subscription", level: "events" })
		try {
			return [await dialogue(this, deadline), 0]
		} catch (error) {
			if (
				!(error instanceof RpcError) ||
				(error.kind !== "prompt" && error.kind !== "cap")
			) {
				throw error
			}
			writeFileSync(errors, `\n${error.message}\n`)
			// Local refusals reach OMP as provider errors. Trust the meter, not HTTP 402.
			return error.kind === "cap" || exhausted()
				? ["exhausted", CAP_EXIT]
				: ["failed", 1]
		} finally {
			await this.stdin.end()
		}
	}

	public async until(
		kind: "ready" | "response" | "prompt_result",
		id?: string,
	): Promise<JsonObject> {
		for (;;) {
			// Stop at the matching reply without consuming the next command's frames.
			const { done, value: frame } = await this.stream.next()
			if (done) throw new RpcError(`OMP exited before RPC ${kind}`)
			if (frame.type === kind && (frame.id ?? undefined) === id) return frame
			checkEvent(frame, `while waiting for ${kind}`)
		}
	}

	public async command(
		request: RpcCommand,
	): Promise<{ id: string; data: unknown }> {
		const { type } = request
		const id = type === "get_state" ? "state" : String(++this.ticket)
		await this.stdin.write(`${stringifyJsonLine({ ...request, id })}\n`)
		// Preflight is one shot. EOF also releases OMP startup dialogs.
		await (type === "get_state" ? this.stdin.end() : this.stdin.flush())
		const reply = await this.until("response", id)
		if (reply.command !== type || reply.success !== true) {
			throw new RpcError(`RPC ${type} failed: ${JSON.stringify(reply.error)}`)
		}
		if (
			type === "prompt" &&
			isRecord(reply.data) &&
			reply.data.agentInvoked === false
		) {
			throw new RpcError(
				"RPC prompt completed locally without invoking the agent",
				"prompt",
			)
		}
		return { id, data: reply.data }
	}

	public async prompt(message: string): Promise<void> {
		const { id } = await this.command({ type: "prompt", message })
		const result = await this.until("prompt_result", id)
		// A leftover settlement from an earlier prompt cannot settle this one.
		if (result.sessionSettled === false) await this.settle()
		else if (result.sessionSettled !== true) {
			throw new RpcError("missing RPC settlement state")
		}
		if (result.status === "completed" && result.agentInvoked === true) return
		if (
			result.status === "error" &&
			isRecord(result.error) &&
			result.error.code === "cost_cap"
		) {
			throw new RpcError(
				typeof result.error.message === "string"
					? result.error.message
					: "cost cap",
				"cap",
			)
		}
		throw new RpcError(
			`RPC prompt ${typeof result.status === "string" ? result.status : JSON.stringify(result.status)}: ${JSON.stringify(result.error)}`,
			"prompt",
		)
	}

	public async drain(): Promise<void> {
		for await (const frame of this.stream) checkEvent(frame, "during disposal")
	}

	// A worker wakeup has no ticket. Only the last main assistant message determines
	// success (a retry can recover), but a cost-gate error is terminal.
	private async settle(): Promise<void> {
		let reason: unknown
		let capped = false
		for (;;) {
			const { done, value: frame } = await this.stream.next()
			if (done) throw new RpcError("OMP exited before session_settled")
			checkEvent(frame, "during settlement")
			if (frame.type === "session_settled") {
				if (capped) throw new RpcError("cost cap", "cap")
				if (reason === "aborted" || reason === "error") {
					throw new RpcError(reason, "prompt")
				}
				return
			}
			if (
				frame.type === "notice" &&
				frame.source === "cost-gate" &&
				frame.level === "error"
			) {
				capped = true
			}
			if (
				frame.type === "message_end" &&
				isRecord(frame.message) &&
				frame.message.role === "assistant"
			) {
				reason = frame.message.stopReason
			}
		}
	}
}

const runRpc = async <T>(
	command: string[],
	seconds: number,
	{ errors, events }: { errors: number; events?: number },
	action: (client: Client, until: number) => Promise<T>,
): Promise<[T, number]> => {
	const duration = seconds * MS
	const deadline = performance.now() + duration
	const signal = AbortSignal.timeout(duration)
	const child = Bun.spawn(command, {
		stdin: "pipe",
		stdout: "pipe",
		stderr: errors,
		signal,
		// Bwrap tears down the entire PID namespace.
		killSignal: "SIGKILL",
	})
	try {
		const client = new Client(child.stdin, frames(child.stdout, events, errors))
		await client.until("ready")
		const result = await action(client, deadline)
		// Even after a provider failure, drain and check the persistence exit code.
		await client.drain()
		const code = await child.exited
		signal.throwIfAborted()
		return [result, code]
	} catch (error) {
		child.kill("SIGKILL")
		await child.exited
		if (signal.aborted) throw new RpcError("OMP timed out", "timeout")
		throw error
	}
}

export const rpcState = async (
	command: string[],
	root: string,
): Promise<JsonObject> => {
	const log = join(root, "stderr.txt")
	const errors = openSync(log, "w")
	try {
		const [data, code] = await runRpc(
			command,
			STATE_SECONDS,
			{ errors },
			async (client) => {
				const reply = await client.command({ type: "get_state" })
				return reply.data
			},
		)
		if (code) throw new RpcError(`exited ${code}`)
		if (!isRecord(data)) throw new RpcError("invalid state data")
		return data
	} catch (error) {
		if (!(error instanceof RpcError || hasFsCode(error, "EPIPE"))) {
			throw error
		}
		const tail = await Bun.file(log).slice(-DIAGNOSTIC_BYTES).text()
		const diagnostic = tail.trim()
		throw new Error(
			`omp RPC get_state ${error.message}${diagnostic ? `: ${diagnostic}` : ""}`,
			{
				cause: error,
			},
		)
	} finally {
		closeSync(errors)
	}
}

export const capture = async (
	command: string[],
	root: string,
	seconds: number,
	run: Run,
): Promise<Outcome> => {
	const errors = openSync(join(root, "stderr.txt"), "w")
	let events: number | undefined
	try {
		events = openSync(join(root, "events.jsonl"), "w")
		const [outcome, code] = await runRpc(
			command,
			seconds,
			{ errors, events },
			async (client, deadline) => client.trial(run, deadline, errors),
		)
		return code ? ["failed", code] : outcome
	} catch (error) {
		if (error instanceof RpcError && error.kind === "timeout") {
			writeFileSync(errors, "\nTrial timed out.\n")
			return ["timeout", null]
		}
		if (!(error instanceof RpcError || hasFsCode(error, "EPIPE"))) {
			throw error
		}
		writeFileSync(errors, `\n${error.message}\n`)
		return ["failed", 1]
	} finally {
		if (events !== undefined) closeSync(events)
		closeSync(errors)
	}
}
