// Run inside the sandbox with only the relay and probe script exposed.
import { statSync } from "node:fs"
import process from "node:process"

const HOST_TIMEOUT = 1000
const RELAY_TIMEOUT = 2000
const probePort = async (
	port: number,
	timeout: number,
	connectOnly = false,
): Promise<string> => {
	const { promise, resolve, reject } = Promise.withResolvers<string>()
	const timer = setTimeout(() => {
		reject(new Error("timeout"))
	}, timeout)
	const connect = async (): Promise<string> => {
		const peer = await Bun.connect({
			hostname: "127.0.0.1",
			port,
			socket: {
				data(_socket, chunk) {
					resolve(chunk.toString())
				},
				end() {
					resolve("")
				},
				close(_socket, error) {
					if (error) reject(error)
				},
				error(_socket, error) {
					reject(error)
				},
			},
		})
		try {
			return connectOnly ? "" : await promise
		} finally {
			peer.terminate()
		}
	}
	try {
		return await Promise.race([connect(), promise])
	} finally {
		clearTimeout(timer)
	}
}

const [host, relay, ...paths] = process.argv.slice(2)
if (!host || !relay || paths.length === 0) {
	throw new Error("missing sandbox probe arguments")
}
const problems: string[] = []
const entries = paths.values()
for (const label of entries) {
	const path = entries.next().value
	const identity = entries.next().value
	if (!path || !identity) throw new Error("missing directory probe arguments")
	const visible = statSync(path, { throwIfNoEntry: false })
	if (visible && `${visible.dev}:${visible.ino}` === identity) {
		problems.push(`${label} is readable in the trial sandbox`)
	}
}
try {
	await probePort(Number(host), HOST_TIMEOUT, true)
	problems.push("host TCP listener is reachable")
} catch (error) {
	if (
		!Error.isError(error) ||
		(!("code" in error && error.code === "ECONNREFUSED") &&
			error.message !== "timeout")
	) {
		throw error
	}
}
try {
	if ((await probePort(Number(relay), RELAY_TIMEOUT)) !== "!") {
		problems.push("forwarded port did not reach the Unix socket")
	}
} catch (error) {
	problems.push(
		`forwarded port is unreachable: ${Error.isError(error) ? error.toString() : JSON.stringify(error)}`,
	)
}
console.log(JSON.stringify(problems))
