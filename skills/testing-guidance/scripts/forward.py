"""Relay sandbox loopback connections to one bound Unix socket for a command."""

import argparse
import socket
import socketserver
import subprocess
import threading
from contextlib import suppress
from pathlib import Path


class _Server(socketserver.ThreadingTCPServer):
    daemon_threads = True


def _copy(src: socket.socket, dst: socket.socket) -> None:
    try:
        while data := src.recv(65536):
            dst.sendall(data)
    except ConnectionError:
        # The peer disconnected rather than ending the stream cleanly.
        with suppress(OSError):  # The source may already be disconnected.
            src.shutdown(socket.SHUT_RD)
    finally:
        with suppress(OSError):  # A disconnected peer has no write half to close.
            dst.shutdown(socket.SHUT_WR)


def _handler(endpoint: Path):
    class Handler(socketserver.BaseRequestHandler):
        def handle(self) -> None:
            with socket.socket(socket.AF_UNIX) as upstream:
                try:
                    upstream.connect(str(endpoint))
                except OSError:
                    return  # Closing the TCP connection reports the unavailable upstream.
                uploads = threading.Thread(
                    target=_copy, args=(self.request, upstream), daemon=True
                )
                uploads.start()
                _copy(upstream, self.request)
                uploads.join()

    return Handler


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, required=True)
    parser.add_argument("--socket", type=Path, required=True)
    parser.add_argument("command", nargs=argparse.REMAINDER)
    args = parser.parse_args()
    command = args.command[1:] if args.command[:1] == ["--"] else args.command
    if not command:
        parser.error("a command is required after --")
    with _Server(("127.0.0.1", args.port), _handler(args.socket)) as server:
        threading.Thread(target=server.serve_forever, daemon=True).start()
        status = subprocess.run(command, check=False).returncode
    return status if status >= 0 else 128 - status


if __name__ == "__main__":
    raise SystemExit(main())
