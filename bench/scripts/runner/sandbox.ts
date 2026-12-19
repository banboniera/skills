// Isolate each command behind a read-only host root, private HOME and network.
import { Buffer } from "node:buffer"
import {
	existsSync,
	mkdtempSync,
	readdirSync,
	realpathSync,
	rmSync,
	statSync,
} from "node:fs"
import { homedir } from "node:os"
import { join, resolve } from "node:path"
import process from "node:process"
import { fileURLToPath } from "node:url"

export type View = {
	cwd: string
	rw: string[]
	ro?: string[]
	hidden?: Record<string, string>
	env?: Record<string, string>
	relay?: { socket: string; port: number }
}

// Each relay has its own network namespace.
export const PORT = 18_765
export const OUTPUT_PARENT = "--out parent"
export const BUN = [
	process.execPath,
	"--no-install",
	"--no-env-file",
	"--config=/dev/null",
]
const kept = new Set([
	"LANG",
	"LANGUAGE",
	"TERM",
	"COLORTERM",
	"TZ",
	"USER",
	"LOGNAME",
	"SHELL",
	"PATH",
])
const toolchains = [".rustup", ".nvm/versions", ".omp/plugins", ".omp/natives"]

const DEFAULT_TIMEOUT = 30
const MS = 1000
const PROBE_SECONDS = 5
const PROBE = fileURLToPath(new URL("probe.ts", import.meta.url))

const environment = (
	uid: string,
	home: string,
	extra?: Record<string, string>,
): Record<string, string> & { XDG_RUNTIME_DIR: string } => {
	const env: Record<string, string> = {}
	for (const name in process.env) {
		if (kept.has(name) || name.startsWith("LC_")) {
			const value = process.env[name]
			if (value !== undefined) env[name] = value
		}
	}
	return {
		...env,
		PI_STREAM_FIRST_EVENT_TIMEOUT_MS: "3600000",
		PI_STREAM_IDLE_TIMEOUT_MS: "3600000",
		...extra,
		HOME: home,
		XDG_RUNTIME_DIR: `/run/user/${uid}`,
	}
}

const readableTools = (home: string, path: string): Set<string> => {
	const inside = (file: string): boolean => file.startsWith(`${home}/`)
	const dirs = new Set(toolchains.map((entry) => join(home, entry)))
	for (const entry of path.split(":")) {
		if (entry) {
			const dir = resolve(entry)
			if (inside(dir)) dirs.add(dir)
		}
	}
	const files = new Set<string>()
	for (const dir of dirs) {
		if (
			!statSync(dir, { throwIfNoEntry: false })?.isDirectory() ||
			realpathSync(dir) === home
		) {
			continue
		}
		files.add(dir)
		// Binaries on PATH may be symlinks into otherwise hidden toolchains.
		for (const child of readdirSync(dir, { withFileTypes: true })) {
			if (!child.isSymbolicLink()) continue
			const file = join(dir, child.name)
			if (!existsSync(file)) continue
			const target = realpathSync(file)
			if (inside(target)) files.add(target)
		}
	}
	const omp = Bun.which("omp", { PATH: path })
	if (omp) files.add(realpathSync(omp))
	files.add(realpathSync(process.execPath))
	return files
}

const binds = (view: View, readable: Set<string>): string[] => {
	const mounts = new Map<string, string>()
	for (const file of readable) mounts.set(resolve(file), "--ro-bind")
	for (const file of view.rw) mounts.set(realpathSync(file), "--bind")
	const hidden = view.hidden && Object.entries(view.hidden)
	// Mount parents before children, so a private writable subtree wins.
	return [...mounts]
		.toSorted(([a], [b]) => (a < b ? -1 : Number(a > b)))
		.flatMap(([dest, flag]) => {
			const source = realpathSync(dest)
			// Only an output ancestor may contain unrelated mounts.
			const leak = hidden?.find(
				([name, path]) =>
					source === "/" ||
					path === source ||
					path.startsWith(`${source}/`) ||
					(name !== OUTPUT_PARENT && source.startsWith(`${path}/`)),
			)
			if (leak) throw new Error(`${leak[0]} is readable via ${dest}`)
			return [flag, source, dest]
		})
}

const relayCommand = (
	command: string[],
	relay: View["relay"],
	readable: Set<string>,
): string[] => {
	if (!relay) return command
	const forward = fileURLToPath(new URL("forward.ts", import.meta.url))
	const endpoint = realpathSync(relay.socket)
	readable.add(forward)
	readable.add(endpoint)
	return [
		...BUN,
		forward,
		"--port",
		String(relay.port),
		"--socket",
		endpoint,
		"--",
		...command,
	]
}

const userIds = (): { uid: string; gid: string } => {
	if (!process.getuid || !process.getgid) {
		throw new Error("bubblewrap needs Unix user IDs")
	}
	return { uid: String(process.getuid()), gid: String(process.getgid()) }
}

const namespaces = [
	"--disable-userns",
	"--unshare-pid",
	"--as-pid-1",
	"--unshare-ipc",
	"--unshare-uts",
	"--unshare-cgroup-try",
	"--unshare-net",
	"--die-with-parent",
	"--new-session",
]

export const argv = (command: string[], view: View): string[] => {
	const { uid, gid } = userIds()
	const home = realpathSync(homedir())
	const env = environment(uid, home, view.env)
	const readable = readableTools(home, env.PATH ?? "/bin:/usr/bin")
	for (const file of view.ro ?? []) readable.add(file)
	const cmd = relayCommand(command, view.relay, readable)
	// Exiting PID 1 (the command or its relay) kills all remaining descendants.
	return [
		"bwrap",
		"--unshare-user",
		"--uid",
		uid,
		"--gid",
		gid,
		...namespaces,
		"--ro-bind",
		"/",
		"/",
		"--dev",
		"/dev",
		"--proc",
		"/proc",
		...["/dev/shm", "/tmp", "/var/tmp", "/run", home].flatMap((dir) => [
			"--tmpfs",
			dir,
		]),
		"--perms",
		"0700",
		"--dir",
		env.XDG_RUNTIME_DIR,
		...binds(view, readable),
		"--clearenv",
		...Object.entries(env).flatMap(([name, value]) => [
			"--setenv",
			name,
			value,
		]),
		"--chdir",
		realpathSync(view.cwd),
		"--",
		...cmd,
	]
}

export type Output = {
	code: number
	stdout: Buffer
	stderr: string
	timedOut: boolean
}

export const invoke = async (
	command: string[],
	view: View,
	seconds = DEFAULT_TIMEOUT,
): Promise<Output> => {
	const signal = AbortSignal.timeout(Math.ceil(seconds * MS))
	const child = Bun.spawn(argv(command, view), {
		stdin: "ignore",
		stderr: "pipe",
		signal,
		killSignal: "SIGKILL",
	})
	const [code, stdout, stderr] = await Promise.all([
		child.exited,
		Bun.readableStreamToArrayBuffer(child.stdout),
		child.stderr.text(),
	])
	return { code, stdout: Buffer.from(stdout), stderr, timedOut: signal.aborted }
}

const probeProblems = (result: Output): string[] => {
	if (result.timedOut) return ["sandbox self-test timed out"]
	if (result.code !== 0) {
		return [`sandbox self-test exited ${result.code}: ${result.stderr.trim()}`]
	}
	const problems: unknown = JSON.parse(result.stdout.toString())
	if (
		!Array.isArray(problems) ||
		!problems.every((value) => typeof value === "string")
	) {
		throw new TypeError("invalid sandbox self-test response")
	}
	return problems
}

export const selftest = async (
	root: string,
	hidden: Record<string, string> = {},
): Promise<string[]> => {
	if (!Bun.which("bwrap")) {
		throw new Error("bench needs bubblewrap (bwrap on PATH)")
	}
	// A masked path can still exist in the sandbox. Compare identities.
	const paths: string[] = []
	const dirs = { "host HOME": realpathSync(homedir()), ...hidden }
	for (const [label, path] of Object.entries(dirs)) {
		const { dev, ino } = statSync(path)
		paths.push(label, path, `${dev}:${ino}`)
	}
	const handler = {
		open(peer: Bun.Socket): void {
			peer.end("!")
		},
		data(peer: Bun.Socket): void {
			peer.end()
		},
	}
	const dir = mkdtempSync(join(root, "probe-"))
	const socket = join(dir, "s")
	let outside: Bun.TCPSocketListener | undefined
	let listener: Bun.UnixSocketListener<unknown> | undefined
	try {
		outside = Bun.listen({ hostname: "127.0.0.1", port: 0, socket: handler })
		listener = Bun.listen({ unix: socket, socket: handler })
		// Bind only scratch space, never the suite alongside it.
		const relay = { socket, port: PORT }
		const result = await invoke(
			[...BUN, PROBE, String(outside.port), String(PORT), ...paths],
			{ cwd: dir, rw: [dir], ro: [PROBE], hidden, relay },
			PROBE_SECONDS,
		)
		return probeProblems(result)
	} finally {
		listener?.stop(true)
		outside?.stop(true)
		rmSync(dir, { recursive: true, force: true })
	}
}
