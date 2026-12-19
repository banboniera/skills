// Only the host's isolated OMP process has access to provider credentials.
import { closeSync, mkdtempSync, openSync, rmSync } from "node:fs"
import { tmpdir } from "node:os"
import { join } from "node:path"
import process from "node:process"

import { tryParseJson } from "@oh-my-pi/pi-utils/json"
import { readLines } from "@oh-my-pi/pi-utils/stream"
import { isRecord } from "@oh-my-pi/pi-utils/type-guards"

import type { JsonObject } from "../core.ts"

const milliseconds = 1000
const logMode = 0o600
export const MODELS = "/v1/pi/models"
export const STARTUP_SECONDS = 30
const STREAM_SECONDS = 3600
export type HostOptions = {
	entry?: string
	env?: Record<string, string>
}

const launch = (
	cwd: string,
	log: string,
	{
		entry = Bun.fileURLToPath(new URL("gateway.ts", import.meta.url)),
		env,
	}: HostOptions,
): Bun.Subprocess<"pipe", "pipe", number> => {
	const stderr = openSync(log, "a", logMode)
	try {
		return Bun.spawn(
			[process.execPath, "--no-install", "--no-env-file", entry],
			{
				cwd,
				...(env && { env }),
				stdin: "pipe",
				stdout: "pipe",
				stderr,
			},
		)
	} finally {
		closeSync(stderr)
	}
}

// Deadlines and EOF leave unanswered calls' reservations open.
export class Host {
	private readonly pending = new Map<
		number,
		(answer: JsonObject | null) => void
	>()
	private readonly child
	private readonly cwd = mkdtempSync(join(tmpdir(), "bench-host-"))
	private nextId = 0
	private closed = false
	private failure?: unknown

	private reader?: Promise<void>
	public constructor(log: string, options: HostOptions) {
		try {
			this.child = launch(this.cwd, log, options)
		} catch (error) {
			rmSync(this.cwd, { recursive: true, force: true })
			throw error
		}
	}

	public async ready(): Promise<void> {
		const result = this.wait(0, STARTUP_SECONDS)
		this.reader = this.listen()
		const frame = await result
		if (frame?.ready !== true || this.closed) {
			throw new Error(
				"native OMP gateway failed to start; check Bun and install Bench dependencies",
				{ cause: this.failure },
			)
		}
	}

	public async call(path: string, body?: string): Promise<JsonObject | null> {
		if (this.closed) return null
		const id = ++this.nextId
		const result = this.wait(
			id,
			path === MODELS ? STARTUP_SECONDS : STREAM_SECONDS,
		)
		const frame = `{"id":${id},"path":"${path}"${body ? `,"body":${body}` : ""}}\n`
		try {
			// A blocked pipe must not outlive the response deadline.
			await Promise.race([
				result,
				Promise.all([this.child.stdin.write(frame), this.child.stdin.flush()]),
			])
		} catch (error) {
			this.disconnect(error)
		}
		return result
	}

	public async close(): Promise<void> {
		this.disconnect()
		this.child.kill("SIGKILL")
		await this.child.exited
		await this.reader
		rmSync(this.cwd, { recursive: true, force: true })
	}
	private async listen(): Promise<void> {
		try {
			await this.read()
			this.disconnect()
		} catch (error) {
			this.disconnect(error)
		}
	}
	private async read(): Promise<void> {
		const decoder = new TextDecoder("utf-8", { fatal: true })
		const lines = readLines(this.child.stdout, undefined, {
			requireTerminator: true,
		})
		for await (const line of lines) {
			const frame = tryParseJson(decoder.decode(line))
			if (!isRecord(frame)) continue
			if (frame.ready === true) this.pending.get(0)?.(frame)
			else if (typeof frame.id === "number" && frame.id > 0) {
				this.pending.get(frame.id)?.(frame)
			}
		}
	}

	private disconnect(cause?: unknown): void {
		this.closed = true
		this.failure ??= cause
		for (const finish of this.pending.values()) finish(null)
	}

	private async wait(id: number, seconds: number): Promise<JsonObject | null> {
		const { promise, resolve } = Promise.withResolvers<JsonObject | null>()

		const timer = setTimeout(() => {
			this.pending.get(id)?.(null)
		}, seconds * milliseconds)

		const finish = (answer: JsonObject | null): void => {
			clearTimeout(timer)
			this.pending.delete(id)
			resolve(answer)
		}
		this.pending.set(id, finish)
		return promise
	}
}
