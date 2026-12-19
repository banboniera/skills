// PID 1: relay sandbox loopback to the one bound gateway socket until OMP exits.
import process from "node:process"

const [portFlag, port, socketFlag, path, separator, ...command] =
	process.argv.slice(2)
if (
	portFlag !== "--port" ||
	socketFlag !== "--socket" ||
	!path ||
	separator !== "--" ||
	command.length === 0
) {
	throw new Error(
		"usage: forward.ts --port PORT --socket PATH -- COMMAND [ARG...]",
	)
}

// A client can finish sending before the gateway starts its response. Pipe
// each direction independently with backpressure, preserving half-closes.
type Direction = {
	peer: Bun.Socket<Direction | undefined>
	pending?: Uint8Array
	ended?: boolean
}

const disconnect = (source: Bun.Socket<Direction | undefined>): void => {
	source.data?.peer.terminate()
	source.terminate()
}

const forward = (
	source: Bun.Socket<Direction | undefined>,
	chunk: Uint8Array,
): void => {
	const link = source.data
	if (!link) throw new Error("relay peer is not connected")
	const written = link.peer.write(chunk)
	if (written < 0) {
		disconnect(source)
		return
	}
	if (written < chunk.length) {
		if (!link.pending) source.pause()
		link.pending = chunk.subarray(written)
	} else if (link.pending) {
		delete link.pending
		if (link.ended) link.peer.shutdown()
		else source.resume()
	}
}

const finish = (source: Bun.Socket<Direction | undefined>): void => {
	const link = source.data
	if (!link || link.ended) return
	link.ended = true
	if (!link.pending) link.peer.shutdown()
}

const relay: Bun.SocketHandler<Direction | undefined> = {
	data: forward,
	drain(target) {
		const source = target.data?.peer
		if (source?.data?.pending) forward(source, source.data.pending)
	},
	end: finish,
	error: disconnect,
	close(source, error) {
		// After a local shutdown Bun reports the remote FIN as close, not end.
		if (error) disconnect(source)
		else finish(source)
	},
}

const upstream: Bun.SocketHandler<Direction | undefined> = {
	...relay,
	open(socket) {
		const client = socket.data?.peer
		if (!client || client.readyState <= 0) {
			socket.terminate()
			return
		}
		client.data = { peer: socket }
		client.resume()
	},
}

Bun.listen<Direction | undefined>({
	hostname: "127.0.0.1",
	port: Number(port),
	allowHalfOpen: true,
	socket: {
		...relay,
		async open(client) {
			client.timeout(0)
			client.pause()
			try {
				await Bun.connect<Direction | undefined>({
					unix: path,
					allowHalfOpen: true,
					data: { peer: client },
					socket: upstream,
				})
			} catch {
				client.terminate()
			}
		},
	},
})

const child = Bun.spawn(command, {
	stdin: "inherit",
	stdout: "inherit",
	stderr: "inherit",
})
// Do not wait on abandoned connections or background children.
process.exit(await child.exited)
