import { expect, test } from "bun:test"
import { Buffer } from "node:buffer"
import {
	existsSync,
	mkdirSync,
	mkdtempSync,
	realpathSync,
	rmSync,
	symlinkSync,
	writeFileSync,
} from "node:fs"
import { homedir, tmpdir } from "node:os"
import { join } from "node:path"
import process from "node:process"
import { fileURLToPath } from "node:url"

import { saveJson } from "../scripts/core.ts"
import { argv, BUN, invoke, selftest } from "../scripts/runner/sandbox.ts"
import { command, devSuite } from "./fixture.ts"

const noSandbox = !Bun.which("bwrap")

const temporary = (): Disposable & { root: string } => {
	const root = mkdtempSync(join(tmpdir(), "bench-sandbox-"))
	return {
		root,
		[Symbol.dispose](): void {
			rmSync(root, { recursive: true, force: true })
		},
	}
}

test("sandbox hides HOME and clears secrets", () => {
	const previous = process.env.PROVIDER_SECRET
	process.env.PROVIDER_SECRET = "must-not-leak"
	try {
		const args = argv(["true"], { cwd: process.cwd(), rw: [] })
		expect(args).toContain("--unshare-net")
		expect(
			args.some(
				(flag, i) =>
					flag === "--tmpfs" && args[i + 1] === realpathSync(homedir()),
			),
		).toBeTrue()
		expect(args).toContain("--clearenv")
		expect(args).not.toContain("PROVIDER_SECRET")
	} finally {
		if (previous === undefined) delete process.env.PROVIDER_SECRET
		else process.env.PROVIDER_SECRET = previous
	}
})

test("only named writable paths are bound writable", () => {
	using dir = temporary()
	const work = join(dir.root, "work")
	mkdirSync(work)
	const args = argv(["true"], { cwd: work, rw: [work], ro: [dir.root] })
	expect(
		args.flatMap((flag, i) =>
			flag === "--bind" ? [args.slice(i + 1, i + 3)] : [],
		),
	).toStrictEqual([[work, work]])
	expect(
		args.some(
			(flag, i) =>
				flag === "--ro-bind" &&
				args[i + 1] === dir.root &&
				args[i + 2] === dir.root,
		),
	).toBeTrue()
})

test("relay preserves binary payload, TCP half-close, response and exit status", async () => {
	using dir = temporary()
	const socket = join(dir.root, "relay.sock")
	const payload = Buffer.from("binary\u0000\u00FF\n".repeat(16_384), "latin1")
	type Reply = {
		chunks: Buffer[]
		next?: number
	}
	const send = (peer: Bun.Socket<Reply>): void => {
		const reply = peer.data
		if (reply.next === undefined) return
		while (reply.next < reply.chunks.length) {
			const chunk = reply.chunks[reply.next]
			if (!chunk) throw new Error("missing response chunk")
			const written = peer.write(chunk)
			if (written < 0) throw new Error("socket closed during response")
			if (written < chunk.length) {
				reply.chunks[reply.next] = chunk.subarray(written)
				return
			}
			reply.next++
		}
		peer.end()
	}
	const server = Bun.listen<Reply>({
		unix: socket,
		allowHalfOpen: true,
		socket: {
			open(peer) {
				peer.data = { chunks: [Buffer.from("unix:")] }
			},
			data(peer, chunk) {
				peer.data.chunks.push(chunk)
			},
			end(peer) {
				peer.data.next = 0
				send(peer)
			},
			drain: send,
			close(_socket, error) {
				if (error) throw error
			},
		},
	})
	try {
		const available = Bun.listen({
			hostname: "127.0.0.1",
			port: 0,
			socket: {
				data(peer) {
					peer.end()
				},
			},
		})
		const { port } = available
		available.stop(true)
		const client = `
			const bytes = await Bun.stdin.bytes()
			let offset = 0
			function send(socket) {
				if (offset === bytes.length) return
				const written = socket.write(bytes, offset)
				if (written < 0) throw new Error("socket closed during request")
				offset += written
				if (offset === bytes.length) socket.shutdown()
			}
			await Bun.connect({
				hostname: "127.0.0.1",
				port: ${port},
				socket: {
					open: send,
					drain: send,
					data(_, chunk) { process.stdout.write(chunk) },
					close(_, error) {
						if (error) throw error
						process.exitCode = 17
					},
				},
			})
		`
		const forward = fileURLToPath(
			new URL("../scripts/runner/forward.ts", import.meta.url),
		)
		const child = Bun.spawn(
			[
				...BUN,
				forward,
				"--port",
				String(port),
				"--socket",
				socket,
				"--",
				...BUN,
				"-e",
				client,
			],
			{ stdin: payload, stderr: "pipe", timeout: 4000, killSignal: "SIGKILL" },
		)
		const [code, error, bytes] = await Promise.all([
			child.exited,
			child.stderr.text(),
			Bun.readableStreamToArrayBuffer(child.stdout),
		])
		expect(code, error).toBe(17)
		expect(Buffer.from(bytes)).toStrictEqual(
			Buffer.concat([Buffer.from("unix:"), payload]),
		)
	} finally {
		server.stop(true)
	}
})

test.skipIf(noSandbox)(
	"self-test probes host HOME, host listener, and the isolated relay",
	async () => {
		using dir = temporary()
		writeFileSync(join(dir.root, ".env"), "PROVIDER_SECRET=outside")
		writeFileSync(join(dir.root, "bunfig.toml"), 'preload = ["./missing.ts"]')
		await expect(selftest(dir.root)).resolves.toStrictEqual([])
		const result = await invoke(
			[...BUN, "-e", "if (process.env.PROVIDER_SECRET) process.exit(1)"],
			{ cwd: dir.root, rw: [dir.root] },
		)
		expect(result.code, result.stderr).toBe(0)
	},
)

test.skipIf(noSandbox)(
	"the trial sees neither the masked temp root nor a private sibling of its workdir",
	async () => {
		using dir = temporary()
		const suite = join(dir.root, "suite")
		mkdirSync(suite)
		const problems = await selftest(dir.root, {
			"source suite": "/etc",
			"suite snapshot": suite,
			"--out parent": tmpdir(),
		})
		expect(problems).toStrictEqual([
			"source suite is readable in the trial sandbox",
		])
	},
)

test.skipIf(noSandbox)(
	"comparison rejects visible output through a symlink before creating missing parents",
	async () => {
		using dir = temporary()
		const { root } = dir
		const home = join(root, "home")
		mkdirSync(home)
		const alias = join(root, "alias")
		symlinkSync("/usr", alias)
		const parent = join(alias, `bench-${crypto.randomUUID()}`)
		const suite = join(root, "suite")
		mkdirSync(suite)
		saveJson(
			join(suite, "suite.json"),
			devSuite({
				behavior: "Ask for the file",
				min_effect: 0.1,
				max_cost_ratio: 1.5,
			}),
		)
		saveJson(join(root, "a.json"), { tools: [] })
		saveJson(join(root, "b.json"), { tools: ["read"] })
		await command(root, home)(
			[
				"compare",
				"--suite",
				"suite/suite.json",
				"--baseline",
				"a.json",
				"--candidate",
				"b.json",
				"--out",
				join(parent, "out"),
				"--model",
				"trial/primary",
				"--cap",
				"1",
				"--budget",
				"20",
			],
			/--out parent is readable/u,
		)
		expect(existsSync(parent)).toBeFalse()
	},
)

test("a tool alias cannot expose private fixtures from an otherwise hidden suite", () => {
	using dir = temporary()
	const suite = join(dir.root, "suite")
	const fixtures = join(suite, "fixtures")
	mkdirSync(fixtures, { recursive: true })
	const alias = join(dir.root, "tools")
	symlinkSync(fixtures, alias)
	expect(() =>
		argv(["true"], {
			cwd: dir.root,
			rw: [],
			ro: [alias],
			hidden: { "source suite": realpathSync(suite) },
		}),
	).toThrow(/source suite is readable/u)
})

test.skipIf(noSandbox)(
	"a timed out command cannot leave a child holding stdout open",
	async () => {
		using dir = temporary()
		const result = await invoke(
			["/bin/sh", "-c", "sleep 30 & wait"],
			{ cwd: dir.root, rw: [dir.root] },
			0.1,
		)
		expect(result.timedOut).toBeTrue()
		expect(result.code).not.toBe(0)
	},
)

test.skipIf(noSandbox)(
	"a signalled command propagates its shell exit code through the relay",
	async () => {
		using dir = temporary()
		const socket = join(dir.root, "gateway.sock")
		const server = Bun.listen({
			unix: socket,
			socket: {
				data(peer) {
					peer.end()
				},
			},
		})
		try {
			const result = await invoke(
				["/bin/sh", "-c", "kill -TERM $$"],
				{ cwd: dir.root, rw: [dir.root], relay: { socket, port: 18_765 } },
				4,
			)
			expect(result.code, result.stderr).toBe(143)
		} finally {
			server.stop(true)
		}
	},
)

test.skipIf(noSandbox)(
	"background children end with the main command",
	async () => {
		using dir = temporary()
		const result = await invoke(
			["/bin/sh", "-c", "sleep 30 & exit 29"],
			{ cwd: dir.root, rw: [dir.root] },
			4,
		)
		expect(result.code, result.stderr).toBe(29)
	},
)
