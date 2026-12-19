// Both preflight and trials use v1: raw records, delta events and graceful EOF.
import { writeFileSync } from "node:fs"

import { MAX_RPC_FRAME_BYTES } from "@oh-my-pi/pi-coding-agent/modes/rpc/rpc-frame"
import { ConcatSink } from "@oh-my-pi/pi-utils/stream"
import { isRecord } from "@oh-my-pi/pi-utils/type-guards"

import type { JsonObject } from "../core.ts"

export class RpcError extends Error {
	public readonly kind: "protocol" | "prompt" | "cap" | "timeout"
	public constructor(message: string, kind: RpcError["kind"] = "protocol") {
		super(message)
		this.name = "RpcError"
		this.kind = kind
	}
}

const decodeFrame = (decoder: TextDecoder, line: Uint8Array): unknown => {
	try {
		return JSON.parse(decoder.decode(line))
	} catch {
		return undefined
	}
}

export const frames = async function* (
	stdout: ReadableStream<Uint8Array>,
	events: number | undefined,
	errors: number,
): AsyncGenerator<JsonObject, void> {
	const sink = new ConcatSink()
	const decoder = new TextDecoder("utf-8", { fatal: true })
	const invalidSize = "oversized or incomplete RPC frame"
	let ready = false
	for await (const chunk of stdout) {
		for (const line of sink.appendAndFlushLines(chunk)) {
			// The native physical frame limit includes the LF removed by ConcatSink.
			if (line.length >= MAX_RPC_FRAME_BYTES) {
				throw new RpcError(invalidSize)
			}
			const frame = decodeFrame(decoder, line)
			if (frame === undefined) {
				if (ready) throw new RpcError("invalid RPC JSON")
				writeFileSync(errors, line)
				writeFileSync(errors, "\n")
				continue
			}
			if (!isRecord(frame) || typeof frame.type !== "string") {
				throw new RpcError("invalid RPC frame")
			}
			if (events !== undefined) {
				writeFileSync(events, line)
				writeFileSync(events, "\n")
			}
			if (frame.type === "ready") {
				if (ready) throw new RpcError("duplicate RPC ready")
				ready = true
			}
			yield frame
		}
		if ((sink.flush()?.length ?? 0) >= MAX_RPC_FRAME_BYTES) {
			throw new RpcError(invalidSize)
		}
	}
	if (!sink.isEmpty) throw new RpcError(invalidSize)
}

export const checkEvent = (frame: JsonObject, phase: string): void => {
	if (
		frame.type === "extension_ui_request" &&
		typeof frame.method === "string" &&
		[
			"select",
			"confirm",
			"input",
			"editor",
			"ask",
			"form",
			"open_url",
		].includes(frame.method)
	) {
		throw new RpcError(`headless OMP cannot answer ${frame.method} ${phase}`)
	}
	if (
		frame.type === "response" ||
		frame.type === "prompt_result" ||
		frame.type === "rpc_frame_error"
	) {
		throw new RpcError(
			`unexpected RPC ${frame.type} ${phase}: ${JSON.stringify(frame.error)}`,
		)
	}
}
